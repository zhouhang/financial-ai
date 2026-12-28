import { useCallback, useEffect, useRef, useState } from 'react';
import type { MutableRefObject } from 'react';

import {
  cancelBrowserAuthoringSession,
  getBrowserAuthoringSession,
  getBrowserAuthoringValidations,
  sendBrowserAuthoringMessage,
} from './api';
import type {
  BrowserAuthoringConnectionStatus,
  BrowserAuthoringEvent,
  BrowserAuthoringFrame,
  BrowserAuthoringMessage,
  BrowserAuthoringSession,
  BrowserAuthoringStreamEvent,
  BrowserAuthoringToolEvent,
  BrowserAuthoringValidation,
} from './types';

const RECONNECT_DELAYS = [500, 1000, 2000, 4000, 8000];
const PERMANENT_CLOSE_CODES = new Set([1008, 4001, 4003, 4401, 4403]);
const TERMINAL_STATUSES = new Set(['completed', 'cancelled', 'failed', 'published']);
const HYDRATION_STATUSES = new Set(['validating', 'draft_ready', 'ready_to_publish', 'published']);
const ADVANCED_STATUSES = new Set(['validating', 'draft_ready', 'ready_to_publish', 'published']);
const UNSAFE_AUTHORING_ERROR_MESSAGE = '登录信息脱敏校验未通过，模板制作已安全停止，请重新开始';

export type BrowserAuthoringHydrationStatus = 'idle' | 'pending' | 'ready' | 'error';

interface ResultCandidateState {
  resultContract: Record<string, unknown>;
  instructionRevision: number;
}

