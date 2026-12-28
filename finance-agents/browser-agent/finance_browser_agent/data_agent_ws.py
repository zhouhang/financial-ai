"""Browser-agent → data-agent WebSocket 传输。

单条主动出站 WS:connect 时发 hello 帧(system JWT + agent_id)鉴权;之后发"领域消息"
(客户端生成 id),等待匹配的 result 帧。后台 reader 解析响应并兑现挂起的 future,
event 帧交给 handoff 事件处理器。断线时挂起请求以异常结束,下次 request 自动重连。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import uuid
from typing import Any, Awaitable, Callable

import websockets

logger = logging.getLogger(__name__)

_REQUEST_TIMEOUT = 120.0
_CONNECT_TIMEOUT = 10.0
_RETRY_BACKOFF_SECONDS = (1.0, 3.0, 8.0)
_RELIABLE_EVENT_TYPES = {
    "authoring_status",
    "authoring_result_candidate",
    "authoring_validation_result",
    "authoring_handoff_requested",
}
_DEFAULT_PING_TIMEOUT_SECONDS = 20.0
EventHandler = Callable[[dict[str, Any]], Awaitable[None]]
StateProvider = Callable[[], dict[str, Any]]


def _is_transient_result_error(error: str) -> bool:
    text = str(error or "").lower()
    if not text:
        return False
    markers = (
        "无法建立 mcp sse",
        "等待 mcp 响应超时",
        "mcp 调用异常",
        "http 502",
        "http 503",
        "bad gateway",
        "service restart",
        "server rejected websocket connection",
        "transient authoring persistence failure",
    )
    return any(marker in text for marker in markers)


def _env_optional_positive_float(name: str, default: float | None) -> float | None:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    normalized = raw.strip().lower()
    if normalized in {"0", "false", "none", "off", "disable", "disabled"}:
        return None
    try:
        value = float(normalized)
    except ValueError:
        logger.warning("%s 配置无效: %r，使用默认值 %s", name, raw, default)
        return default
    return value if value > 0 else None


async def _default_connector(url: str):
    # Public WSS can cross multiple reverse proxies. Production collectors already send frequent
    # application messages (claim + heartbeat), so keep protocol pings opt-in to avoid proxy-level
    # pong loss tearing down otherwise healthy long-lived connections.
    ping_interval = _env_optional_positive_float("BROWSER_AGENT_WS_PING_INTERVAL_SECONDS", None)
    ping_timeout = _env_optional_positive_float(
        "BROWSER_AGENT_WS_PING_TIMEOUT_SECONDS",
        _DEFAULT_PING_TIMEOUT_SECONDS,
    )
    return await websockets.connect(
        url,
        max_size=None,
        proxy=None,
        ping_interval=ping_interval,
        ping_timeout=ping_timeout,
    )


class DataAgentWsClient:
    def __init__(
        self,
        *,
        ws_url: str,
        agent_id: str,
        max_concurrency: int,
        token_provider: Callable[[], str],
        connector: Callable[[str], Awaitable[Any]] = _default_connector,
        event_handler: EventHandler | None = None,
        capabilities: dict[str, Any] | None = None,
        state_provider: StateProvider | None = None,
    ) -> None:
        self._ws_url = ws_url
        self._agent_id = agent_id
        self._max_concurrency = max_concurrency
        self._token_provider = token_provider
        self._connector = connector
        self._event_handler = event_handler
        self._capabilities = dict(capabilities or {})
        self._state_provider = state_provider
        self._ws: Any = None
        self._pending: dict[str, asyncio.Future] = {}
        self._reader_task: asyncio.Task | None = None
        self._confirmed_event_tasks: set[asyncio.Task[None]] = set()
        self._connect_lock = asyncio.Lock()
        self._send_lock = asyncio.Lock()

    async def _send_json(self, payload: dict[str, Any]) -> None:
        async with self._send_lock:
            await self._ws.send(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))

    async def connect(self) -> bool:
        async with self._connect_lock:
            if self._ws is not None and self._reader_task and not self._reader_task.done():
                return True
            try:
                self._ws = await asyncio.wait_for(self._connector(self._ws_url), timeout=_CONNECT_TIMEOUT)
                dynamic_state = (
                    dict(self._state_provider() or {})
                    if self._state_provider is not None
                    else {}
                )
                await self._send_json({
                    "type": "hello",
                    "token": self._token_provider(),
                    "agent_id": self._agent_id,
                    "max_concurrency": self._max_concurrency,
                    "capabilities": self._capabilities,
                    **dynamic_state,
                })
                ack = json.loads(await asyncio.wait_for(self._ws.recv(), timeout=_CONNECT_TIMEOUT))
                if ack.get("type") != "hello_ack" or not ack.get("ok"):
                    logger.error("data-agent WS 鉴权失败: %s", ack)
                    await self._close()
                    return False
                self._reader_task = asyncio.create_task(self._reader())
                logger.info("data-agent WS 已连接: %s", self._ws_url)
                return True
            except Exception as exc:  # noqa: BLE001
                logger.error("data-agent WS 连接失败: %s", exc)
                await self._close()
                return False

    async def _close(self) -> None:
        ws, self._ws = self._ws, None
        if self._reader_task and not self._reader_task.done():
            self._reader_task.cancel()
        self._reader_task = None
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(ConnectionError("data-agent WS 已断开"))
        self._pending.clear()
        if ws is not None:
            try:
                await ws.close()
            except Exception:
                pass

    async def close(self) -> None:
        await self._close()

    def set_event_handler(self, event_handler: EventHandler | None) -> None:
        self._event_handler = event_handler

    async def _reader(self) -> None:
        try:
            async for raw in self._ws:
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                if msg.get("type") == "result":
                    fut = self._pending.pop(str(msg.get("id") or ""), None)
                    if fut and not fut.done():
                        fut.set_result(msg)
                elif msg.get("type") == "event":
                    if str(msg.get("command_id") or ""):
                        task = asyncio.create_task(self._handle_confirmed_event(msg))
                        self._confirmed_event_tasks.add(task)
                        task.add_done_callback(self._confirmed_event_tasks.discard)
                    elif self._event_handler is not None:
                        asyncio.create_task(self._event_handler(msg))
        except Exception as exc:  # noqa: BLE001
            logger.warning("data-agent WS 读取中断: %s", exc)
        finally:
            await self._close()

    async def _handle_confirmed_event(self, msg: dict[str, Any]) -> None:
        command_id = str(msg.get("command_id") or "")
        ok = self._event_handler is not None
        try:
            if self._event_handler is not None:
                await self._event_handler(msg)
        except Exception:  # noqa: BLE001
            ok = False
            logger.exception(
                "data-agent 下发事件执行失败: event=%s session_id=%s",
                str(msg.get("event") or ""),
                str(msg.get("session_id") or ""),
            )
        try:
            await self._send_json({
                "type": "authoring_command_ack",
                "command_id": command_id,
                "session_id": str(msg.get("session_id") or ""),
                "event": str(msg.get("event") or ""),
                "ok": ok,
            })
        except Exception:  # noqa: BLE001
            logger.warning(
                "data-agent 下发事件 ACK 发送失败: event=%s session_id=%s",
                str(msg.get("event") or ""),
                str(msg.get("session_id") or ""),
            )

    async def request(
        self,
        msg_type: str,
        payload: dict[str, Any],
        *,
        retry_on_disconnect: bool = False,
    ) -> dict[str, Any]:
        max_attempts = 1 + len(_RETRY_BACKOFF_SECONDS) if retry_on_disconnect else 1
        last_error = ""
        req_id = str(uuid.uuid4())
        for attempt_index in range(max_attempts):
            if self._ws is None or (self._reader_task and self._reader_task.done()):
                if not await self.connect():
                    last_error = "无法建立 data-agent WS 连接"
                    if retry_on_disconnect and attempt_index + 1 < max_attempts:
                        await asyncio.sleep(_RETRY_BACKOFF_SECONDS[attempt_index])
                        continue
                    return {"success": False, "error": last_error}
            fut: asyncio.Future = asyncio.get_event_loop().create_future()
            self._pending[req_id] = fut
            try:
                await self._send_json({"type": msg_type, "id": req_id, **payload})
                result = await asyncio.wait_for(fut, timeout=_REQUEST_TIMEOUT)
            except asyncio.TimeoutError:
                self._pending.pop(req_id, None)
                # 超时往往意味着连接已半开(没收到关闭帧、ping 超时又被中间代理掩盖),
                # reader 仍阻塞、ws 仍在。必须主动销毁连接,否则下次 request 会复用死连接、
                # 永不重连(生产里 win-1 因此卡约 11 分钟才恢复心跳)。
                await self._close()
                last_error = "等待 data-agent 响应超时"
                if retry_on_disconnect and attempt_index + 1 < max_attempts:
                    await asyncio.sleep(_RETRY_BACKOFF_SECONDS[attempt_index])
                    logger.warning(
                        "data-agent WS 请求 ACK 超时，准备重连重试: type=%s",
                        msg_type,
                    )
                    continue
                return {"success": False, "error": last_error}
            except asyncio.CancelledError:
                self._pending.pop(req_id, None)
                raise
            except Exception as exc:  # noqa: BLE001
                self._pending.pop(req_id, None)
                last_error = f"data-agent WS 发送失败: {exc}"
                await self._close()
                if attempt_index + 1 < max_attempts:
                    await asyncio.sleep(_RETRY_BACKOFF_SECONDS[attempt_index])
                    logger.warning("data-agent WS 请求断开，准备重连重试: type=%s error=%s", msg_type, exc)
                    continue
                return {"success": False, "error": last_error}
            if not result.get("ok"):
                error = str(result.get("error") or "data-agent 返回失败")
                if retry_on_disconnect and _is_transient_result_error(error) and attempt_index + 1 < max_attempts:
                    await asyncio.sleep(_RETRY_BACKOFF_SECONDS[attempt_index])
                    logger.warning("data-agent WS 请求返回瞬时失败，准备重试: type=%s error=%s", msg_type, error)
                    continue
                return {"success": False, "error": error}
            data = result.get("data")
            return data if isinstance(data, dict) else {"success": True, "data": data}
        return {"success": False, "error": last_error or "data-agent WS 请求失败"}

    async def send_event(self, payload: dict[str, Any]) -> dict[str, Any]:
        event_type = str(payload.get("type") or "")
        if event_type in _RELIABLE_EVENT_TYPES:
            return await self.request(
                event_type,
                {key: value for key, value in payload.items() if key not in {"type", "id"}},
                retry_on_disconnect=True,
            )
        if self._ws is None or (self._reader_task and self._reader_task.done()):
            if not await self.connect():
                return {"success": False, "error": "无法建立 data-agent WS 连接"}
        try:
            await self._send_json(payload)
            return {"success": True}
        except Exception as exc:  # noqa: BLE001
            return {"success": False, "error": f"data-agent WS 发送失败: {exc}"}

    async def report_risk_waiting(self, *, sync_job_id: str, reason: str, company_id: str = "",
                                  shop_id: str = "", data_source_id: str = "") -> dict:
        return await self.request("risk_waiting", {
            "sync_job_id": sync_job_id, "reason": reason, "company_id": company_id,
            "shop_id": shop_id, "data_source_id": data_source_id,
        })
