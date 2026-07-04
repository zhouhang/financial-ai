import type { EnterpriseAiStage } from '../types.js';

export interface StageEvent {
  stage: EnterpriseAiStage;
  text: string;
}

const STAGE_TEXT: Record<Exclude<EnterpriseAiStage, 'done' | 'error'>, string> = {
  understanding: '正在理解问题和时间范围',
  planning: '正在确定需要的数据和分析步骤',
  querying: '正在读取当前公司的只读数据',
  coding: '正在生成统计脚本',
  running: '正在执行统计并校验关键数字',
  summarizing: '正在整理结论、口径和数据缺口',
};

export function mapRuntimeEventToStage(event: unknown): StageEvent | null {
  const source = unwrapRuntimeEvent(event);
  if (!isRecord(source)) {
    return null;
  }

  const toolUse = findNestedToolUse(source);
  const toolInput = isRecord(toolUse?.input) ? toolUse.input : undefined;
  const type = lowerText(source.type);
  const name = lowerText(source.name || source.toolName || source.tool_name || toolUse?.name);
  const path = lowerText(source.path || source.filePath || source.file_path || toolInput?.file_path);
  const command = lowerText(source.command || source.input || toolInput?.command || toolInput);
  const text = lowerText(source.text || source.message || source.content);

  if (type.includes('prompt') && (type.includes('accepted') || type.includes('start'))) {
    return stage('understanding');
  }
  if (type.includes('thinking') || type.includes('plan') || text.includes('plan')) {
    return stage('planning');
  }
  if (
    name === 'query' ||
    name.includes('tools/query') ||
    command.includes('tools/query.mjs') ||
    ((type.includes('tool') || toolUse) && (name.includes('query') || command.includes('/internal/query')))
  ) {
    return stage('querying');
  }
  if (
    type.includes('file') &&
    (path.includes('/scripts/') || path.startsWith('scripts/') || path.includes('scripts\\'))
  ) {
    return stage('coding');
  }
  if (
    type.includes('bash') ||
    type.includes('execution') ||
    name.includes('bash') ||
    name.includes('python') ||
    command.includes('python ') ||
    command.includes('node ')
  ) {
    return stage('running');
  }
  if (type.includes('assistant_delta') || type.includes('message_start') || type.includes('final')) {
    return stage('summarizing');
  }

  return null;
}

export function createStageEventController(): {
  next(event: unknown): StageEvent | null;
  reset(): void;
} {
  let lastStage: EnterpriseAiStage | null = null;

  return {
    next(event: unknown): StageEvent | null {
      const mapped = mapRuntimeEventToStage(event);
      if (!mapped || mapped.stage === lastStage) {
        return null;
      }
      lastStage = mapped.stage;
      return mapped;
    },
    reset(): void {
      lastStage = null;
    },
  };
}

function stage(stageName: Exclude<EnterpriseAiStage, 'done' | 'error'>): StageEvent {
  return {
    stage: stageName,
    text: STAGE_TEXT[stageName],
  };
}

function unwrapRuntimeEvent(event: unknown): unknown {
  if (isRecord(event) && 'raw' in event) {
    return event.raw;
  }
  return event;
}

function findNestedToolUse(event: Record<string, unknown>): Record<string, unknown> | null {
  const message = isRecord(event.message) ? event.message : event;
  if (!Array.isArray(message.content)) {
    return null;
  }

  for (const block of message.content) {
    if (isRecord(block) && block.type === 'tool_use') {
      return block;
    }
  }
  return null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

function lowerText(value: unknown): string {
  if (typeof value === 'string') {
    return value.toLowerCase();
  }
  if (typeof value === 'object' && value !== null) {
    return JSON.stringify(value).toLowerCase();
  }
  return '';
}