function streamUrl(sessionId: string, streamToken: string): string {
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${protocol}//${window.location.host}/api/browser-template-authoring/sessions/${encodeURIComponent(
    sessionId,
  )}/stream?t=${encodeURIComponent(streamToken)}`;
}

function eventType(type: string): string {
  return type.startsWith('authoring_') ? type.slice('authoring_'.length) : type;
}

function eventId(prefix: string, counter: MutableRefObject<number>): string {
  counter.current += 1;
  return `${prefix}-${counter.current}`;
}

function validationIdentity(validation: BrowserAuthoringValidation): string {
  return JSON.stringify([
    validation.validation_type,
    validation.browser_profile_reference,
    validation.draft_revision || 0,
  ]);
}

function validationTime(validation: BrowserAuthoringValidation): number | null {
  const value = validation.completed_at || validation.created_at;
  if (!value) return null;
  const timestamp = Date.parse(value);
  return Number.isNaN(timestamp) ? null : timestamp;
}

function preferIncomingValidation(
  current: BrowserAuthoringValidation,
  incoming: BrowserAuthoringValidation,
): boolean {
  const currentTime = validationTime(current);
  const incomingTime = validationTime(incoming);
  if (currentTime !== null && incomingTime !== null) return incomingTime >= currentTime;
  return true;
}

function collapseValidations(validations: BrowserAuthoringValidation[]): BrowserAuthoringValidation[] {
  const uniqueById = new Map<string, BrowserAuthoringValidation>();
  const withoutId: BrowserAuthoringValidation[] = [];
  validations.forEach((validation) => {
    if (!validation.id) {
      withoutId.push(validation);
      return;
    }
    const current = uniqueById.get(validation.id);
    if (!current || preferIncomingValidation(current, validation)) uniqueById.set(validation.id, validation);
  });
  const order: string[] = [];
  const byIdentity = new Map<string, BrowserAuthoringValidation>();
  [...uniqueById.values(), ...withoutId].forEach((validation) => {
    const identity = validationIdentity(validation);
    const current = byIdentity.get(identity);
    if (!current) {
      order.push(identity);
      byIdentity.set(identity, validation);
      return;
    }
    if (preferIncomingValidation(current, validation)) byIdentity.set(identity, validation);
  });
  return order.map((identity) => byIdentity.get(identity)!);
}

function objectValue(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null;
}

function latestResultCandidate(
  events: BrowserAuthoringEvent[] | undefined,
  instructionRevision: number,
): ResultCandidateState | null {
  let latestSequence = -1;
  let latestCandidate: ResultCandidateState | null = null;
  (events || []).forEach((event, index) => {
    if (eventType(event.event_type || '') !== 'result_candidate') return;
    const summary = objectValue(event.event_summary);
    if (Number(summary?.instruction_revision || 0) !== instructionRevision) return;
    const candidate = objectValue(summary?.result_contract);
    if (!candidate) return;
    const sequence = Number(event.sequence_no ?? index);
    if (Number.isFinite(sequence) && sequence >= latestSequence) {
      latestSequence = sequence;
      latestCandidate = {
        resultContract: candidate,
        instructionRevision,
      };
    }
  });
  return latestCandidate;
}

export function useBrowserAuthoringSession(
  authToken: string,
  initialSession: BrowserAuthoringSession | null,
  streamToken: string,
) {
  const initialSessionId = initialSession?.id || '';
  const [session, setSession] = useState<BrowserAuthoringSession | null>(initialSession);
  const [connectionStatus, setConnectionStatus] = useState<BrowserAuthoringConnectionStatus>('idle');
  const [hydrationStatus, setHydrationStatus] = useState<BrowserAuthoringHydrationStatus>(
    initialSessionId ? 'pending' : 'idle',
  );
  const [frame, setFrame] = useState<BrowserAuthoringFrame | null>(null);
  const [messages, setMessages] = useState<BrowserAuthoringMessage[]>(() =>
    initialSession?.natural_language_goal
      ? [{ id: 'initial-goal', role: 'user', text: initialSession.natural_language_goal }]
      : [],
  );
  const [toolEvents, setToolEvents] = useState<BrowserAuthoringToolEvent[]>([]);
  const [error, setError] = useState('');
  const [resultCandidateState, setResultCandidateState] = useState<ResultCandidateState | null>(null);
  const [validations, setValidations] = useState<BrowserAuthoringValidation[]>([]);
  const wsRef = useRef<WebSocket | null>(null);
  const reconnectTimerRef = useRef<number | null>(null);
  const reconnectAttemptRef = useRef(0);
  const stoppedRef = useRef(false);
  const terminalRef = useRef(false);
  const eventCounterRef = useRef(0);
  const hydrationRequestRef = useRef(0);
  const hydrationGenerationRef = useRef(0);
  const activeSessionIdRef = useRef(initialSessionId);
  const sessionEventRevisionRef = useRef(0);
  const liveCandidateRevisionRef = useRef(0);
  const streamStateRevisionRef = useRef(0);
  const instructionRevisionRef = useRef(Number(initialSession?.instruction_revision || 1));
  const hasHydratedSessionRef = useRef(false);

  const stopStreaming = useCallback(() => {
    stoppedRef.current = true;
    if (reconnectTimerRef.current !== null) window.clearTimeout(reconnectTimerRef.current);
    reconnectTimerRef.current = null;
    const socket = wsRef.current;
    wsRef.current = null;
    socket?.close();
    setConnectionStatus('closed');
  }, []);

  const replaceValidations = useCallback((next: BrowserAuthoringValidation[]) => {
    setValidations(collapseValidations(next));
  }, []);

  const hydrate = useCallback(async (preserveCurrentValidations = false) => {
    if (!initialSessionId) return;
    const requestId = hydrationRequestRef.current + 1;
    const requestGeneration = hydrationGenerationRef.current;
    const requestSessionId = initialSessionId;
    const eventRevision = sessionEventRevisionRef.current;
    const candidateRevision = liveCandidateRevisionRef.current;
    hydrationRequestRef.current = requestId;
    setError('');
    setHydrationStatus('pending');
    try {
      const [sessionResponse, validationResponse] = await Promise.all([
        getBrowserAuthoringSession(authToken, initialSessionId),
        getBrowserAuthoringValidations(authToken, initialSessionId),
      ]);
      if (
        hydrationRequestRef.current !== requestId
        || hydrationGenerationRef.current !== requestGeneration
        || activeSessionIdRef.current !== requestSessionId
      ) return;
      const receivedRealtimeUpdate = sessionEventRevisionRef.current !== eventRevision;
      const receivedLiveCandidate = liveCandidateRevisionRef.current !== candidateRevision;
      const hydratedCandidate = latestResultCandidate(
        sessionResponse.events,
        Number(sessionResponse.session.instruction_revision || 1),
      );
      instructionRevisionRef.current = Number(
        sessionResponse.session.instruction_revision || 1,
      );
      const nextValidations = collapseValidations(validationResponse.validations || []);
      setValidations((current) => receivedRealtimeUpdate || preserveCurrentValidations
        ? collapseValidations([...nextValidations, ...current])
        : nextValidations);
      if (!receivedLiveCandidate && hydratedCandidate) {
        setResultCandidateState(hydratedCandidate);
      }
      hasHydratedSessionRef.current = true;
      setSession((current) => {
        if (
          !receivedRealtimeUpdate
          || !current
          || TERMINAL_STATUSES.has(sessionResponse.session.status)
        ) {
          terminalRef.current = TERMINAL_STATUSES.has(sessionResponse.session.status);
          return sessionResponse.session;
        }
        const mergedSession = {
          ...sessionResponse.session,
          status: current.status,
          control_actor: current.control_actor ?? sessionResponse.session.control_actor,
          error_message: current.error_message ?? sessionResponse.session.error_message,
          current_error: current.current_error ?? sessionResponse.session.current_error,
        };
        terminalRef.current = TERMINAL_STATUSES.has(mergedSession.status);
        return mergedSession;
      });
      if (TERMINAL_STATUSES.has(sessionResponse.session.status)) stopStreaming();
      if (!receivedRealtimeUpdate) setError('');
      setHydrationStatus('ready');
    } catch {
      if (
        hydrationRequestRef.current !== requestId
        || hydrationGenerationRef.current !== requestGeneration
        || activeSessionIdRef.current !== requestSessionId
      ) return;
      setError('连接状态恢复失败，请重试');
      setHydrationStatus('error');
    }
  }, [authToken, initialSessionId, stopStreaming]);

  const sendControl = useCallback((type: 'pause' | 'resume' | 'cancel' | 'takeover' | 'return_control' | 'browser_input', payload?: Record<string, unknown>) => {
    if (terminalRef.current || stoppedRef.current) return false;
    const socket = wsRef.current;
    if (!socket || socket.readyState !== WebSocket.OPEN) return false;
    socket.send(JSON.stringify({ type, ...(payload || {}) }));
    return true;
  }, []);

  useEffect(() => {
    let active = true;
    stoppedRef.current = false;

    const connect = () => {
      if (!active || stoppedRef.current || !initialSessionId || !streamToken) return;
      setConnectionStatus(reconnectAttemptRef.current ? 'reconnecting' : 'connecting');
      const socket = new WebSocket(streamUrl(initialSessionId, streamToken));
      wsRef.current = socket;

      socket.onopen = () => {
        if (!active || wsRef.current !== socket) return;
        const isReconnect = reconnectAttemptRef.current > 0;
        reconnectAttemptRef.current = 0;
        streamStateRevisionRef.current = 0;
        setConnectionStatus('connected');
        if (isReconnect) void hydrate();
      };

      socket.onmessage = (event) => {
        if (!active || wsRef.current !== socket) return;
        let payload: BrowserAuthoringStreamEvent;
        try {
          payload = JSON.parse(String(event.data || '{}')) as BrowserAuthoringStreamEvent;
        } catch {
          setError('收到无法识别的实时消息');
          return;
        }

        const type = eventType(payload.type || '');
        if ((type === 'status' || type === 'result_candidate') && payload.revision) {
          const revision = Number(payload.revision);
          if (Number.isFinite(revision)) {
            if (revision < streamStateRevisionRef.current) return;
            streamStateRevisionRef.current = revision;
          }
        }
        if (type === 'status') {
          const replayedAfterHydration = payload.replayed === true && hasHydratedSessionRef.current;
          if (payload.replayed !== true) sessionEventRevisionRef.current += 1;
          const status = payload.status || '';
          const instructionRevision = Number(
            payload.instruction_revision || instructionRevisionRef.current || 1,
          );
          instructionRevisionRef.current = instructionRevision;
          if (!replayedAfterHydration) terminalRef.current = TERMINAL_STATUSES.has(status);
          setSession((current) => current ? {
            ...current,
            status: replayedAfterHydration ? current.status : status || current.status,
            browser_agent_id: payload.browser_agent_id || payload.agent_id || current.browser_agent_id,
            control_actor: payload.control_actor || current.control_actor,
            instruction_revision: instructionRevision,
          } : current);
          if (replayedAfterHydration) return;
          if (payload.message) {
            setMessages((current) => {
              if (current[current.length - 1]?.text === payload.message) return current;
              return [
                ...current,
                {
                  id: eventId('assistant', eventCounterRef),
                  role: 'assistant',
                  text: payload.message || '',
                },
              ];
            });
          }
          if (terminalRef.current) {
            stopStreaming();
            return;
          }
          if (HYDRATION_STATUSES.has(status)) void hydrate();
          return;
        }

        if (type === 'assistant_delta') {
          const delta = payload.text || payload.message || '';
          if (!delta) return;
          setMessages((current) => {
            const latest = current[current.length - 1];
            if (latest?.role === 'assistant') {
              return [...current.slice(0, -1), { ...latest, text: `${latest.text}${delta}` }];
            }
            return [...current, { id: eventId('assistant', eventCounterRef), role: 'assistant', text: delta }];
          });
          return;
        }

        if (type === 'tool_started') {
          const tool = payload.tool || payload.tool_name || '未知工具';
          setToolEvents((current) => [...current, {
            id: eventId('tool', eventCounterRef),
            tool,
            status: 'running',
            summary: payload.summary,
            occurredAt: Date.now(),
          }]);
          return;
        }

        if (type === 'tool_completed') {
          const tool = payload.tool || payload.tool_name || '未知工具';
          setToolEvents((current) => {
            let runningIndex = -1;
            for (let index = current.length - 1; index >= 0; index -= 1) {
              if (current[index].tool === tool && current[index].status === 'running') {
                runningIndex = index;
                break;
              }
            }
            if (runningIndex < 0) {
              return [...current, {
                id: eventId('tool', eventCounterRef),
                tool,
                status: payload.error ? 'failed' : 'completed',
                summary: payload.error ? '工具执行失败' : payload.summary,
                occurredAt: Date.now(),
              }];
            }
            return current.map((item, index) => index === runningIndex ? {
              ...item,
              status: payload.error ? 'failed' : 'completed',
              summary: payload.error ? '工具执行失败' : payload.summary || item.summary,
            } : item);
          });
          return;
        }

        if (type === 'frame') {
          setFrame({
            frame_id: Number(payload.frame_id || 0),
            mime: payload.mime || 'image/jpeg',
            width: Number(payload.width || 0),
            height: Number(payload.height || 0),
            data: payload.data || '',
          });
          return;
        }

        if (type === 'result_candidate') {
          const replayedAfterHydration = payload.replayed === true && hasHydratedSessionRef.current;
          if (payload.replayed !== true) {
            sessionEventRevisionRef.current += 1;
            liveCandidateRevisionRef.current += 1;
          }
          const resultContract = payload.result_contract || null;
          const instructionRevision = Number(
            payload.instruction_revision || instructionRevisionRef.current || 1,
          );
          instructionRevisionRef.current = instructionRevision;
          setResultCandidateState(resultContract ? {
            resultContract,
            instructionRevision,
          } : null);
          if (!replayedAfterHydration) {
            setSession((current) => current && !ADVANCED_STATUSES.has(current.status)
              ? { ...current, status: 'result_review' }
              : current);
          }
          return;
        }

        if (type === 'validation_result' && payload.validation_type && payload.browser_profile_reference) {
          sessionEventRevisionRef.current += 1;
          const validation: BrowserAuthoringValidation = {
            id: payload.id,
            validation_type: payload.validation_type,
            browser_profile_reference: payload.browser_profile_reference,
            status: payload.status === 'success' ? 'success' : payload.status === 'running' ? 'running' : 'failed',
            result_summary: payload.result_summary,
            failed_step_id: payload.failed_step_id,
            error_message: payload.error_message,
            draft_revision: payload.draft_revision,
            created_at: payload.created_at,
            completed_at: payload.completed_at,
          };
          setValidations((current) => collapseValidations([...current, validation]));
          if (validation.validation_type === 'replay' && validation.status === 'failed') {
            setSession((current) => current ? {
              ...current,
              status: 'validation_failed',
              error_message: '模板验证失败，请继续修复',
            } : current);
          } else if (validation.validation_type === 'replay' && validation.status === 'running') {
            setSession((current) => current ? { ...current, status: 'validating' } : current);
          }
          if (validation.status !== 'running') void hydrate(true);
          return;
        }

        if (type === 'error') {
          sessionEventRevisionRef.current += 1;
          const message = payload.code === 'unsafe_authoring_event'
            ? UNSAFE_AUTHORING_ERROR_MESSAGE
            : '浏览器模板制作发生错误，请重试';
          terminalRef.current = true;
          setError(message);
          setSession((current) => current ? { ...current, status: 'failed', error_message: message } : current);
        }
      };

      socket.onerror = () => {
        if (!active || wsRef.current !== socket) return;
        setError('实时连接暂时不可用，正在重试');
      };
      socket.onclose = (event) => {
        if (!active || wsRef.current !== socket) return;
        if (wsRef.current === socket) wsRef.current = null;
        if (!active || stoppedRef.current || terminalRef.current) {
          setConnectionStatus('closed');
          return;
        }
        if (
          PERMANENT_CLOSE_CODES.has(event.code)
          || reconnectAttemptRef.current >= RECONNECT_DELAYS.length
        ) {
          stoppedRef.current = true;
          setConnectionStatus('closed');
          setError('实时连接已中断，请关闭后重新打开模板制作');
          return;
        }
        const delay = RECONNECT_DELAYS[reconnectAttemptRef.current];
        reconnectAttemptRef.current += 1;
        setConnectionStatus('reconnecting');
        setHydrationStatus('pending');
        reconnectTimerRef.current = window.setTimeout(connect, delay);
      };
    };

    queueMicrotask(() => {
      if (!active) return;
      hydrationRequestRef.current += 1;
      hydrationGenerationRef.current += 1;
      activeSessionIdRef.current = initialSessionId;
      sessionEventRevisionRef.current = 0;
      liveCandidateRevisionRef.current = 0;
      streamStateRevisionRef.current = 0;
      instructionRevisionRef.current = Number(initialSession?.instruction_revision || 1);
      hasHydratedSessionRef.current = false;
      reconnectAttemptRef.current = 0;
      terminalRef.current = TERMINAL_STATUSES.has(initialSession?.status || '');
      setSession(initialSession);
      setConnectionStatus(initialSessionId && streamToken ? 'connecting' : 'idle');
      setHydrationStatus(initialSessionId ? 'pending' : 'idle');
      setFrame(null);
      setToolEvents([]);
      setError('');
      setResultCandidateState(null);
      setValidations([]);
      setMessages(initialSession?.natural_language_goal
        ? [{ id: 'initial-goal', role: 'user', text: initialSession.natural_language_goal }]
        : []);
      if (!terminalRef.current) connect();
      void hydrate();
    });

    return () => {
      active = false;
      stoppedRef.current = true;
      hydrationRequestRef.current += 1;
      hydrationGenerationRef.current += 1;
      if (activeSessionIdRef.current === initialSessionId) activeSessionIdRef.current = '';
      if (reconnectTimerRef.current !== null) window.clearTimeout(reconnectTimerRef.current);
      reconnectTimerRef.current = null;
      wsRef.current?.close();
      wsRef.current = null;
    };
  }, [hydrate, initialSession, initialSessionId, stopStreaming, streamToken]);

  const pause = useCallback(() => {
    if (sendControl('pause')) setSession((current) => current ? { ...current, status: 'paused' } : current);
  }, [sendControl]);

  const resume = useCallback(() => {
    if (sendControl('resume')) setSession((current) => current ? { ...current, status: 'running' } : current);
  }, [sendControl]);

  const takeover = useCallback(() => sendControl('takeover'), [sendControl]);
  const returnControl = useCallback(() => sendControl('return_control'), [sendControl]);
  const sendBrowserInput = useCallback((input: Record<string, unknown>) => sendControl('browser_input', { input }), [sendControl]);
  const currentSessionId = session?.id || '';

  const cancel = useCallback(async () => {
    if (!currentSessionId || terminalRef.current) return;
    await cancelBrowserAuthoringSession(authToken, currentSessionId);
    terminalRef.current = true;
    setSession((current) => current ? { ...current, status: 'cancelled' } : current);
    stopStreaming();
  }, [authToken, currentSessionId, stopStreaming]);

  const sendMessage = useCallback(async (message: string) => {
    if (!currentSessionId) return;
    if (terminalRef.current) throw new Error('模板制作会话已结束');
    if (stoppedRef.current) throw new Error('实时连接已中断，请关闭后重新打开模板制作');
    setMessages((current) => [
      ...current,
      { id: eventId('user', eventCounterRef), role: 'user', text: message },
    ]);
    await sendBrowserAuthoringMessage(authToken, currentSessionId, message);
  }, [authToken, currentSessionId]);

  const markSessionPublished = useCallback(() => {
    terminalRef.current = true;
    hasHydratedSessionRef.current = true;
    sessionEventRevisionRef.current += 1;
    setSession((current) => current ? { ...current, status: 'published' } : current);
    stopStreaming();
  }, [stopStreaming]);

  return {
    session,
    connectionStatus,
    hydrationStatus,
    frame,
    messages,
    toolEvents,
    error,
    resultCandidate: resultCandidateState?.resultContract || null,
    resultCandidateInstructionRevision: resultCandidateState?.instructionRevision || 0,
    validations,
    replaceValidations,
    hydrateValidations: hydrate,
    retryHydration: hydrate,
    markSessionPublished,
    pause,
    resume,
    takeover,
    returnControl,
    sendBrowserInput,
    cancel,
    sendMessage,
  };
}
