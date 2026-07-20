"""调用 finance-mcp 工具的 HTTP 客户端包装器。

所有规则管理和认证操作均通过 finance-mcp 的 MCP 工具完成，
data-agent 不再直接读取 JSON 配置文件或操作数据库。

MCP SSE 协议说明：
  - POST /messages/?session_id=xxx 投递请求，服务端返回 202 Accepted
  - 实际结果通过持续保持的 SSE 连接（/sse）异步推送回来
  - 使用 request_id 匹配请求与响应
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import uuid
from contextlib import suppress
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote, unquote

import httpx

from config import FINANCE_MCP_BASE_URL

logger = logging.getLogger(__name__)

_HTTP_TIMEOUT = httpx.Timeout(120.0, connect=10.0)
_SSE_TIMEOUT = httpx.Timeout(connect=10.0, read=None, write=10.0, pool=None)
_RESULT_WAIT_TIMEOUT = 180.0  # 等待 SSE 结果超时秒数
_PLATFORM_CONNECTION_MODE = os.getenv("PLATFORM_CONNECTION_MODE", "real").strip().lower() or "real"
_DATA_SOURCE_CONNECTION_MODE = (
    os.getenv("DATA_SOURCE_CONNECTION_MODE")
    or os.getenv("DATA_SOURCE_MODE")
    or "real"
).strip().lower() or "real"


def _new_mcp_async_client(timeout: httpx.Timeout) -> httpx.AsyncClient:
    """Create an MCP HTTP client isolated from local proxy environment variables."""
    return httpx.AsyncClient(timeout=timeout, trust_env=False)


def _get_result_wait_timeout(tool_name: str) -> float:
    """按工具类型返回结果等待超时。

    proc/recon 属于长任务，60 秒对真实文件偏紧，容易误判为失败。
    """
    if tool_name == "data_source_discover_datasets":
        return 300.0
    if tool_name == "data_source_refresh_dataset_semantic_profile":
        return 90.0
    if tool_name == "proc_execute":
        return 600.0
    if tool_name == "recon_execute":
        return 600.0
    if tool_name == "recon_diff_digestion":
        return 600.0
    return _RESULT_WAIT_TIMEOUT

# ===========================================================================
# MCP SSE 会话管理
# ===========================================================================

class _McpSession:
    """管理单个 MCP SSE 会话：维持 SSE 长连接并匹配请求/响应。"""

    def __init__(self):
        self.session_id: str | None = None
        self._pending: dict[int, asyncio.Future] = {}  # request_id -> Future
        self._req_counter = 0
        self._sse_task: asyncio.Task | None = None
        self._client: httpx.AsyncClient | None = None
        self._connect_lock = asyncio.Lock()

    def _next_id(self) -> int:
        self._req_counter += 1
        return self._req_counter

    async def connect(self) -> bool:
        """建立 SSE 长连接，获取 session_id，完成 MCP 游标握手，并启动后台监听任务。"""
        async with self._connect_lock:
            if self._sse_task and not self._sse_task.done():
                return self.session_id is not None

            try:
                logger.info("建立 MCP SSE 长连接...")
                self._client = _new_mcp_async_client(_SSE_TIMEOUT)
                session_ready = asyncio.get_running_loop().create_future()
                self._sse_task = asyncio.create_task(
                    self._sse_listener(session_ready)
                )
                # 等待 session_id 就绪（最多 15 秒）
                await asyncio.wait_for(session_ready, timeout=15.0)
                if not self.session_id:
                    await self._close_failed_connection()
                    return False
                # 完成 MCP 协议握手
                await self._handshake()
                return True
            except asyncio.TimeoutError:
                logger.error("等待 SSE session_id 超时")
                await self._close_failed_connection()
                return False
            except Exception as e:
                logger.error(f"SSE 连接失败: {e}", exc_info=True)
                await self._close_failed_connection()
                return False

    async def _close_failed_connection(self) -> None:
        """清理失败或半初始化的 SSE 连接。"""
        sse_task = self._sse_task
        client = self._client

        self.session_id = None
        self._sse_task = None
        self._client = None

        if sse_task is not None and not sse_task.done():
            sse_task.cancel()
            with suppress(asyncio.CancelledError):
                await sse_task

        if client is not None:
            with suppress(Exception):
                await client.aclose()

    async def _handshake(self):
        """完成 MCP 协议握手：发送 initialize 并等待响应，再发 notifications/initialized。"""
        logger.info("开始 MCP 协议握手...")
        
        # 发送 initialize 请求
        init_id = self._next_id()
        loop = asyncio.get_event_loop()
        fut: asyncio.Future = loop.create_future()
        self._pending[init_id] = fut
        
        init_body = {
            "jsonrpc": "2.0",
            "id": init_id,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "data-agent", "version": "1.0"},
            },
        }
        async with _new_mcp_async_client(_HTTP_TIMEOUT) as c:
            r = await c.post(
                f"{FINANCE_MCP_BASE_URL}/messages/?session_id={self.session_id}",
                json=init_body,
            )
        if r.status_code not in (200, 202):
            self._pending.pop(init_id, None)
            raise RuntimeError(f"initialize 失败: {r.status_code} {r.text}")
        
        # 等待 initialize 响应
        try:
            await asyncio.wait_for(fut, timeout=10.0)
        except asyncio.TimeoutError:
            self._pending.pop(init_id, None)
            raise RuntimeError("initialize 响应超时")
        
        # 发送 notifications/initialized
        notif_body = {"jsonrpc": "2.0", "method": "notifications/initialized"}
        async with _new_mcp_async_client(_HTTP_TIMEOUT) as c:
            await c.post(
                f"{FINANCE_MCP_BASE_URL}/messages/?session_id={self.session_id}",
                json=notif_body,
            )
        
        logger.info("MCP 协议握手完成")

    async def _sse_listener(self, session_ready: asyncio.Future):
        """后台持续监听 SSE 事件流，将结果分发给等待中的 Future。"""
        try:
            async with self._client.stream("GET", f"{FINANCE_MCP_BASE_URL}/sse") as resp:
                if resp.status_code != 200:
                    logger.error(f"SSE 连接失败: {resp.status_code}")
                    if not session_ready.done():
                        session_ready.set_result(None)
                    return

                is_endpoint_event = False
                event_type: str | None = None
                data_lines: list[str] = []

                async for line in resp.aiter_lines():
                    logger.debug(f"SSE 原始行: {line!r}")

                    if line.startswith("event:"):
                        event_type = line[6:].strip()
                        continue

                    if line.startswith("data:"):
                        data_lines.append(line[5:].strip())
                        continue

                    if line == "":  # 空行 = 事件结束
                        data_str = "\n".join(data_lines)
                        data_lines = []

                        if event_type == "endpoint":
                            # 解析 session_id
                            decoded = unquote(data_str)
                            m = re.search(r"session_id=([^&\s]+)", decoded)
                            if m:
                                self.session_id = m.group(1)
                                logger.info(f"MCP session_id 就绪: {self.session_id}")
                                if not session_ready.done():
                                    session_ready.set_result(self.session_id)

                        elif event_type == "message" and data_str:
                            # JSON-RPC 响应，按 id 分发
                            try:
                                msg = json.loads(data_str)
                                req_id = msg.get("id")
                                if req_id is not None and req_id in self._pending:
                                    fut = self._pending.pop(req_id)
                                    if not fut.done():
                                        fut.set_result(msg)
                            except Exception as e:
                                logger.error(f"解析 SSE 消息失败: {e}, data={data_str!r}")

                        event_type = None

        except asyncio.CancelledError:
            logger.info("SSE 监听任务已取消")
        except Exception as e:
            logger.error(f"SSE 监听异常: {e}", exc_info=True)
        finally:
            # 将所有等待中的 Future 标记为错误
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(RuntimeError("SSE 连接已断开"))
            self._pending.clear()
            self.session_id = None
            self._sse_task = None
            client = self._client
            self._client = None
            if not session_ready.done():
                session_ready.set_result(None)
            if client is not None:
                with suppress(Exception):
                    await client.aclose()

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """发送工具调用请求并等待 SSE 响应。"""
        # 确保连接就绪
        if not self.session_id or (self._sse_task and self._sse_task.done()):
            ok = await self.connect()
            if not ok:
                return {"success": False, "error": "无法建立 MCP SSE 连接"}

        result_wait_timeout = _get_result_wait_timeout(tool_name)
        req_id = self._next_id()
        loop = asyncio.get_event_loop()
        fut: asyncio.Future = loop.create_future()
        self._pending[req_id] = fut

        request_body = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "tools/call",
            "params": {
                "name": tool_name,
                "arguments": arguments,
            },
        }

        try:
            async with _new_mcp_async_client(_HTTP_TIMEOUT) as post_client:
                resp = await post_client.post(
                    f"{FINANCE_MCP_BASE_URL}/messages/?session_id={self.session_id}",
                    json=request_body,
                )

            if resp.status_code not in (200, 202):
                self._pending.pop(req_id, None)
                logger.error(f"MCP 投递失败: {resp.status_code}, {resp.text}")
                # session 过期时重置
                if resp.status_code in (400, 404):
                    logger.info("session 可能已过期，重置连接")
                    self.session_id = None
                    if self._sse_task:
                        self._sse_task.cancel()
                return {"success": False, "error": f"MCP 投递失败: {resp.status_code}"}

            logger.info(f"MCP 请求已投递 (id={req_id}, tool={tool_name})，等待 SSE 响应...")

            # 等待 SSE 推送结果
            try:
                jsonrpc_resp = await asyncio.wait_for(fut, timeout=result_wait_timeout)
            except asyncio.TimeoutError:
                self._pending.pop(req_id, None)
                logger.error(
                    "等待 MCP 响应超时: tool=%s timeout=%ss",
                    tool_name,
                    result_wait_timeout,
                )
                return {
                    "success": False,
                    "error": f"等待 MCP 响应超时（{int(result_wait_timeout)}秒）",
                }

            # 提取结果
            if "error" in jsonrpc_resp:
                err = jsonrpc_resp["error"]
                logger.error(f"MCP 工具返回错误: {err}")
                return {"success": False, "error": err.get("message", str(err))}

            result = jsonrpc_resp.get("result", {})
            # result 通常是 {"content": [{"type": "text", "text": "..."}]}
            if isinstance(result, dict) and "content" in result:
                content = result["content"]
                if isinstance(content, list) and content:
                    text = content[0].get("text", "")
                    # 检查 isError 标志——MCP schema 校验失败时 isError=true
                    if result.get("isError"):
                        logger.error(f"MCP 工具执行错误: {text}")
                        return {"success": False, "error": text}
                    try:
                        return json.loads(text)
                    except Exception:
                        if any(marker in text for marker in ("失败", "错误", "无效", "过期", "未提供")):
                            return {"success": False, "error": text}
                        return {"success": True, "result": text}
            return result

        except Exception as e:
            self._pending.pop(req_id, None)
            logger.error(f"MCP 调用异常: {e}", exc_info=True)
            return {"success": False, "error": str(e)}


# 全局单例会话
_mcp_session = _McpSession()


# ===========================================================================
# 底层：公共调用入口
# ===========================================================================

async def call_mcp_tool(tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """调用 finance-mcp 工具。

    通过 MCP SSE 协议调用 finance-mcp 服务：
    - 维持持久 SSE 长连接接收结果
    - POST /messages/ 投递请求（服务端返回 202）
    - 等待 SSE 流推送 JSON-RPC 响应
    """
    return await _mcp_session.call_tool(tool_name, arguments)


# ===========================================================================
# 高级辅助函数 - 认证
# ===========================================================================

async def auth_login(username: str, password: str) -> dict[str, Any]:
    """用户登录"""
    return await call_mcp_tool("auth_login", {
        "username": username,
        "password": password,
    })


async def auth_register(username: str, password: str, **kwargs) -> dict[str, Any]:
    """用户注册"""
    args = {"username": username, "password": password}
    args.update(kwargs)
    return await call_mcp_tool("auth_register", args)


async def auth_me(token: str) -> dict[str, Any]:
    """获取当前用户信息"""
    return await call_mcp_tool("auth_me", {"auth_token": token})


# ===========================================================================
# 高级辅助函数 - 规则选择
# ===========================================================================

async def list_available_rules(auth_token: str) -> list[dict[str, str]]:
    """从任务列表中提取当前用户可用规则。

    Returns:
        [{"rule_code": "...", "name": "...", "task_name": "..."}, ...]
    """
    result = await list_user_tasks(auth_token)
    if not result.get("success"):
        logger.error(f"查询任务列表失败: {result.get('error')}")
        return []

    flattened_rules: list[dict[str, str]] = []
    seen_rule_codes: set[str] = set()
    for task in result.get("tasks", []):
        task_name = str(task.get("task_name") or "").strip()
        for rule in task.get("rules", []):
            rule_code = str(rule.get("rule_code") or "").strip()
            rule_name = str(rule.get("name") or rule_code or task_name).strip()
            if not rule_name or rule_code in seen_rule_codes:
                continue
            seen_rule_codes.add(rule_code)
            flattened_rules.append({
                "rule_code": rule_code,
                "name": rule_name,
                "task_name": task_name,
            })
    return flattened_rules


# ══════════════════════════════════════════════════════════════════════════════
# 管理员功能
# ══════════════════════════════════════════════════════════════════════════════

async def admin_login(username: str, password: str) -> dict[str, Any]:
    """管理员登录"""
    return await call_mcp_tool("admin_login", {
        "username": username,
        "password": password,
    })


async def create_company(admin_token: str, name: str) -> dict[str, Any]:
    """管理员创建公司"""
    return await call_mcp_tool("create_company", {
        "admin_token": admin_token,
        "name": name,
    })


async def create_department(admin_token: str, company_id: str, name: str) -> dict[str, Any]:
    """管理员创建部门"""
    return await call_mcp_tool("create_department", {
        "admin_token": admin_token,
        "company_id": company_id,
        "name": name,
    })


async def list_company(admin_token: str = "") -> dict[str, Any]:
    """获取公司列表。

    - 未传 admin_token: 注册/公开流程
    - 传入 admin_token: 管理员流程
    """
    args: dict[str, Any] = {}
    if admin_token:
        args["admin_token"] = admin_token
    return await call_mcp_tool("list_company", args)


async def get_admin_view(admin_token: str) -> dict[str, Any]:
    """获取管理员视图"""
    return await call_mcp_tool("get_admin_view", {
        "admin_token": admin_token,
    })


async def list_departments(company_id: str) -> dict[str, Any]:
    """获取指定公司的部门列表。"""
    return await call_mcp_tool("list_departments", {
        "company_id": company_id,
    })


# ══════════════════════════════════════════════════════════════════════════════
# 会话管理
# ══════════════════════════════════════════════════════════════════════════════

async def create_conversation(auth_token: str, title: str = None) -> dict[str, Any]:
    """创建新会话"""
    args = {"auth_token": auth_token}
    if title:
        args["title"] = title
    return await call_mcp_tool("create_conversation", args)


async def list_conversations(auth_token: str, limit: int = 50, offset: int = 0) -> dict[str, Any]:
    """获取用户的会话列表"""
    return await call_mcp_tool("list_conversations", {
        "auth_token": auth_token,
        "limit": limit,
        "offset": offset,
    })


async def get_conversation(auth_token: str, conversation_id: str) -> dict[str, Any]:
    """获取单个会话详情（包含消息）"""
    return await call_mcp_tool("get_conversation", {
        "auth_token": auth_token,
        "conversation_id": conversation_id,
    })


async def delete_conversation(auth_token: str, conversation_id: str) -> dict[str, Any]:
    """删除会话"""
    return await call_mcp_tool("delete_conversation", {
        "auth_token": auth_token,
        "conversation_id": conversation_id,
    })


async def save_message(auth_token: str, conversation_id: str, role: str, content: str, metadata: dict = None, attachments: list = None) -> dict[str, Any]:
    """保存消息到会话（支持附件）"""
    args = {
        "auth_token": auth_token,
        "conversation_id": conversation_id,
        "role": role,
        "content": content,
    }
    if metadata:
        args["metadata"] = metadata
    if attachments:
        args["attachments"] = attachments
    return await call_mcp_tool("save_message", args)


# ══════════════════════════════════════════════════════════════════════════════
# 高级辅助函数 - Proc 模块（任务管理）
# ══════════════════════════════════════════════════════════════════════════════

async def list_user_tasks(auth_token: str) -> dict[str, Any]:
    """获取当前用户可用任务列表。
    
    Args:
        auth_token: JWT token（用户登录后获取，必填）
        
    Returns:
        {
            "success": bool,
            "count": int,
            "tasks": list[dict],
            "message": str
        }
    """
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    return await call_mcp_tool("list_user_tasks", {"auth_token": auth_token})


async def get_file_validation_rule(rule_code: str, auth_token: str = "") -> dict[str, Any]:
    """根据 rule_code 获取文件校验规则 JSON（通过 rule_detail 服务，rule_type=file）
    
    Args:
        rule_code: 规则编码
        auth_token: JWT token（可选）
        
    Returns:
        {
            "success": bool,
            "rule_code": str,
            "data": dict,  # 包含 id, user_id, rule_code, rule, rule_type, remark
            "message": str
        }
    """
    args: dict[str, Any] = {"rule_code": rule_code}
    if auth_token:
        args["auth_token"] = auth_token
    return await call_mcp_tool("get_rule", args)


async def save_rule(
    auth_token: str,
    *,
    rule_code: str,
    name: str,
    rule: dict[str, Any],
    rule_type: str,
    remark: str = "",
    task_id: int | None = None,
    supported_entry_modes: list[str] | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """保存或更新 rule_detail 规则。"""
    args: dict[str, Any] = {
      "auth_token": auth_token,
      "rule_code": rule_code,
      "name": name,
      "rule": rule,
      "rule_type": rule_type,
      "remark": remark,
      "overwrite": overwrite,
    }
    if task_id is not None:
        args["task_id"] = task_id
    if supported_entry_modes:
        args["supported_entry_modes"] = supported_entry_modes
    return await call_mcp_tool("save_rule", args)


async def validate_files(
    uploaded_files: list[dict[str, Any]],
    rule_code: str,
    auth_token: str = "",
) -> dict[str, Any]:
    """根据规则编码校验上传文件列表，判断每个文件属于哪个预定义的表。
    
    Args:
        uploaded_files: 上传文件列表，格式 [{"file_name": "xxx.xlsx", "columns": ["列1", ...]}]
        rule_code: 文件校验规则编码，用于从数据库查询对应的校验规则配置
        
    Returns:
        {
            "success": bool,
            "matched_results": [{"file_name": str, "table_id": str, "table_name": str}],
            "unmatched_files": [str],
            "message": str,
            # 失败时还包含:
            "error": str,
            "missing_tables": [{"table_id": str, "table_name": str}]
        }
    """
    args = {
        "uploaded_files": uploaded_files,
        "rule_code": rule_code,
    }
    if auth_token:
        args["auth_token"] = auth_token
    return await call_mcp_tool("validate_files", args)


async def execute_proc_rule(
    uploaded_files: list[dict[str, Any]],
    rule_code: str,
    auth_token: str = "",
    dataset_inputs: list[dict[str, Any]] | None = None,
    input_plan_json: dict[str, Any] | None = None,
) -> dict[str, Any]:
    args: dict[str, Any] = {
        "uploaded_files": uploaded_files,
        "rule_code": rule_code,
    }
    if auth_token:
        args["auth_token"] = auth_token
    if dataset_inputs is not None:
        args["dataset_inputs"] = dataset_inputs
    if input_plan_json:
        args["input_plan_json"] = input_plan_json
    return await call_mcp_tool("proc_execute", args)


async def execute_recon(
    *,
    validated_inputs: list[dict[str, Any]] | None = None,
    validated_files: list[dict[str, Any]] | None = None,
    rule_code: str,
    rule_id: str = "",
    auth_token: str = "",
    run_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """执行对账任务（支持对账），根据规则对源文件与目标文件进行数据比对。
    
    Args:
        validated_inputs: 统一输入列表。
            - file: {"table_name": str, "input_type": "file", "file_path": str}
            - dataset: {"table_name": str, "input_type": "dataset",
                        "dataset_ref": {"source_type": "db|api", "source_key": str, "query": dict}}
        validated_files: 兼容旧格式的文件输入，格式 [{"file_path": str, "table_name": str}]
        rule_code: 规则编码，用于从 rule_detail 表获取规则定义
        rule_id: 要执行的对账规则 ID（可选）
        
    Returns:
        {
            "success": bool,
            "rule_code": str,
            "rule_type": str,  # "recon" 或 "normal_reconc"
            "total_rules": int,
            "success_count": int,
            "results": [{
                "success": bool,
                "rule_id": str,
                "rule_name": str,
                "source_file": str,
                "target_file": str,
                "source_rows": int,
                "target_rows": int,
                "matched_with_diff": int,
                "source_only": int,
                "target_only": int,
                "matched_exact": int,
                "output_file": str,
                "message": str
            }]
        }
    """
    args: dict[str, Any] = {
        "rule_code": rule_code,
    }
    if validated_inputs is not None:
        args["validated_inputs"] = validated_inputs
    if validated_files is not None:
        args["validated_files"] = validated_files
    if rule_id:
        args["rule_id"] = rule_id
    if auth_token:
        args["auth_token"] = auth_token
    if run_context is not None:
        args["run_context"] = dict(run_context)
    return await call_mcp_tool("recon_execute", args)


# ══════════════════════════════════════════════════════════════════════════════
# 高级辅助函数 - 自动对账与异常闭环
# ══════════════════════════════════════════════════════════════════════════════

async def recon_auto_task_list(
    auth_token: str,
    *,
    include_disabled: bool = True,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    return await call_mcp_tool(
        "recon_auto_task_list",
        {
            "auth_token": auth_token,
            "include_disabled": include_disabled,
            "limit": limit,
            "offset": offset,
        },
    )


async def recon_auto_task_get(auth_token: str, auto_task_id: str) -> dict[str, Any]:
    return await call_mcp_tool(
        "recon_auto_task_get",
        {"auth_token": auth_token, "auto_task_id": auto_task_id},
    )


async def recon_auto_task_create(auth_token: str, payload: dict[str, Any]) -> dict[str, Any]:
    return await call_mcp_tool("recon_auto_task_create", {"auth_token": auth_token, **(payload or {})})


async def recon_auto_task_update(auth_token: str, auto_task_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    return await call_mcp_tool(
        "recon_auto_task_update",
        {"auth_token": auth_token, "auto_task_id": auto_task_id, **(payload or {})},
    )


async def recon_auto_task_delete(auth_token: str, auto_task_id: str) -> dict[str, Any]:
    return await call_mcp_tool(
        "recon_auto_task_delete",
        {"auth_token": auth_token, "auto_task_id": auto_task_id},
    )


async def recon_auto_run_create(auth_token: str, payload: dict[str, Any]) -> dict[str, Any]:
    return await call_mcp_tool("recon_auto_run_create", {"auth_token": auth_token, **(payload or {})})


async def recon_auto_run_update(auth_token: str, auto_run_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    return await call_mcp_tool(
        "recon_auto_run_update",
        {"auth_token": auth_token, "auto_run_id": auto_run_id, **(payload or {})},
    )


async def recon_auto_run_list(
    auth_token: str,
    *,
    auto_task_id: str = "",
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    args: dict[str, Any] = {
        "auth_token": auth_token,
        "limit": limit,
        "offset": offset,
    }
    if auto_task_id:
        args["auto_task_id"] = auto_task_id
    return await call_mcp_tool("recon_auto_run_list", args)


async def recon_auto_run_get(auth_token: str, auto_run_id: str) -> dict[str, Any]:
    return await call_mcp_tool(
        "recon_auto_run_get",
        {"auth_token": auth_token, "auto_run_id": auto_run_id},
    )


async def recon_auto_run_rerun(auth_token: str, auto_run_id: str, reason: str = "") -> dict[str, Any]:
    return await call_mcp_tool(
        "recon_auto_run_rerun",
        {"auth_token": auth_token, "auto_run_id": auto_run_id, "reason": reason},
    )


async def recon_auto_run_verify(auth_token: str, auto_run_id: str, reason: str = "") -> dict[str, Any]:
    return await call_mcp_tool(
        "recon_auto_run_verify",
        {"auth_token": auth_token, "auto_run_id": auto_run_id, "reason": reason},
    )


async def recon_auto_run_job_create(auth_token: str, payload: dict[str, Any]) -> dict[str, Any]:
    return await call_mcp_tool("recon_auto_run_job_create", {"auth_token": auth_token, **(payload or {})})


async def recon_auto_run_job_update(auth_token: str, run_job_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    return await call_mcp_tool(
        "recon_auto_run_job_update",
        {"auth_token": auth_token, "run_job_id": run_job_id, **(payload or {})},
    )


async def recon_auto_run_exceptions(
    auth_token: str,
    auto_run_id: str,
    *,
    limit: int = 500,
    offset: int = 0,
) -> dict[str, Any]:
    return await call_mcp_tool(
        "recon_auto_run_exceptions",
        {
            "auth_token": auth_token,
            "auto_run_id": auto_run_id,
            "limit": limit,
            "offset": offset,
        },
    )


async def recon_exception_get(auth_token: str, exception_id: str) -> dict[str, Any]:
    return await call_mcp_tool(
        "recon_exception_get",
        {"auth_token": auth_token, "exception_id": exception_id},
    )


async def recon_exception_create(auth_token: str, payload: dict[str, Any]) -> dict[str, Any]:
    return await call_mcp_tool("recon_exception_create", {"auth_token": auth_token, **(payload or {})})


async def recon_exception_update(auth_token: str, exception_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    return await call_mcp_tool(
        "recon_exception_update",
        {"auth_token": auth_token, "exception_id": exception_id, **(payload or {})},
    )


# ══════════════════════════════════════════════════════════════════════════════
# 高级辅助函数 - execution_*（新模型）
# ══════════════════════════════════════════════════════════════════════════════

async def execution_scheme_list(
    auth_token: str,
    *,
    include_disabled: bool = True,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    return await call_mcp_tool(
        "execution_scheme_list",
        {
            "auth_token": auth_token,
            "include_disabled": include_disabled,
            "limit": limit,
            "offset": offset,
        },
    )


async def execution_scheme_get(
    auth_token: str,
    *,
    scheme_id: str = "",
    scheme_code: str = "",
) -> dict[str, Any]:
    args: dict[str, Any] = {"auth_token": auth_token}
    if scheme_id:
        args["scheme_id"] = scheme_id
    if scheme_code:
        args["scheme_code"] = scheme_code
    return await call_mcp_tool("execution_scheme_get", args)


async def execution_scheme_create(auth_token: str, payload: dict[str, Any]) -> dict[str, Any]:
    return await call_mcp_tool("execution_scheme_create", {"auth_token": auth_token, **(payload or {})})


async def execution_scheme_update(auth_token: str, scheme_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    return await call_mcp_tool(
        "execution_scheme_update",
        {"auth_token": auth_token, "scheme_id": scheme_id, **(payload or {})},
    )


async def execution_scheme_delete(auth_token: str, scheme_id: str) -> dict[str, Any]:
    return await call_mcp_tool(
        "execution_scheme_delete",
        {"auth_token": auth_token, "scheme_id": scheme_id},
    )


async def execution_run_plan_list(
    auth_token: str,
    *,
    include_disabled: bool = True,
    limit: int = 100,
    offset: int = 0,
    scheme_code: str = "",
) -> dict[str, Any]:
    args: dict[str, Any] = {
        "auth_token": auth_token,
        "include_disabled": include_disabled,
        "limit": limit,
        "offset": offset,
    }
    if scheme_code:
        args["scheme_code"] = scheme_code
    return await call_mcp_tool("execution_run_plan_list", args)


async def execution_run_plan_get(
    auth_token: str,
    *,
    plan_id: str = "",
    plan_code: str = "",
) -> dict[str, Any]:
    args: dict[str, Any] = {"auth_token": auth_token}
    if plan_id:
        args["plan_id"] = plan_id
    if plan_code:
        args["plan_code"] = plan_code
    return await call_mcp_tool("execution_run_plan_get", args)


async def execution_run_plan_create(auth_token: str, payload: dict[str, Any]) -> dict[str, Any]:
    return await call_mcp_tool(
        "execution_run_plan_create",
        {"auth_token": auth_token, **(payload or {})},
    )


async def execution_run_plan_update(
    auth_token: str,
    plan_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    return await call_mcp_tool(
        "execution_run_plan_update",
        {"auth_token": auth_token, "plan_id": plan_id, **(payload or {})},
    )


async def execution_run_plan_delete(
    auth_token: str,
    plan_id: str,
    plan_code: str | None = None,
) -> dict[str, Any]:
    return await call_mcp_tool(
        "execution_run_plan_delete",
        {
            "auth_token": auth_token,
            "plan_id": plan_id,
            **({"plan_code": plan_code} if str(plan_code or "").strip() else {}),
        },
    )


async def execution_run_list(
    auth_token: str,
    *,
    limit: int = 100,
    offset: int = 0,
    scheme_code: str = "",
    plan_code: str = "",
    keyword: str = "",
    started_at_from: str = "",
    started_at_to: str = "",
) -> dict[str, Any]:
    args: dict[str, Any] = {"auth_token": auth_token, "limit": limit, "offset": offset}
    if scheme_code:
        args["scheme_code"] = scheme_code
    if plan_code:
        args["plan_code"] = plan_code
    keyword_text = str(keyword or "").strip()
    if keyword_text:
        args["keyword"] = keyword_text
    if started_at_from:
        args["started_at_from"] = started_at_from
    if started_at_to:
        args["started_at_to"] = started_at_to
    return await call_mcp_tool("execution_run_list", args)


async def execution_run_get(auth_token: str, run_id: str) -> dict[str, Any]:
    return await call_mcp_tool(
        "execution_run_get",
        {"auth_token": auth_token, "run_id": run_id},
    )


async def execution_run_create(auth_token: str, payload: dict[str, Any]) -> dict[str, Any]:
    return await call_mcp_tool("execution_run_create", {"auth_token": auth_token, **(payload or {})})


async def execution_run_update(auth_token: str, run_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    return await call_mcp_tool(
        "execution_run_update",
        {"auth_token": auth_token, "run_id": run_id, **(payload or {})},
    )


async def execution_run_delete(auth_token: str, run_id: str) -> dict[str, Any]:
    return await call_mcp_tool(
        "execution_run_delete",
        {"auth_token": auth_token, "run_id": run_id},
    )


async def execution_run_exceptions(
    auth_token: str,
    run_id: str,
    *,
    limit: int = 500,
    offset: int = 0,
    include_closed: bool = False,
) -> dict[str, Any]:
    return await call_mcp_tool(
        "execution_run_exceptions",
        {
            "auth_token": auth_token,
            "run_id": run_id,
            "limit": limit,
            "offset": offset,
            "include_closed": include_closed,
        },
    )


async def execution_run_public_exception_bundle(
    run_id: str,
    *,
    owner_identifier: str = "",
    limit: int = 100,
    offset: int = 0,
    include_closed: bool = False,
) -> dict[str, Any]:
    return await call_mcp_tool(
        "execution_run_public_exception_bundle",
        {
            "run_id": run_id,
            "owner_identifier": owner_identifier,
            "limit": limit,
            "offset": offset,
            "include_closed": include_closed,
        },
    )


async def recon_digest_public_bundle(
    token: str,
    view: str,
    *,
    line_limit: int = 500,
) -> dict[str, Any]:
    return await call_mcp_tool(
        "recon_digest_public_bundle",
        {"token": token, "view": view, "line_limit": line_limit},
    )


async def recon_digest_public_export(
    token: str,
    view: str,
    *,
    recon_type: str = "",
) -> dict[str, Any]:
    return await call_mcp_tool(
        "recon_digest_public_export",
        {"token": token, "view": view, "recon_type": recon_type},
    )


async def recon_digest_detail_link_create(auth_token: str, payload: dict[str, Any]) -> dict[str, Any]:
    return await call_mcp_tool(
        "recon_digest_detail_link_create",
        {"auth_token": auth_token, **(payload or {})},
    )


async def recon_digest_subscription_upsert(
    auth_token: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    return await call_mcp_tool(
        "recon_digest_subscription_upsert",
        {"auth_token": auth_token, **(payload or {})},
    )


async def recon_digest_subscription_list(
    auth_token: str,
    *,
    company_id: str = "",
    period: str = "daily",
    view: str = "",
) -> dict[str, Any]:
    return await call_mcp_tool(
        "recon_digest_subscription_list",
        {
            "auth_token": auth_token,
            "company_id": company_id,
            "period": period,
            "view": view,
        },
    )


async def recon_digest_finalize_daily(
    auth_token: str,
    *,
    company_id: str = "",
    biz_date: str,
    view: str = "",
    dry_run: bool = False,
) -> dict[str, Any]:
    return await call_mcp_tool(
        "recon_digest_finalize_daily",
        {
            "auth_token": auth_token,
            "company_id": company_id,
            "biz_date": biz_date,
            "view": view,
            "dry_run": dry_run,
        },
    )


async def recon_digest_delivery_record(
    auth_token: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    return await call_mcp_tool(
        "recon_digest_delivery_record",
        {"auth_token": auth_token, **(payload or {})},
    )


async def execution_run_exception_list(
    auth_token: str,
    run_id: str,
    *,
    limit: int = 500,
    offset: int = 0,
    include_closed: bool = False,
) -> dict[str, Any]:
    return await execution_run_exceptions(
        auth_token,
        run_id,
        limit=limit,
        offset=offset,
        include_closed=include_closed,
    )


async def execution_run_exception_get(auth_token: str, exception_id: str) -> dict[str, Any]:
    return await call_mcp_tool(
        "execution_run_exception_get",
        {"auth_token": auth_token, "exception_id": exception_id},
    )


async def execution_run_exception_create(auth_token: str, payload: dict[str, Any]) -> dict[str, Any]:
    return await call_mcp_tool(
        "execution_run_exception_create",
        {"auth_token": auth_token, **(payload or {})},
    )


async def execution_run_exception_update(
    auth_token: str,
    exception_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    return await call_mcp_tool(
        "execution_run_exception_update",
        {"auth_token": auth_token, "exception_id": exception_id, **(payload or {})},
    )


async def execution_run_exception_bulk_update_by_owner(
    auth_token: str,
    run_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    return await call_mcp_tool(
        "execution_run_exception_bulk_update_by_owner",
        {"auth_token": auth_token, "run_id": run_id, **(payload or {})},
    )


async def execution_run_exception_clear_by_run(auth_token: str, run_id: str) -> dict[str, Any]:
    return await call_mcp_tool(
        "execution_run_exception_clear_by_run",
        {"auth_token": auth_token, "run_id": run_id},
    )


async def execution_run_exception_list_pending_todo_batches(
    auth_token: str,
    *,
    limit: int = 200,
    max_age_days: int = 30,
) -> dict[str, Any]:
    """列出仍待处理且已建钉钉待办的异常批次（按 run_id + owner + todo 去重）。"""
    return await call_mcp_tool(
        "execution_run_exception_list_pending_todo_batches",
        {"auth_token": auth_token, "limit": limit, "max_age_days": max_age_days},
    )


async def execution_proc_draft_trial(auth_token: str, payload: dict[str, Any]) -> dict[str, Any]:
    return await call_mcp_tool(
        "execution_proc_draft_trial",
        {"auth_token": auth_token, **(payload or {})},
    )


async def execution_recon_draft_trial(auth_token: str, payload: dict[str, Any]) -> dict[str, Any]:
    return await call_mcp_tool(
        "execution_recon_draft_trial",
        {"auth_token": auth_token, **(payload or {})},
    )


async def execution_proc_rule_compatibility_check(
    auth_token: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    return await call_mcp_tool(
        "execution_proc_rule_compatibility_check",
        {"auth_token": auth_token, **(payload or {})},
    )


async def execution_recon_rule_compatibility_check(
    auth_token: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    return await call_mcp_tool(
        "execution_recon_rule_compatibility_check",
        {"auth_token": auth_token, **(payload or {})},
    )


# ══════════════════════════════════════════════════════════════════════════════
# 高级辅助函数 - Platform 连接中心（店铺授权）
# ══════════════════════════════════════════════════════════════════════════════

_MOCK_PLATFORM_NAME_MAP: dict[str, str] = {
    "taobao": "淘宝/天猫",
    "tmall": "淘宝/天猫",
    "alipay": "支付宝",
    "douyin_shop": "抖店",
    "kuaishou": "快手小店",
    "jd": "京东",
}
_MOCK_PLATFORM_ORDER: tuple[str, ...] = ("taobao", "alipay")
_MOCK_AUTH_SESSIONS: dict[str, dict[str, Any]] = {}
_MOCK_CONNECTIONS_BY_USER: dict[str, list[dict[str, Any]]] = {}


def _normalize_platform_code(platform_code: str) -> str:
    normalized = str(platform_code or "").strip()
    return "taobao" if normalized == "tmall" else normalized


def _platform_name(platform_code: str) -> str:
    normalized = _normalize_platform_code(platform_code)
    return _MOCK_PLATFORM_NAME_MAP.get(normalized, normalized)


def _normalize_mode(mode: str = "", *, default_mode: str | None = None) -> str:
    normalized = (mode or "").strip().lower()
    if normalized in {"mock", "real"}:
        return normalized
    resolved_default = default_mode if default_mode in {"mock", "real"} else _PLATFORM_CONNECTION_MODE
    return resolved_default if resolved_default in {"mock", "real"} else "real"


def _is_mock_source_id(source_id: str) -> bool:
    return str(source_id or "").strip().startswith("mock-source-")


def _attach_mode(result: dict[str, Any], mode: str) -> dict[str, Any]:
    if not isinstance(result, dict):
        return {"success": False, "mode": mode, "error": "MCP 返回结果格式无效"}
    if str(result.get("mode") or "").strip():
        return result
    return {**result, "mode": mode}


def _auth_user_key(auth_token: str) -> str:
    if not auth_token:
        return "anonymous"
    return hashlib.sha1(auth_token.encode("utf-8")).hexdigest()[:16]


def _is_unknown_tool_error(error: Any) -> bool:
    text = str(error or "").lower()
    if not text:
        return False
    markers = [
        "未知的工具",
        "no such tool",
        "unknown tool",
    ]
    return any(marker in text for marker in markers)


def _mock_seed_connections(user_key: str) -> list[dict[str, Any]]:
    existing = _MOCK_CONNECTIONS_BY_USER.get(user_key)
    if existing is not None:
        return existing

    seeded = [
        {
            "id": "mock-taobao-shop-001",
            "company_id": "",
            "platform_code": "taobao",
            "platform_name": _platform_name("taobao"),
            "external_shop_id": "taobao_shop_001",
            "external_shop_name": "测试淘宝店铺A",
            "status": "authorized",
            "token_status": "active",
            "last_sync_at": None,
            "created_at": None,
            "updated_at": None,
        },
    ]
    _MOCK_CONNECTIONS_BY_USER[user_key] = seeded
    return seeded


def _mock_group_platforms(connections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {
        code: {
            "platform_code": code,
            "platform_name": _platform_name(code),
            "authorized_shop_count": 0,
            "error_shop_count": 0,
            "last_sync_at": None,
            "status": "connected" if code == "taobao" else "supported",
        }
        for code in _MOCK_PLATFORM_ORDER
    }
    for row in connections:
        code = _normalize_platform_code(str(row.get("platform_code") or ""))
        if not code:
            continue
        if code not in grouped:
            grouped[code] = {
                "platform_code": code,
                "platform_name": _platform_name(code),
                "authorized_shop_count": 0,
                "error_shop_count": 0,
                "last_sync_at": None,
                "status": "connected",
            }
        grouped[code]["authorized_shop_count"] += 1
        if str(row.get("token_status") or "").lower() in {"expired", "error"}:
            grouped[code]["error_shop_count"] += 1
    return [grouped[code] for code in grouped]


def _mock_list_connections(auth_token: str, platform_code: str = "") -> dict[str, Any]:
    user_key = _auth_user_key(auth_token)
    all_rows = _mock_seed_connections(user_key)
    normalized_platform = _normalize_platform_code(str(platform_code or ""))
    rows = [
        row for row in all_rows
        if not normalized_platform or _normalize_platform_code(str(row.get("platform_code") or "")) == normalized_platform
    ]
    platforms = _mock_group_platforms(rows if normalized_platform else all_rows)
    return {
        "success": True,
        "mode": "mock",
        "platforms": platforms,
        "connections": rows,
        "count": len(rows) if normalized_platform else len(platforms),
    }


def _mock_list_shops(auth_token: str, platform_code: str) -> dict[str, Any]:
    user_key = _auth_user_key(auth_token)
    normalized_platform = _normalize_platform_code(platform_code)
    rows = [
        row for row in _mock_seed_connections(user_key)
        if _normalize_platform_code(str(row.get("platform_code") or "")) == normalized_platform
    ]
    return {
        "success": True,
        "mode": "mock",
        "platform_code": normalized_platform,
        "platform_name": _platform_name(normalized_platform),
        "shops": rows,
        "count": len(rows),
    }


def _mock_create_auth_session(
    auth_token: str,
    platform_code: str,
    return_path: str,
) -> dict[str, Any]:
    normalized_platform = _normalize_platform_code(platform_code)
    user_key = _auth_user_key(auth_token)
    session_id = str(uuid.uuid4())
    state = session_id
    _MOCK_AUTH_SESSIONS[state] = {
        "session_id": session_id,
        "user_key": user_key,
        "platform_code": normalized_platform,
        "return_path": return_path or "/",
    }
    auth_url = (
        f"/api/platform-auth/callback/{normalized_platform}"
        f"?state={quote(state)}&code=mock_code_{session_id[:8]}&mode=mock"
    )
    return {
        "success": True,
        "mode": "mock",
        "platform_code": normalized_platform,
        "session_id": session_id,
        "state": state,
        "auth_url": auth_url,
        "expires_in": 600,
    }


def _mock_handle_auth_callback(
    platform_code: str,
    state: str,
    code: str,
    error: str = "",
    error_description: str = "",
) -> dict[str, Any]:
    normalized_platform = _normalize_platform_code(platform_code)
    if error:
        return {
            "success": False,
            "mode": "mock",
            "platform_code": normalized_platform,
            "error": error,
            "message": error_description or "授权失败，请重试",
            "return_path": "/",
        }

    session = _MOCK_AUTH_SESSIONS.get(state)
    if not session:
        return {
            "success": False,
            "mode": "mock",
            "platform_code": normalized_platform,
            "error": "invalid_state",
            "message": "授权会话已失效，请重新发起授权",
            "return_path": "/",
        }

    user_key = str(session.get("user_key") or "anonymous")
    connections = _mock_seed_connections(user_key)
    index = len([
        r for r in connections
        if _normalize_platform_code(str(r.get("platform_code") or "")) == normalized_platform
    ]) + 1
    connection_id = f"mock-{normalized_platform}-shop-{index:03d}"
    new_row = {
        "id": connection_id,
        "company_id": "",
        "platform_code": normalized_platform,
        "platform_name": _platform_name(normalized_platform),
        "external_shop_id": f"{normalized_platform}_shop_{index:03d}",
        "external_shop_name": f"测试{_platform_name(normalized_platform)}店铺{index}",
        "status": "authorized",
        "token_status": "active",
        "last_sync_at": None,
        "created_at": None,
        "updated_at": None,
    }
    connections.append(new_row)
    _MOCK_CONNECTIONS_BY_USER[user_key] = connections
    return {
        "success": True,
        "mode": "mock",
        "platform_code": normalized_platform,
        "message": f"{_platform_name(normalized_platform)}授权成功",
        "return_path": session.get("return_path") or "/",
        "connection": new_row,
        "code": code,
    }


def _mock_disable_shop(auth_token: str, connection_id: str) -> dict[str, Any]:
    user_key = _auth_user_key(auth_token)
    rows = _mock_seed_connections(user_key)
    for row in rows:
        if row.get("id") == connection_id:
            row["status"] = "disabled"
            row["token_status"] = "disabled"
            return {"success": True, "mode": "mock", "message": "店铺连接已停用", "connection": row}
    return {"success": False, "mode": "mock", "error": "not_found", "message": "店铺连接不存在"}


def _mock_get_shop_detail(auth_token: str, connection_id: str) -> dict[str, Any]:
    user_key = _auth_user_key(auth_token)
    rows = _mock_seed_connections(user_key)
    for row in rows:
        if row.get("id") == connection_id:
            return {
                "success": True,
                "mode": "mock",
                "connection": row,
                "sync_sources": [],
                "authorization": {
                    "auth_status": "authorized",
                    "token_expires_at": None,
                    "last_refresh_at": None,
                },
            }
    return {"success": False, "mode": "mock", "error": "not_found", "message": "店铺连接不存在"}


def _mock_get_app_config(platform_code: str) -> dict[str, Any]:
    normalized_platform = _normalize_platform_code(platform_code)
    redirect_uri = (
        f"https://tally.example.com/api/platform-auth/callback/{normalized_platform}"
        if normalized_platform == "taobao"
        else ""
    )
    return {
        "success": True,
        "mode": "mock",
        "platform_code": normalized_platform,
        "configured": False,
        "config": {
            "id": "",
            "platform_code": normalized_platform,
            "platform_name": _platform_name(normalized_platform),
            "app_name": "",
            "app_key": "",
            "app_secret": "",
            "has_app_secret": False,
            "has_app_public_cert": False,
            "has_alipay_public_cert": False,
            "has_alipay_root_cert": False,
            "redirect_uri": redirect_uri,
            "auth_base_url": "",
            "token_url": "",
            "refresh_url": "",
            "status": "",
        },
    }


def _mock_upsert_app_config(platform_code: str, app_key: str, redirect_uri: str) -> dict[str, Any]:
    normalized_platform = _normalize_platform_code(platform_code)
    return {
        "success": True,
        "mode": "mock",
        "platform_code": normalized_platform,
        "configured": True,
        "message": "平台应用配置已保存。",
        "config": {
            "id": f"mock-{normalized_platform}-app",
            "platform_code": normalized_platform,
            "platform_name": _platform_name(normalized_platform),
            "app_name": _platform_name(normalized_platform),
            "app_key": app_key,
            "app_secret": "",
            "has_app_secret": True,
            "has_app_public_cert": normalized_platform == "alipay",
            "has_alipay_public_cert": normalized_platform == "alipay",
            "has_alipay_root_cert": normalized_platform == "alipay",
            "redirect_uri": redirect_uri,
            "auth_base_url": "",
            "token_url": "",
            "refresh_url": "",
            "status": "active",
        },
    }


async def platform_list_connections(
    auth_token: str,
    *,
    mode: str = "",
    platform_code: str = "",
) -> dict[str, Any]:
    """获取当前用户的平台连接总览（按平台聚合，含连接明细）。"""
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}

    normalized_mode = _normalize_mode(mode)
    if normalized_mode == "mock":
        return _mock_list_connections(auth_token, platform_code=platform_code)

    args: dict[str, Any] = {"auth_token": auth_token}
    if platform_code:
        args["platform_code"] = platform_code
    args["mode"] = normalized_mode
    result = await call_mcp_tool("platform_list_connections", args)
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return _mock_list_connections(auth_token, platform_code=platform_code)
    return result


async def platform_list_shops(
    auth_token: str,
    platform_code: str,
    *,
    mode: str = "",
) -> dict[str, Any]:
    """获取指定平台下的店铺连接列表。"""
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not platform_code:
        return {"success": False, "error": "platform_code 不能为空"}

    normalized_mode = _normalize_mode(mode)
    if normalized_mode == "mock":
        return _mock_list_shops(auth_token, platform_code=platform_code)

    result = await call_mcp_tool(
        "platform_list_connections",
        {"auth_token": auth_token, "platform_code": platform_code, "mode": normalized_mode},
    )
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return _mock_list_shops(auth_token, platform_code=platform_code)

    connections = result.get("connections") if isinstance(result.get("connections"), list) else []
    return {
        "success": bool(result.get("success")),
        "mode": result.get("mode", normalized_mode),
        "platform_code": platform_code,
        "platform_name": _platform_name(platform_code),
        "shops": connections,
        "count": len(connections),
        "message": result.get("message", ""),
        "error": result.get("error", ""),
    }


async def platform_get_app_config(
    auth_token: str,
    platform_code: str,
    *,
    mode: str = "",
) -> dict[str, Any]:
    """获取平台应用配置状态，不返回 AppSecret 明文。"""
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not platform_code:
        return {"success": False, "error": "platform_code 不能为空"}

    normalized_platform = _normalize_platform_code(platform_code)
    normalized_mode = _normalize_mode(mode)
    if normalized_mode == "mock":
        return _mock_get_app_config(normalized_platform)

    result = await call_mcp_tool(
        "platform_get_app_config",
        {"auth_token": auth_token, "platform_code": normalized_platform, "mode": normalized_mode},
    )
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return {"success": False, "mode": normalized_mode, "error": "平台应用配置接口暂未接入"}
    return result


async def platform_upsert_app_config(
    auth_token: str,
    platform_code: str,
    *,
    app_key: str = "",
    app_secret: str = "",
    redirect_uri: str = "",
    merchant_auth_mode: str = "",
    merchant_auth_pc_url: str = "",
    merchant_auth_qr_url: str = "",
    app_public_cert: str = "",
    alipay_public_cert: str = "",
    alipay_root_cert: str = "",
    mode: str = "",
) -> dict[str, Any]:
    """保存平台应用配置，用于后续真实 OAuth 授权。"""
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not platform_code:
        return {"success": False, "error": "platform_code 不能为空"}

    normalized_platform = _normalize_platform_code(platform_code)
    normalized_mode = _normalize_mode(mode)
    if normalized_mode == "mock":
        return _mock_upsert_app_config(normalized_platform, app_key=app_key, redirect_uri=redirect_uri)

    result = await call_mcp_tool(
        "platform_upsert_app_config",
        {
            "auth_token": auth_token,
            "platform_code": normalized_platform,
            "mode": normalized_mode,
            "app_key": app_key,
            "app_secret": app_secret,
            "redirect_uri": redirect_uri,
            "merchant_auth_mode": merchant_auth_mode,
            "merchant_auth_pc_url": merchant_auth_pc_url,
            "merchant_auth_qr_url": merchant_auth_qr_url,
            "app_public_cert": app_public_cert,
            "alipay_public_cert": alipay_public_cert,
            "alipay_root_cert": alipay_root_cert,
        },
    )
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return {"success": False, "mode": normalized_mode, "error": "平台应用配置接口暂未接入"}
    return result


async def platform_create_auth_session(
    auth_token: str,
    platform_code: str,
    *,
    return_path: str = "/",
    mode: str = "",
    merchant_display_name: str = "",
) -> dict[str, Any]:
    """创建平台授权会话，返回授权 URL。"""
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not platform_code:
        return {"success": False, "error": "platform_code 不能为空"}

    normalized_mode = _normalize_mode(mode)
    if normalized_mode == "mock":
        return _mock_create_auth_session(auth_token, platform_code, return_path)

    payload = {
        "auth_token": auth_token,
        "platform_code": platform_code,
        "return_path": return_path,
        "mode": normalized_mode,
    }
    if str(merchant_display_name or "").strip():
        payload["merchant_display_name"] = str(merchant_display_name or "").strip()

    result = await call_mcp_tool("platform_create_auth_session", payload)
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return _mock_create_auth_session(auth_token, platform_code, return_path)
    return result


async def platform_handle_auth_callback(
    platform_code: str,
    *,
    code: str = "",
    state: str = "",
    error: str = "",
    error_description: str = "",
    mode: str = "",
    callback_payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """处理平台授权回调。"""
    if not platform_code:
        return {"success": False, "error": "platform_code 不能为空"}

    normalized_mode = _normalize_mode(mode)
    if normalized_mode == "mock":
        return _mock_handle_auth_callback(
            platform_code=platform_code,
            state=state,
            code=code,
            error=error,
            error_description=error_description,
        )

    payload = {
        "platform_code": platform_code,
        "code": code,
        "state": state,
        "error": error,
        "error_description": error_description,
        "mode": normalized_mode,
    }
    if callback_payload is not None:
        payload["callback_payload"] = dict(callback_payload)

    result = await call_mcp_tool("platform_handle_auth_callback", payload)
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return _mock_handle_auth_callback(
            platform_code=platform_code,
            state=state,
            code=code,
            error=error,
            error_description=error_description,
        )
    return result


async def platform_list_pending_authorizations(
    auth_token: str,
    platform_code: str,
    *,
    status: str = "pending_claim",
    mode: str = "",
) -> dict[str, Any]:
    """获取平台待绑定授权列表。"""
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not platform_code:
        return {"success": False, "error": "platform_code 不能为空"}

    normalized_platform = _normalize_platform_code(platform_code)
    normalized_mode = _normalize_mode(mode)
    if normalized_mode == "mock":
        return {
            "success": True,
            "platform_code": normalized_platform,
            "pending_authorizations": [],
            "count": 0,
            "mode": normalized_mode,
        }

    result = await call_mcp_tool(
        "platform_list_pending_authorizations",
        {
            "auth_token": auth_token,
            "platform_code": normalized_platform,
            "status": status,
            "mode": normalized_mode,
        },
    )
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return {"success": False, "mode": normalized_mode, "error": "平台待绑定授权接口暂未接入"}
    return result


async def platform_claim_pending_authorization(
    auth_token: str,
    platform_code: str,
    pending_authorization_id: str,
    *,
    claim_code: str,
    merchant_display_name: str,
    mode: str = "",
) -> dict[str, Any]:
    """绑定平台待绑定授权。"""
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not platform_code:
        return {"success": False, "error": "platform_code 不能为空"}
    if not claim_code:
        return {"success": False, "error": "授权校验信息不能为空，请重新发起授权"}

    normalized_platform = _normalize_platform_code(platform_code)
    normalized_mode = _normalize_mode(mode)
    if normalized_mode == "mock":
        return {"success": False, "mode": normalized_mode, "error": "mock 模式不支持待绑定授权"}

    result = await call_mcp_tool(
        "platform_claim_pending_authorization",
        {
            "auth_token": auth_token,
            "platform_code": normalized_platform,
            "pending_authorization_id": pending_authorization_id,
            "claim_code": claim_code,
            "merchant_display_name": merchant_display_name,
            "mode": normalized_mode,
        },
    )
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return {"success": False, "mode": normalized_mode, "error": "平台待绑定授权接口暂未接入"}
    return result


async def platform_reauthorize_shop(
    auth_token: str,
    connection_id: str,
    *,
    return_path: str = "/",
    mode: str = "",
) -> dict[str, Any]:
    """重新发起店铺授权。"""
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not connection_id:
        return {"success": False, "error": "connection_id 不能为空"}

    normalized_mode = _normalize_mode(mode)
    if normalized_mode == "mock":
        # mock 模式下复用授权会话创建逻辑，平台编码由连接 ID 推断
        platform_code = "taobao" if "taobao" in connection_id else "douyin_shop" if "douyin" in connection_id else "taobao"
        return _mock_create_auth_session(auth_token, platform_code, return_path)

    result = await call_mcp_tool(
        "platform_reauthorize_shop",
        {
            "auth_token": auth_token,
            "shop_connection_id": connection_id,
            "return_path": return_path,
            "mode": normalized_mode,
        },
    )
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        platform_code = "taobao" if "taobao" in connection_id else "douyin_shop" if "douyin" in connection_id else "taobao"
        return _mock_create_auth_session(auth_token, platform_code, return_path)
    return result


async def platform_disable_shop(
    auth_token: str,
    connection_id: str,
    *,
    reason: str = "",
    mode: str = "",
) -> dict[str, Any]:
    """停用店铺连接。"""
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not connection_id:
        return {"success": False, "error": "connection_id 不能为空"}

    normalized_mode = _normalize_mode(mode)
    if normalized_mode == "mock":
        return _mock_disable_shop(auth_token, connection_id)

    args = {
        "auth_token": auth_token,
        "shop_connection_id": connection_id,
        "mode": normalized_mode,
    }
    if reason:
        args["reason"] = reason
    result = await call_mcp_tool("platform_disable_shop", args)
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return _mock_disable_shop(auth_token, connection_id)
    return result


async def platform_get_shop_detail(
    auth_token: str,
    connection_id: str,
    *,
    mode: str = "",
) -> dict[str, Any]:
    """获取店铺连接详情。"""
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not connection_id:
        return {"success": False, "error": "connection_id 不能为空"}

    normalized_mode = _normalize_mode(mode)
    if normalized_mode == "mock":
        return _mock_get_shop_detail(auth_token, connection_id)

    result = await call_mcp_tool(
        "platform_get_shop_detail",
        {
            "auth_token": auth_token,
            "shop_connection_id": connection_id,
            "mode": normalized_mode,
        },
    )
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return _mock_get_shop_detail(auth_token, connection_id)
    return result


# ===========================================================================
# 高级辅助函数 - Unified Data Sources（统一数据连接）
# ===========================================================================

_SUPPORTED_SOURCE_KINDS: tuple[str, ...] = (
    "platform_oauth",
    "database",
    "api",
    "file",
    "browser",
    "desktop_cli",
)
_SUPPORTED_DOMAIN_TYPES: tuple[str, ...] = (
    "ecommerce",
    "bank",
    "finance_mid",
    "erp",
    "supplier",
    "internal_business",
)
_AGENT_ASSISTED_SOURCE_KINDS: set[str] = {"browser", "desktop_cli"}
_DETERMINISTIC_SOURCE_KINDS: set[str] = {"platform_oauth", "database", "api", "file"}
_MOCK_DATA_SOURCES_BY_USER: dict[str, dict[str, dict[str, Any]]] = {}
_MOCK_DATA_SOURCE_AUTH_SESSIONS: dict[str, dict[str, Any]] = {}
_MOCK_SYNC_JOBS_BY_USER: dict[str, dict[str, dict[str, Any]]] = {}
_MOCK_COLLECTION_RECORDS_BY_USER: dict[str, dict[str, list[dict[str, Any]]]] = {}
_MOCK_DATA_SOURCE_DATASETS_BY_USER: dict[str, dict[str, dict[str, dict[str, Any]]]] = {}
_MOCK_DATA_SOURCE_EVENTS_BY_USER: dict[str, list[dict[str, Any]]] = {}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_source_kind(source_kind: str = "") -> str:
    normalized = str(source_kind or "").strip().lower()
    if normalized in _SUPPORTED_SOURCE_KINDS:
        return normalized
    return "platform_oauth"


def _normalize_domain_type(domain_type: str = "") -> str:
    normalized = str(domain_type or "").strip().lower()
    if normalized in _SUPPORTED_DOMAIN_TYPES:
        return normalized
    return "ecommerce"


def _normalize_execution_mode(execution_mode: str = "", source_kind: str = "") -> str:
    normalized = str(execution_mode or "").strip().lower()
    if normalized in {"deterministic", "agent_assisted"}:
        return normalized
    return "agent_assisted" if source_kind in _AGENT_ASSISTED_SOURCE_KINDS else "deterministic"


def _compute_source_capabilities(source_kind: str) -> list[str]:
    if source_kind == "platform_oauth":
        return [
            "authorize",
            "test",
            "sync",
            "preview",
            "collection_records",
            "discover_datasets",
            "list_datasets",
            "list_events",
        ]
    if source_kind in {"database", "api"}:
        return [
            "test",
            "discover_datasets",
            "list_datasets",
            "list_events",
        ]
    if source_kind == "file":
        return [
            "test",
            "list_datasets",
            "list_events",
        ]
    if source_kind in _AGENT_ASSISTED_SOURCE_KINDS:
        return ["test", "preview", "list_events"]
    return ["test"]


def _mock_seed_data_sources(user_key: str) -> dict[str, dict[str, Any]]:
    existing = _MOCK_DATA_SOURCES_BY_USER.get(user_key)
    if existing is not None:
        return existing

    created_at = _now_iso()
    seeded: list[dict[str, Any]] = [
        {
            "id": "mock-source-platform-taobao",
            "name": "淘宝店铺授权连接",
            "source_kind": "platform_oauth",
            "domain_type": "ecommerce",
            "provider_code": "taobao",
            "execution_mode": "deterministic",
            "status": "active",
            "enabled": True,
            "capabilities": _compute_source_capabilities("platform_oauth"),
            "auth_status": "authorized",
            "description": "平台 OAuth 连接（mock）",
            "created_at": created_at,
            "updated_at": created_at,
        },
        {
            "id": "mock-source-db-hologres",
            "name": "财务中台 Hologres 只读连接",
            "source_kind": "database",
            "domain_type": "finance_mid",
            "provider_code": "hologres",
            "execution_mode": "deterministic",
            "status": "active",
            "enabled": True,
            "capabilities": _compute_source_capabilities("database"),
            "description": "数据库连接（mock）",
            "created_at": created_at,
            "updated_at": created_at,
        },
        {
            "id": "mock-source-api-bank",
            "name": "银行流水 API 连接",
            "source_kind": "api",
            "domain_type": "bank",
            "provider_code": "bank_openapi",
            "execution_mode": "deterministic",
            "status": "active",
            "enabled": True,
            "capabilities": _compute_source_capabilities("api"),
            "description": "银行 API 连接（mock）",
            "created_at": created_at,
            "updated_at": created_at,
        },
        {
            "id": "mock-source-file-upload",
            "name": "文件上传连接",
            "source_kind": "file",
            "domain_type": "internal_business",
            "provider_code": "local_upload",
            "execution_mode": "deterministic",
            "status": "active",
            "enabled": True,
            "capabilities": _compute_source_capabilities("file"),
            "description": "文件型连接（mock）",
            "created_at": created_at,
            "updated_at": created_at,
        },
        {
            "id": "mock-source-browser-reserved",
            "name": "浏览器抓取（预留）",
            "source_kind": "browser",
            "domain_type": "ecommerce",
            "provider_code": "playwright",
            "execution_mode": "agent_assisted",
            "status": "reserved",
            "enabled": False,
            "capabilities": _compute_source_capabilities("browser"),
            "description": "预留：由 agent loop 决策并调用执行器",
            "created_at": created_at,
            "updated_at": created_at,
        },
        {
            "id": "mock-source-cli-reserved",
            "name": "客户端/CLI 抓取（预留）",
            "source_kind": "desktop_cli",
            "domain_type": "internal_business",
            "provider_code": "desktop_cli",
            "execution_mode": "agent_assisted",
            "status": "reserved",
            "enabled": False,
            "capabilities": _compute_source_capabilities("desktop_cli"),
            "description": "预留：由 agent loop 决策并调用执行器",
            "created_at": created_at,
            "updated_at": created_at,
        },
    ]
    source_map = {item["id"]: item for item in seeded}
    _MOCK_DATA_SOURCES_BY_USER[user_key] = source_map
    _MOCK_SYNC_JOBS_BY_USER[user_key] = {}
    _MOCK_COLLECTION_RECORDS_BY_USER[user_key] = {}
    return source_map


def _mock_dataset_id(source_id: str, dataset_code: str) -> str:
    raw = f"{source_id}:{dataset_code}".encode("utf-8")
    return f"mock-dataset-{hashlib.sha1(raw).hexdigest()[:12]}"


def _mock_build_dataset(
    *,
    source_id: str,
    dataset_code: str,
    dataset_name: str,
    resource_key: str,
    dataset_kind: str = "table",
    origin_type: str = "fixed",
    extract_config: dict[str, Any] | None = None,
    schema_summary: dict[str, Any] | None = None,
    sync_strategy: dict[str, Any] | None = None,
    status: str = "active",
    enabled: bool = True,
    health_status: str = "healthy",
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    now = _now_iso()
    extract_payload = dict(extract_config or {})
    schema_name = str(extract_payload.get("schema") or "").strip()
    object_name = (
        str(extract_payload.get("table") or "").strip()
        or str(extract_payload.get("endpoint") or "").strip().strip("/")
    )
    object_type = "table" if dataset_kind == "table" else ("api_endpoint" if dataset_kind == "api_endpoint" else dataset_kind)
    search_text = " ".join(
        item
        for item in [
            dataset_code,
            dataset_name,
            resource_key,
            schema_name,
            object_name,
        ]
        if str(item or "").strip()
    )
    return {
        "id": _mock_dataset_id(source_id, dataset_code),
        "data_source_id": source_id,
        "dataset_code": dataset_code,
        "dataset_name": dataset_name,
        "resource_key": resource_key,
        "dataset_kind": dataset_kind,
        "origin_type": origin_type,
        "extract_config": extract_payload,
        "schema_summary": dict(schema_summary or {}),
        "sync_strategy": dict(sync_strategy or {"mode": "manual"}),
        "status": status,
        "enabled": enabled,
        "publish_status": "published" if status == "active" else "unpublished",
        "business_domain": "finance",
        "business_object_type": "",
        "grain": "",
        "schema_name": schema_name,
        "object_name": object_name,
        "object_type": object_type,
        "usage_count": 0,
        "last_used_at": "",
        "search_text": search_text,
        "health_status": health_status,
        "last_checked_at": now,
        "last_sync_at": None,
        "last_error_message": "",
        "meta": dict(meta or {}),
        "created_at": now,
        "updated_at": now,
    }


def _mock_seed_source_dataset_rows(source: dict[str, Any]) -> list[dict[str, Any]]:
    source_id = str(source.get("id") or "")
    source_kind = str(source.get("source_kind") or "")
    provider_code = str(source.get("provider_code") or "")
    if source_kind == "platform_oauth":
        return [
            _mock_build_dataset(
                source_id=source_id,
                dataset_code="orders",
                dataset_name="订单数据集",
                resource_key="orders",
                dataset_kind="api_endpoint",
                origin_type="fixed",
                extract_config={"endpoint": "/orders/list", "method": "GET"},
                schema_summary={"fields": ["order_id", "shop_id", "amount", "pay_time"]},
                sync_strategy={"mode": "window", "window_unit": "day"},
                meta={"provider_code": provider_code},
            ),
            _mock_build_dataset(
                source_id=source_id,
                dataset_code="refunds",
                dataset_name="退款数据集",
                resource_key="refunds",
                dataset_kind="api_endpoint",
                origin_type="fixed",
                extract_config={"endpoint": "/refund/list", "method": "GET"},
                schema_summary={"fields": ["refund_id", "order_id", "refund_amount", "refund_time"]},
                sync_strategy={"mode": "window", "window_unit": "day"},
                meta={"provider_code": provider_code},
            ),
        ]
    if source_kind == "database":
        return [
            _mock_build_dataset(
                source_id=source_id,
                dataset_code="public_orders",
                dataset_name="订单表",
                resource_key="public.orders",
                dataset_kind="table",
                origin_type="discovered",
                extract_config={"schema": "public", "table": "orders"},
                schema_summary={"fields": ["order_id", "biz_date", "amount"]},
                sync_strategy={"mode": "full"},
            ),
            _mock_build_dataset(
                source_id=source_id,
                dataset_code="public_payment_flow",
                dataset_name="流水表",
                resource_key="public.payment_flow",
                dataset_kind="table",
                origin_type="discovered",
                extract_config={"schema": "public", "table": "payment_flow"},
                schema_summary={"fields": ["trade_no", "channel", "amount", "trade_time"]},
                sync_strategy={"mode": "incremental", "cursor_field": "trade_time"},
            ),
        ]
    if source_kind == "api":
        return [
            _mock_build_dataset(
                source_id=source_id,
                dataset_code="transactions",
                dataset_name="交易流水接口",
                resource_key="/v1/transactions",
                dataset_kind="api_endpoint",
                origin_type="imported_openapi",
                extract_config={"endpoint": "/v1/transactions", "method": "GET"},
                schema_summary={"fields": ["txn_id", "biz_date", "amount", "status"]},
                sync_strategy={"mode": "incremental", "cursor_field": "updated_at"},
            )
        ]
    if source_kind == "file":
        return [
            _mock_build_dataset(
                source_id=source_id,
                dataset_code="uploaded_sheet",
                dataset_name="上传文件数据集",
                resource_key="uploaded_sheet",
                dataset_kind="file",
                origin_type="manual",
                extract_config={"file_type": "xlsx"},
                schema_summary={"fields": ["col_a", "col_b"]},
                sync_strategy={"mode": "manual"},
            )
        ]
    return [
        _mock_build_dataset(
            source_id=source_id,
            dataset_code="default_dataset",
            dataset_name="默认数据集",
            resource_key="default",
            origin_type="manual",
            sync_strategy={"mode": "manual"},
        )
    ]


def _mock_emit_data_source_event(
    user_key: str,
    *,
    source_id: str,
    event_type: str,
    event_level: str,
    event_message: str,
    event_payload: dict[str, Any] | None = None,
    sync_job_id: str = "",
) -> None:
    events = _MOCK_DATA_SOURCE_EVENTS_BY_USER.setdefault(user_key, [])
    events.append(
        {
            "id": f"mock-event-{uuid.uuid4()}",
            "data_source_id": source_id,
            "sync_job_id": sync_job_id,
            "event_type": event_type,
            "event_level": event_level,
            "event_message": event_message,
            "event_payload": dict(event_payload or {}),
            "created_at": _now_iso(),
        }
    )
    if len(events) > 500:
        del events[:-500]


def _mock_ensure_data_source_context(user_key: str) -> tuple[dict[str, dict[str, dict[str, Any]]], list[dict[str, Any]]]:
    source_map = _mock_seed_data_sources(user_key)
    dataset_map = _MOCK_DATA_SOURCE_DATASETS_BY_USER.setdefault(user_key, {})
    events = _MOCK_DATA_SOURCE_EVENTS_BY_USER.setdefault(user_key, [])

    if not dataset_map:
        for source in source_map.values():
            source_id = str(source.get("id") or "")
            rows = _mock_seed_source_dataset_rows(source)
            dataset_map[source_id] = {str(item["id"]): item for item in rows}

    if not events:
        for source in source_map.values():
            source_id = str(source.get("id") or "")
            _mock_emit_data_source_event(
                user_key,
                source_id=source_id,
                event_type="data_source_seeded",
                event_level="info",
                event_message="数据源已初始化（mock）",
            )

    return dataset_map, events


def _mock_collect_source_datasets(user_key: str, source_id: str) -> list[dict[str, Any]]:
    dataset_map, _ = _mock_ensure_data_source_context(user_key)
    return list(dataset_map.setdefault(source_id, {}).values())


def _mock_list_data_sources(
    auth_token: str,
    *,
    source_kind: str = "",
    domain_type: str = "",
) -> dict[str, Any]:
    user_key = _auth_user_key(auth_token)
    source_map = _mock_seed_data_sources(user_key)
    values = list(source_map.values())
    normalized_kind = str(source_kind or "").strip().lower()
    normalized_domain = str(domain_type or "").strip().lower()
    if normalized_kind:
        values = [item for item in values if str(item.get("source_kind")) == normalized_kind]
    if normalized_domain:
        values = [item for item in values if str(item.get("domain_type")) == normalized_domain]
    return {
        "success": True,
        "mode": "mock",
        "count": len(values),
        "sources": values,
    }


def _mock_get_data_source(auth_token: str, source_id: str) -> dict[str, Any]:
    user_key = _auth_user_key(auth_token)
    source_map = _mock_seed_data_sources(user_key)
    source = source_map.get(source_id)
    if not source:
        return {"success": False, "mode": "mock", "error": "not_found", "message": "数据源不存在"}
    return {
        "success": True,
        "mode": "mock",
        "source": source,
    }


def _mock_resolve_provider_code(source_kind: str, payload: dict[str, Any]) -> str:
    explicit = str(payload.get("provider_code") or "").strip().lower()
    if explicit:
        return explicit

    connection_config = dict(payload.get("connection_config") or {})
    if source_kind == "database":
        return str(connection_config.get("db_type") or "database").strip().lower() or "database"
    if source_kind == "api":
        return "custom_api"
    if source_kind == "file":
        return "manual_file"
    return source_kind


def _mock_create_data_source(auth_token: str, payload: dict[str, Any]) -> dict[str, Any]:
    user_key = _auth_user_key(auth_token)
    source_map = _mock_seed_data_sources(user_key)
    source_kind = _normalize_source_kind(str(payload.get("source_kind") or ""))
    domain_type = _normalize_domain_type(str(payload.get("domain_type") or ""))
    execution_mode = _normalize_execution_mode(str(payload.get("execution_mode") or ""), source_kind)
    now = _now_iso()
    source_id = f"mock-source-{uuid.uuid4()}"
    provider_code = _mock_resolve_provider_code(source_kind, payload)
    source = {
        "id": source_id,
        "name": str(payload.get("name") or f"{source_kind}-source"),
        "source_kind": source_kind,
        "domain_type": domain_type,
        "provider_code": provider_code,
        "execution_mode": execution_mode,
        "status": "reserved" if source_kind in _AGENT_ASSISTED_SOURCE_KINDS else "active",
        "enabled": False if source_kind in _AGENT_ASSISTED_SOURCE_KINDS else True,
        "capabilities": _compute_source_capabilities(source_kind),
        "auth_status": "unauthorized" if source_kind == "platform_oauth" else "",
        "description": str(payload.get("description") or ""),
        "connection_config": dict(payload.get("connection_config") or {}),
        "extract_config": dict(payload.get("extract_config") or {}),
        "mapping_config": dict(payload.get("mapping_config") or {}),
        "runtime_config": dict(payload.get("runtime_config") or {}),
        "created_at": now,
        "updated_at": now,
    }
    source_map[source_id] = source
    dataset_map, _ = _mock_ensure_data_source_context(user_key)
    dataset_map[source_id] = {}
    _mock_emit_data_source_event(
        user_key,
        source_id=source_id,
        event_type="data_source_created",
        event_level="info",
        event_message="数据源已创建（mock）",
    )
    return {"success": True, "mode": "mock", "source": source}


def _mock_update_data_source(auth_token: str, source_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    user_key = _auth_user_key(auth_token)
    source_map = _mock_seed_data_sources(user_key)
    source = source_map.get(source_id)
    if not source:
        return {"success": False, "mode": "mock", "error": "not_found", "message": "数据源不存在"}

    mutable_fields = {
        "name",
        "description",
        "provider_code",
        "domain_type",
        "connection_config",
        "extract_config",
        "mapping_config",
        "runtime_config",
        "enabled",
    }
    for field in mutable_fields:
        if field in payload:
            source[field] = payload[field]

    if "provider_code" not in payload:
        source["provider_code"] = _mock_resolve_provider_code(str(source.get("source_kind") or ""), source)

    source["updated_at"] = _now_iso()
    return {"success": True, "mode": "mock", "source": source}


def _mock_disable_data_source(auth_token: str, source_id: str, reason: str = "") -> dict[str, Any]:
    user_key = _auth_user_key(auth_token)
    source_map = _mock_seed_data_sources(user_key)
    dataset_map, _ = _mock_ensure_data_source_context(user_key)
    source = source_map.get(source_id)
    if not source:
        return {"success": False, "mode": "mock", "error": "not_found", "message": "数据源不存在"}
    source["status"] = "disabled"
    source["enabled"] = False
    source["updated_at"] = _now_iso()
    if reason:
        source["last_disable_reason"] = reason
    for dataset in dataset_map.setdefault(source_id, {}).values():
        dataset["status"] = "disabled"
        dataset["enabled"] = False
        dataset["health_status"] = "disabled"
        dataset["updated_at"] = _now_iso()
        dataset["last_error_message"] = reason or "所属数据源已停用"
    _mock_emit_data_source_event(
        user_key,
        source_id=source_id,
        event_type="data_source_disabled",
        event_level="warn",
        event_message=reason or "数据源已停用",
    )
    return {"success": True, "mode": "mock", "source": source, "message": "数据源已停用"}


def _mock_delete_data_source(auth_token: str, source_id: str) -> dict[str, Any]:
    user_key = _auth_user_key(auth_token)
    source_map = _mock_seed_data_sources(user_key)
    dataset_map, _ = _mock_ensure_data_source_context(user_key)
    source = source_map.pop(source_id, None)
    dataset_map.pop(source_id, None)
    if not source:
        return {"success": False, "mode": "mock", "error": "not_found", "message": "数据源不存在"}
    source["status"] = "deleted"
    source["enabled"] = False
    source["updated_at"] = _now_iso()
    return {"success": True, "mode": "mock", "source": source, "message": "数据源已删除"}


def _mock_test_data_source(auth_token: str, source_id: str) -> dict[str, Any]:
    user_key = _auth_user_key(auth_token)
    source = _mock_seed_data_sources(user_key).get(source_id)
    if not source:
        return {"success": False, "mode": "mock", "error": "not_found", "message": "数据源不存在"}

    source_kind = str(source.get("source_kind") or "")
    if source_kind in _AGENT_ASSISTED_SOURCE_KINDS:
        return {
            "success": True,
            "mode": "mock",
            "source_id": source_id,
            "result": {
                "status": "reserved",
                "execution_mode": "agent_assisted",
                "message": "该类型为预留能力，需由 agent loop 决策执行。",
            },
        }
    return {
        "success": True,
        "mode": "mock",
        "source_id": source_id,
        "result": {"status": "ok", "message": "连接测试通过（mock）"},
    }


def _mock_authorize_data_source(auth_token: str, source_id: str, return_path: str = "/") -> dict[str, Any]:
    user_key = _auth_user_key(auth_token)
    source = _mock_seed_data_sources(user_key).get(source_id)
    if not source:
        return {"success": False, "mode": "mock", "error": "not_found", "message": "数据源不存在"}
    if source.get("source_kind") != "platform_oauth":
        return {"success": False, "mode": "mock", "error": "not_supported", "message": "当前数据源无需授权"}

    session_id = str(uuid.uuid4())
    state = session_id
    _MOCK_DATA_SOURCE_AUTH_SESSIONS[state] = {
        "session_id": session_id,
        "user_key": user_key,
        "source_id": source_id,
        "return_path": return_path or "/",
    }
    auth_url = (
        f"/api/data-sources/auth/callback/{quote(source_id)}"
        f"?state={quote(state)}&code=mock_code_{session_id[:8]}"
    )
    return {
        "success": True,
        "mode": "mock",
        "source_id": source_id,
        "session_id": session_id,
        "state": state,
        "auth_url": auth_url,
        "expires_in": 600,
        "message": "已生成授权链接",
    }


def _mock_handle_data_source_callback(
    source_id: str,
    *,
    state: str,
    code: str = "",
    error: str = "",
    error_description: str = "",
) -> dict[str, Any]:
    if error:
        return {
            "success": False,
            "mode": "mock",
            "source_id": source_id,
            "error": error,
            "message": error_description or "授权失败，请重试",
            "return_path": "/",
        }

    session = _MOCK_DATA_SOURCE_AUTH_SESSIONS.get(state)
    if not session or str(session.get("source_id") or "") != source_id:
        return {
            "success": False,
            "mode": "mock",
            "source_id": source_id,
            "error": "invalid_state",
            "message": "授权会话已失效，请重新发起授权",
            "return_path": "/",
        }

    user_key = str(session.get("user_key") or "anonymous")
    source = _mock_seed_data_sources(user_key).get(source_id)
    if not source:
        return {
            "success": False,
            "mode": "mock",
            "source_id": source_id,
            "error": "not_found",
            "message": "数据源不存在",
            "return_path": str(session.get("return_path") or "/"),
        }

    source["auth_status"] = "authorized"
    source["enabled"] = True
    source["status"] = "active"
    source["updated_at"] = _now_iso()
    source["last_authorized_at"] = _now_iso()
    source["last_auth_code"] = code
    return {
        "success": True,
        "mode": "mock",
        "source_id": source_id,
        "message": "数据源授权成功",
        "return_path": str(session.get("return_path") or "/"),
        "source": source,
    }


def _mock_collection_record_key(source_id: str, dataset_id: str, resource_key: str) -> str:
    return f"{source_id}|{dataset_id}|{resource_key or 'default'}"


def _mock_rows_to_collection_records(
    *,
    source_id: str,
    dataset_id: str,
    dataset_code: str,
    resource_key: str,
    biz_date: str,
    rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    now = _now_iso()
    records: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        payload = dict(row)
        item_key = str(payload.get("biz_key") or payload.get("id") or payload.get("record_id") or index + 1)
        records.append(
            {
                "id": f"mock-record-{hashlib.sha1(f'{source_id}:{dataset_id}:{item_key}'.encode('utf-8')).hexdigest()[:16]}",
                "source_id": source_id,
                "data_source_id": source_id,
                "dataset_id": dataset_id,
                "dataset_code": dataset_code,
                "resource_key": resource_key or "default",
                "biz_date": biz_date,
                "item_key": item_key,
                "item_key_values": {"mock_key": item_key},
                "item_hash": hashlib.sha1(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest(),
                "payload": payload,
                "created_at": now,
                "updated_at": now,
            }
        )
    return records


def _mock_list_collection_records(
    auth_token: str,
    source_id: str,
    *,
    dataset_id: str = "",
    resource_key: str = "",
    biz_date: str = "",
    limit: int = 20,
) -> dict[str, Any]:
    user_key = _auth_user_key(auth_token)
    records_by_key = _MOCK_COLLECTION_RECORDS_BY_USER.setdefault(user_key, {})
    if not dataset_id:
        dataset_map, _ = _mock_ensure_data_source_context(user_key)
        first_dataset = next(iter(dataset_map.setdefault(source_id, {}).values()), {})
        dataset_id = str(first_dataset.get("id") or "")
        resource_key = resource_key or str(first_dataset.get("resource_key") or "default")
    key = _mock_collection_record_key(source_id, dataset_id, resource_key or "default")
    records = list(records_by_key.get(key) or [])
    if biz_date:
        records = [item for item in records if str(item.get("biz_date") or "") == biz_date]
    sliced = records[: max(1, min(limit, 1000))]
    return {
        "success": True,
        "mode": "mock",
        "source_id": source_id,
        "dataset_id": dataset_id,
        "resource_key": resource_key or "default",
        "records": sliced,
        "rows": [dict(item.get("payload") or {}) for item in sliced],
        "count": len(sliced),
        "record_count": len(records),
        "stats": {"record_count": len(records)},
    }


def _mock_trigger_sync(
    auth_token: str,
    source_id: str,
    *,
    idempotency_key: str = "",
    window_start: str = "",
    window_end: str = "",
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    user_key = _auth_user_key(auth_token)
    source_map = _mock_seed_data_sources(user_key)
    dataset_map, _ = _mock_ensure_data_source_context(user_key)
    source = source_map.get(source_id)
    if not source:
        return {"success": False, "mode": "mock", "error": "not_found", "message": "数据源不存在"}

    source_kind = str(source.get("source_kind") or "")
    if source_kind in _AGENT_ASSISTED_SOURCE_KINDS:
        return {
            "success": False,
            "mode": "mock",
            "error": "agent_assisted_only",
            "message": "该数据源为预留能力，需由 agent loop 决策执行。",
            "source_id": source_id,
        }

    jobs = _MOCK_SYNC_JOBS_BY_USER.setdefault(user_key, {})
    collection_records = _MOCK_COLLECTION_RECORDS_BY_USER.setdefault(user_key, {})
    payload_params = dict(params or {})

    sync_job_id = f"sync_{uuid.uuid4()}"
    now = _now_iso()
    source_datasets = list(dataset_map.setdefault(source_id, {}).values())
    first_dataset = source_datasets[0] if source_datasets else None
    dataset_id = str(payload_params.get("dataset_id") or (first_dataset or {}).get("id") or "")
    dataset_code = str((first_dataset or {}).get("dataset_code") or f"{source_kind}_dataset")
    resource_key = str(payload_params.get("resource_key") or (first_dataset or {}).get("resource_key") or "default")
    biz_date = str(payload_params.get("biz_date") or window_start or now[:10])[:10]
    preview_rows = [row for row in _mock_preview_data_source(auth_token, source_id, limit=10).get("rows") or [] if isinstance(row, dict)]
    records = _mock_rows_to_collection_records(
        source_id=source_id,
        dataset_id=dataset_id,
        dataset_code=dataset_code,
        resource_key=resource_key,
        biz_date=biz_date,
        rows=preview_rows,
    )
    collection_records[_mock_collection_record_key(source_id, dataset_id, resource_key)] = records

    job = {
        "sync_job_id": sync_job_id,
        "source_id": source_id,
        "status": "success",
        "idempotency_key": str(idempotency_key or ""),
        "window_start": window_start or "",
        "window_end": window_end or "",
        "params": payload_params,
        "inserted_count": len(records),
        "updated_count": 0,
        "record_count": len(records),
        "started_at": now,
        "finished_at": now,
    }
    jobs[sync_job_id] = job

    source["last_sync_at"] = now
    source["last_sync_job_id"] = sync_job_id
    source["updated_at"] = now
    source["health_status"] = "healthy"
    if first_dataset:
        first_dataset["last_sync_at"] = now
        first_dataset["last_checked_at"] = now
        first_dataset["health_status"] = "healthy"
        first_dataset["last_error_message"] = ""
        first_dataset["updated_at"] = now
    _mock_emit_data_source_event(
        user_key,
        source_id=source_id,
        sync_job_id=sync_job_id,
        event_type="sync_completed",
        event_level="info",
        event_message="同步任务执行成功（mock）",
        event_payload={"dataset_id": dataset_id, "dataset_code": dataset_code, "record_count": len(records)},
    )
    return {
        "success": True,
        "mode": "mock",
        "source_id": source_id,
        "job": job,
        "collection_summary": {"inserted": len(records), "updated": 0, "total": len(records)},
        "reused": False,
    }


def _mock_get_sync_job(auth_token: str, sync_job_id: str) -> dict[str, Any]:
    user_key = _auth_user_key(auth_token)
    job = _MOCK_SYNC_JOBS_BY_USER.setdefault(user_key, {}).get(sync_job_id)
    if not job:
        return {"success": False, "mode": "mock", "error": "not_found", "message": "同步任务不存在"}
    return {"success": True, "mode": "mock", "job": job}


def _mock_list_sync_jobs(
    auth_token: str,
    *,
    source_id: str = "",
    limit: int = 20,
) -> dict[str, Any]:
    user_key = _auth_user_key(auth_token)
    jobs = list(_MOCK_SYNC_JOBS_BY_USER.setdefault(user_key, {}).values())
    if source_id:
        jobs = [job for job in jobs if str(job.get("source_id") or "") == source_id]
    jobs = sorted(jobs, key=lambda item: str(item.get("started_at") or ""), reverse=True)
    limited = jobs[: max(1, min(limit, 100))]
    return {"success": True, "mode": "mock", "count": len(limited), "jobs": limited}


def _mock_preview_data_source(auth_token: str, source_id: str, limit: int = 20) -> dict[str, Any]:
    user_key = _auth_user_key(auth_token)
    source = _mock_seed_data_sources(user_key).get(source_id)
    if not source:
        return {"success": False, "mode": "mock", "error": "not_found", "message": "数据源不存在"}
    preview_limit = max(1, min(limit, 100))
    rows = [
        {
            "record_id": idx + 1,
            "source_id": source_id,
            "biz_key": f"{source_id[-6:]}_{idx + 1}",
            "amount": round(100 + idx * 1.23, 2),
            "event_time": _now_iso(),
        }
        for idx in range(preview_limit)
    ]
    return {
        "success": True,
        "mode": "mock",
        "source_id": source_id,
        "rows": rows,
        "count": len(rows),
    }


def _mock_discover_data_source_datasets(
    auth_token: str,
    source_id: str,
    *,
    persist: bool = True,
    discover_mode: str = "",
    openapi_url: str = "",
    openapi_spec: Any = None,
    manual_endpoints: list[dict[str, Any]] | None = None,
    limit: int = 500,
    offset: int = 0,
    target_resource_keys: list[str] | None = None,
) -> dict[str, Any]:
    user_key = _auth_user_key(auth_token)
    source = _mock_seed_data_sources(user_key).get(source_id)
    if not source:
        return {"success": False, "mode": "mock", "error": "not_found", "message": "数据源不存在"}

    source_kind = str(source.get("source_kind") or "")
    provider_code = str(source.get("provider_code") or "")
    discovered_rows = _mock_seed_source_dataset_rows(source)
    normalized_discover_mode = str(discover_mode or "").strip().lower()
    if source_kind == "api" and normalized_discover_mode == "openapi":
        if not openapi_url and not openapi_spec:
            return {
                "success": False,
                "mode": "mock",
                "error": "openapi_missing",
                "message": "请提供 OpenAPI 文档地址或文档内容",
            }
        extra_rows: list[dict[str, Any]] = []
        for idx, endpoint in enumerate(manual_endpoints or []):
            path = str((endpoint or {}).get("path") or "").strip()
            if not path:
                continue
            code = f"openapi_{idx + 1}"
            extra_rows.append(
                _mock_build_dataset(
                    source_id=source_id,
                    dataset_code=code,
                    dataset_name=f"OpenAPI {path}",
                    resource_key=path,
                    dataset_kind="api_endpoint",
                    origin_type="imported_openapi",
                    extract_config={
                        "endpoint": path,
                        "method": str((endpoint or {}).get("method") or "GET").upper(),
                    },
                    schema_summary={"fields": []},
                    sync_strategy={"mode": "manual"},
                    meta={"from_openapi": True},
                )
            )
        if extra_rows:
            discovered_rows.extend(extra_rows)

    requested_targets = {
        str(item or "").strip().lower()
        for item in (target_resource_keys or [])
        if str(item or "").strip()
    }
    if requested_targets:
        discovered_rows = [
            row
            for row in discovered_rows
            if str(row.get("resource_key") or "").strip().lower() in requested_targets
            or str(row.get("dataset_name") or "").strip().lower() in requested_targets
            or str(row.get("dataset_code") or "").strip().lower() in requested_targets
        ]
    total_count = len(discovered_rows)
    if requested_targets:
        batch_rows = discovered_rows
    else:
        safe_offset = max(0, int(offset or 0))
        safe_limit = max(1, min(int(limit or 500), 2000))
        batch_rows = discovered_rows[safe_offset:safe_offset + safe_limit]
    datasets = batch_rows
    persisted_count = 0
    if persist:
        dataset_map, _ = _mock_ensure_data_source_context(user_key)
        source_dataset_map = dataset_map.setdefault(source_id, {})
        for row in batch_rows:
            row = dict(row)
            row["updated_at"] = _now_iso()
            source_dataset_map[str(row["id"])] = row
            persisted_count += 1
        datasets = list(source_dataset_map.values())

    _mock_emit_data_source_event(
        user_key,
        source_id=source_id,
        event_type="datasets_discovered",
        event_level="info",
        event_message=f"发现 {len(batch_rows)} 个数据集（mock）",
        event_payload={
            "persist": persist,
            "discover_mode": normalized_discover_mode or "auto",
            "offset": offset,
            "limit": limit,
            "target_resource_keys": list(target_resource_keys or []),
        },
    )
    if requested_targets:
        matched = {
            str(row.get("resource_key") or "").strip().lower()
            for row in batch_rows
        }
        scan_summary = {
            "mode": "targeted",
            "requested_count": len(requested_targets),
            "matched_count": len(batch_rows),
            "missing_targets": [
                item for item in (target_resource_keys or []) if str(item).strip().lower() not in matched
            ],
            "scanned_count": len(batch_rows),
            "total_count": len(requested_targets),
            "has_more": False,
            "next_offset": None,
            "offset": 0,
            "requested_limit": len(requested_targets),
        }
        message = f"已更新 {len(batch_rows)} / {len(requested_targets)} 个指定对象"
    else:
        next_offset = offset + len(batch_rows)
        scan_summary = {
            "mode": "batch",
            "scanned_count": len(batch_rows),
            "total_count": total_count,
            "offset": max(0, int(offset or 0)),
            "requested_limit": max(1, min(int(limit or 500), 2000)),
            "has_more": next_offset < total_count,
            "next_offset": next_offset if next_offset < total_count else None,
        }
        message = f"本次扫描 {len(batch_rows)} / {total_count} 个数据集"
    return {
        "success": True,
        "mode": "mock",
        "source_id": source_id,
        "provider_code": provider_code,
        "datasets": datasets,
        "dataset_count": len(datasets),
        "persist": persist,
        "persisted_count": persisted_count,
        "scan_summary": scan_summary,
        "message": message,
    }


def _mock_list_data_source_datasets(
    auth_token: str,
    *,
    source_id: str = "",
    status: str = "",
    include_deleted: bool = False,
    limit: int = 500,
    keyword: str = "",
    schema_name: str = "",
    object_type: str = "",
    publish_status: str = "",
    business_object_type: str = "",
    only_published: bool = False,
    page: int = 1,
    page_size: int = 50,
    sort_by: str = "",
    include_heavy: bool = False,
) -> dict[str, Any]:
    user_key = _auth_user_key(auth_token)
    source_map = _mock_seed_data_sources(user_key)
    dataset_map, _ = _mock_ensure_data_source_context(user_key)
    normalized_status = str(status or "").strip().lower()

    if source_id and source_id not in source_map:
        return {"success": False, "mode": "mock", "error": "not_found", "message": "数据源不存在"}

    all_rows: list[dict[str, Any]] = []
    source_ids = [source_id] if source_id else list(dataset_map.keys())
    for sid in source_ids:
        rows = list(dataset_map.get(sid, {}).values())
        all_rows.extend(rows)

    if normalized_status:
        all_rows = [row for row in all_rows if str(row.get("status") or "").lower() == normalized_status]
    if not include_deleted:
        all_rows = [row for row in all_rows if str(row.get("status") or "").lower() != "deleted"]
    normalized_keyword = str(keyword or "").strip().lower()
    normalized_schema_name = str(schema_name or "").strip().lower()
    normalized_object_type = str(object_type or "").strip().lower()
    normalized_publish_status = str(publish_status or "").strip().lower()
    normalized_business_object_type = str(business_object_type or "").strip().lower()

    def _matches(row: dict[str, Any]) -> bool:
        if only_published and str(row.get("publish_status") or "").lower() != "published":
            return False
        if normalized_publish_status and str(row.get("publish_status") or "").lower() != normalized_publish_status:
            return False
        if normalized_schema_name and str(row.get("schema_name") or "").lower() != normalized_schema_name:
            return False
        if normalized_object_type and str(row.get("object_type") or "").lower() != normalized_object_type:
            return False
        if normalized_business_object_type and (
            str(row.get("business_object_type") or "").lower() != normalized_business_object_type
        ):
            return False
        if normalized_keyword:
            haystack = " ".join(
                [
                    str(row.get("dataset_name") or ""),
                    str(row.get("dataset_code") or ""),
                    str(row.get("resource_key") or ""),
                    str(row.get("search_text") or ""),
                ]
            ).lower()
            if normalized_keyword not in haystack:
                return False
        return True

    filtered = [row for row in all_rows if _matches(row)]
    normalized_sort_by = str(sort_by or "").strip().lower()
    if not normalized_sort_by:
        normalized_sort_by = "-updated_at"
    reverse = normalized_sort_by.startswith("-")
    sort_field = normalized_sort_by[1:] if reverse else normalized_sort_by
    if sort_field not in {"updated_at", "dataset_name", "usage_count", "last_used_at"}:
        sort_field = "updated_at"
        reverse = True
    filtered.sort(key=lambda row: str(row.get(sort_field) or ""), reverse=reverse)

    safe_page = max(1, int(page or 1))
    safe_page_size = max(1, min(int(page_size or limit or 50), 200))
    start = (safe_page - 1) * safe_page_size
    end = start + safe_page_size
    limited = filtered[start:end]
    if not include_heavy:
        limited = [
            {
                key: value
                for key, value in row.items()
                if key
                not in {
                    "extract_config",
                    "schema_summary",
                    "sync_strategy",
                    "meta",
                    "field_label_map",
                    "semantic_fields",
                    "low_confidence_fields",
                }
            }
            for row in limited
        ]
    return {
        "success": True,
        "mode": "mock",
        "count": len(limited),
        "total": len(filtered),
        "page": safe_page,
        "page_size": safe_page_size,
        "datasets": limited,
    }


def _mock_get_data_source_dataset(
    auth_token: str,
    *,
    dataset_id: str = "",
    source_id: str = "",
    dataset_code: str = "",
    resource_key: str = "",
) -> dict[str, Any]:
    user_key = _auth_user_key(auth_token)
    source_map = _mock_seed_data_sources(user_key)
    dataset_map, _ = _mock_ensure_data_source_context(user_key)
    target: dict[str, Any] | None = None

    if dataset_id:
        for rows in dataset_map.values():
            if dataset_id in rows:
                target = rows[dataset_id]
                break
    if not target:
        if not source_id:
            return {"success": False, "mode": "mock", "error": "bad_request", "message": "缺少 dataset_id 或 source_id"}
        rows = list(dataset_map.get(source_id, {}).values())
        if dataset_code:
            target = next((item for item in rows if str(item.get("dataset_code") or "") == dataset_code), None)
        elif resource_key:
            target = next((item for item in rows if str(item.get("resource_key") or "") == resource_key), None)

    if not target:
        return {"success": False, "mode": "mock", "error": "not_found", "message": "数据集不存在"}

    target_source_id = str(target.get("data_source_id") or "")
    source = source_map.get(target_source_id, {})
    return {
        "success": True,
        "mode": "mock",
        "dataset": target,
        "source_summary": {
            "id": target_source_id,
            "name": source.get("name") or "",
            "source_kind": source.get("source_kind") or "",
            "provider_code": source.get("provider_code") or "",
            "health_status": source.get("health_status") or "unknown",
        },
        "health_summary": {
            "source_health_status": source.get("health_status") or "unknown",
            "dataset_health_status": target.get("health_status") or "unknown",
        },
    }


def _mock_upsert_data_source_dataset(
    auth_token: str,
    source_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    user_key = _auth_user_key(auth_token)
    source_map = _mock_seed_data_sources(user_key)
    if source_id not in source_map:
        return {"success": False, "mode": "mock", "error": "not_found", "message": "数据源不存在"}

    dataset_code = str(payload.get("dataset_code") or "").strip()
    if not dataset_code:
        return {"success": False, "mode": "mock", "error": "bad_request", "message": "dataset_code 不能为空"}

    dataset_map, _ = _mock_ensure_data_source_context(user_key)
    source_dataset_map = dataset_map.setdefault(source_id, {})
    existing = next(
        (
            row for row in source_dataset_map.values()
            if str(row.get("dataset_code") or "") == dataset_code
        ),
        None,
    )
    now = _now_iso()
    if existing:
        row = dict(existing)
        row.update(payload)
        row["updated_at"] = now
    else:
        row = _mock_build_dataset(
            source_id=source_id,
            dataset_code=dataset_code,
            dataset_name=str(payload.get("dataset_name") or dataset_code),
            resource_key=str(payload.get("resource_key") or dataset_code),
            dataset_kind=str(payload.get("dataset_kind") or "table"),
            origin_type=str(payload.get("origin_type") or "manual"),
            extract_config=dict(payload.get("extract_config") or {}),
            schema_summary=dict(payload.get("schema_summary") or {}),
            sync_strategy=dict(payload.get("sync_strategy") or {}),
            status=str(payload.get("status") or "active"),
            enabled=bool(payload.get("enabled", True)),
            health_status=str(payload.get("health_status") or "unknown"),
            meta=dict(payload.get("meta") or {}),
        )
        row["created_at"] = now
        row["updated_at"] = now
    source_dataset_map[str(row["id"])] = row

    _mock_emit_data_source_event(
        user_key,
        source_id=source_id,
        event_type="dataset_upserted",
        event_level="info",
        event_message=f"数据集 {row.get('dataset_name') or dataset_code} 已更新（mock）",
        event_payload={"dataset_id": row.get("id"), "dataset_code": dataset_code},
    )
    source = source_map[source_id]
    return {
        "success": True,
        "mode": "mock",
        "dataset": row,
        "source_summary": {
            "id": source_id,
            "name": source.get("name") or "",
            "source_kind": source.get("source_kind") or "",
            "provider_code": source.get("provider_code") or "",
        },
        "message": "数据集已更新",
    }


def _mock_disable_data_source_dataset(
    auth_token: str,
    dataset_id: str,
    *,
    reason: str = "",
) -> dict[str, Any]:
    user_key = _auth_user_key(auth_token)
    dataset_map, _ = _mock_ensure_data_source_context(user_key)
    for source_id, source_dataset_map in dataset_map.items():
        row = source_dataset_map.get(dataset_id)
        if not row:
            continue
        row["status"] = "disabled"
        row["enabled"] = False
        row["health_status"] = "disabled"
        row["last_error_message"] = reason or "数据集已停用"
        row["updated_at"] = _now_iso()
        _mock_emit_data_source_event(
            user_key,
            source_id=source_id,
            event_type="dataset_disabled",
            event_level="warn",
            event_message=row["last_error_message"],
            event_payload={"dataset_id": dataset_id},
        )
        return {"success": True, "mode": "mock", "dataset": row, "message": "数据集已停用"}
    return {"success": False, "mode": "mock", "error": "not_found", "message": "数据集不存在"}


def _mock_list_data_source_events(
    auth_token: str,
    *,
    source_id: str = "",
    sync_job_id: str = "",
    event_level: str = "",
    limit: int = 200,
) -> dict[str, Any]:
    user_key = _auth_user_key(auth_token)
    _mock_ensure_data_source_context(user_key)
    events = list(_MOCK_DATA_SOURCE_EVENTS_BY_USER.setdefault(user_key, []))

    if source_id:
        events = [event for event in events if str(event.get("data_source_id") or "") == source_id]
    if sync_job_id:
        events = [event for event in events if str(event.get("sync_job_id") or "") == sync_job_id]
    if event_level:
        expected_level = str(event_level).strip().lower()
        events = [event for event in events if str(event.get("event_level") or "").lower() == expected_level]

    events = sorted(events, key=lambda item: str(item.get("created_at") or ""), reverse=True)
    limited = events[: max(1, min(limit, 1000))]
    return {
        "success": True,
        "mode": "mock",
        "count": len(limited),
        "events": limited,
    }


def _mock_preflight_rule_binding(
    auth_token: str,
    *,
    binding_scope: str,
    binding_code: str,
    stale_after_minutes: int = 24 * 60,
) -> dict[str, Any]:
    user_key = _auth_user_key(auth_token)
    source_map = _mock_seed_data_sources(user_key)
    _mock_ensure_data_source_context(user_key)
    issues: list[dict[str, Any]] = []
    normalized_scope = str(binding_scope or "").strip().lower()
    normalized_code = str(binding_code or "").strip()
    now = datetime.now(timezone.utc)

    def append_issue(code: str, level: str, message: str) -> None:
        issues.append(
            {
                "code": code,
                "level": level,
                "message": message,
                "binding_scope": normalized_scope,
                "binding_code": normalized_code,
            }
        )

    if not normalized_scope or normalized_scope not in {"proc", "recon"}:
        append_issue("binding_scope_invalid", "error", "任务类型无效，无法执行数据预检")
    if not normalized_code:
        append_issue("binding_code_missing", "error", "规则编码为空，无法执行数据预检")

    sample_source = next(iter(source_map.values()), None)
    if not sample_source:
        append_issue("source_missing", "error", "当前账号下未找到可用数据源")
    else:
        source_id = str(sample_source.get("id") or "")
        datasets = _mock_collect_source_datasets(user_key, source_id)
        if not datasets:
            append_issue("dataset_missing", "error", "当前规则未绑定可用数据集")
        else:
            first_dataset = datasets[0]
            sync_time = first_dataset.get("last_sync_at")
            if isinstance(sync_time, str) and sync_time:
                try:
                    sync_dt = datetime.fromisoformat(sync_time.replace("Z", "+00:00"))
                    if sync_dt.tzinfo is None:
                        sync_dt = sync_dt.replace(tzinfo=timezone.utc)
                    stale_threshold = now.timestamp() - max(1, stale_after_minutes) * 60
                    if sync_dt.timestamp() < stale_threshold:
                        append_issue(
                            "dataset_stale",
                            "warn",
                            f"数据集 {first_dataset.get('dataset_name') or first_dataset.get('dataset_code')} 最近采集时间过旧",
                        )
                except Exception:
                    append_issue("dataset_sync_time_invalid", "warn", "数据集最近同步时间格式无效")

    blocking = [item for item in issues if str(item.get("level") or "") == "error"]
    summary = {
        "issue_count": len(issues),
        "blocking_issue_count": len(blocking),
        "requirement_count": 0,
        "issue_level_count": {
            "error": len(blocking),
            "warn": len([item for item in issues if str(item.get("level") or "") == "warn"]),
        },
        "issue_code_count": {
            str(item.get("code") or "unknown"): len(
                [issue for issue in issues if str(issue.get("code") or "unknown") == str(item.get("code") or "unknown")]
            )
            for item in issues
        },
    }
    return {
        "success": True,
        "mode": "mock",
        "ready": len(blocking) == 0,
        "binding_scope": normalized_scope,
        "binding_code": normalized_code,
        "summary": summary,
        "preflight": {
            "ready": len(blocking) == 0,
            "issue_count": len(issues),
            "blocking_issue_count": len(blocking),
            "issues": issues,
            "requirements": [],
        },
    }


async def data_source_list(
    auth_token: str,
    *,
    mode: str = "",
    source_kind: str = "",
    domain_type: str = "",
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}

    normalized_mode = _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    if normalized_mode == "mock":
        return _mock_list_data_sources(auth_token, source_kind=source_kind, domain_type=domain_type)

    args: dict[str, Any] = {"auth_token": auth_token, "mode": normalized_mode}
    if source_kind:
        args["source_kind"] = source_kind
    if domain_type:
        args["domain_type"] = domain_type
    result = await call_mcp_tool("data_source_list", args)
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return _mock_list_data_sources(auth_token, source_kind=source_kind, domain_type=domain_type)
    return _attach_mode(result, normalized_mode)


async def data_source_get(
    auth_token: str,
    source_id: str,
    *,
    mode: str = "",
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not source_id:
        return {"success": False, "error": "source_id 不能为空"}

    normalized_mode = _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    if normalized_mode == "mock":
        return _mock_get_data_source(auth_token, source_id)

    result = await call_mcp_tool(
        "data_source_get",
        {"auth_token": auth_token, "source_id": source_id, "mode": normalized_mode},
    )
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return _mock_get_data_source(auth_token, source_id)
    return _attach_mode(result, normalized_mode)


async def data_source_get_browser_playbook_detail(
    auth_token: str,
    source_id: str,
    *,
    record_limit: int = 100,
    mode: str = "",
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not source_id:
        return {"success": False, "error": "source_id 不能为空"}

    normalized_mode = _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    result = await call_mcp_tool(
        "data_source_get_browser_playbook_detail",
        {
            "auth_token": auth_token,
            "source_id": source_id,
            "record_limit": record_limit,
            "mode": normalized_mode,
        },
    )
    return _attach_mode(result, normalized_mode)


async def data_source_create(
    auth_token: str,
    payload: dict[str, Any],
    *,
    mode: str = "",
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}

    normalized_mode = _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    if normalized_mode == "mock":
        return _mock_create_data_source(auth_token, payload)

    result = await call_mcp_tool(
        "data_source_create",
        {"auth_token": auth_token, "mode": normalized_mode, **payload},
    )
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return _mock_create_data_source(auth_token, payload)
    return _attach_mode(result, normalized_mode)


async def data_source_update(
    auth_token: str,
    source_id: str,
    payload: dict[str, Any],
    *,
    mode: str = "",
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not source_id:
        return {"success": False, "error": "source_id 不能为空"}

    normalized_mode = _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    if normalized_mode == "mock":
        return _mock_update_data_source(auth_token, source_id, payload)

    result = await call_mcp_tool(
        "data_source_update",
        {
            "auth_token": auth_token,
            "source_id": source_id,
            "mode": normalized_mode,
            **payload,
        },
    )
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return _mock_update_data_source(auth_token, source_id, payload)
    return _attach_mode(result, normalized_mode)


async def data_source_disable(
    auth_token: str,
    source_id: str,
    *,
    reason: str = "",
    mode: str = "",
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not source_id:
        return {"success": False, "error": "source_id 不能为空"}

    normalized_mode = _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    if normalized_mode == "mock":
        return _mock_disable_data_source(auth_token, source_id, reason=reason)

    args: dict[str, Any] = {
        "auth_token": auth_token,
        "source_id": source_id,
        "mode": normalized_mode,
    }
    if reason:
        args["reason"] = reason
    result = await call_mcp_tool("data_source_disable", args)
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return _mock_disable_data_source(auth_token, source_id, reason=reason)
    return _attach_mode(result, normalized_mode)


async def data_source_delete(
    auth_token: str,
    source_id: str,
    *,
    mode: str = "",
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not source_id:
        return {"success": False, "error": "source_id 不能为空"}

    normalized_mode = _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    if normalized_mode == "mock":
        return _mock_delete_data_source(auth_token, source_id)

    result = await call_mcp_tool(
        "data_source_delete",
        {
            "auth_token": auth_token,
            "source_id": source_id,
            "mode": normalized_mode,
        },
    )
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return _mock_delete_data_source(auth_token, source_id)
    return _attach_mode(result, normalized_mode)


async def data_source_test(
    auth_token: str,
    source_id: str,
    *,
    mode: str = "",
    connection_config: dict[str, Any] | None = None,
    auth_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not source_id:
        return {"success": False, "error": "source_id 不能为空"}

    normalized_mode = _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    if normalized_mode == "mock":
        return _mock_test_data_source(auth_token, source_id)

    result = await call_mcp_tool(
        "data_source_test",
        {
            "auth_token": auth_token,
            "source_id": source_id,
            "mode": normalized_mode,
            **({"connection_config": connection_config} if isinstance(connection_config, dict) and connection_config else {}),
            **({"auth_config": auth_config} if isinstance(auth_config, dict) and auth_config else {}),
        },
    )
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return _mock_test_data_source(auth_token, source_id)
    return _attach_mode(result, normalized_mode)


async def data_source_register_browser_playbook(
    auth_token: str,
    source_id: str,
    *,
    playbook_id: str,
    version: str,
    title: str,
    playbook_body: dict[str, Any],
    credential_username: str,
    credential_password: str,
    verification_biz_date: str,
    shop_id: str = "",
    agent_id: str = "",
    dataset_id: str = "",
    egress_group: str = "",
) -> dict[str, Any]:
    """Wrap finance-mcp's browser playbook registration tool.

    Returns ``{success, status:'verification_pending', verification_sync_job_id, ...}``
    on accept. The frontend then polls the verification sync_job status and calls
    ``data_source_finalize_browser_playbook_registration`` after success.
    """
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not source_id:
        return {"success": False, "error": "source_id 不能为空"}

    return await call_mcp_tool(
        "data_source_register_browser_playbook",
        {
            "auth_token": auth_token,
            "source_id": source_id,
            "playbook_id": playbook_id,
            "version": version,
            "title": title,
            "playbook_body": playbook_body,
            "shop_id": shop_id,
            "agent_id": agent_id,
            "credential_username": credential_username,
            "credential_password": credential_password,
            "verification_biz_date": verification_biz_date,
            "dataset_id": dataset_id,
            "egress_group": egress_group,
        },
    )


async def data_source_register_browser_collection(
    auth_token: str,
    *,
    shop_name: str,
    template_key: str,
    template_version: int,
    credentials: dict[str, Any],
    policy: dict[str, Any],
    handoff: dict[str, Any],
    idempotency_key: str,
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not str(shop_name or "").strip():
        return {"success": False, "error": "店铺名称不能为空"}
    if not str(template_key or "").strip():
        return {"success": False, "error": "系统模板不能为空"}
    return await call_mcp_tool(
        "data_source_register_browser_collection",
        {
            "auth_token": auth_token,
            "shop_name": str(shop_name).strip(),
            "template_key": str(template_key).strip(),
            "template_version": int(template_version),
            "credentials": dict(credentials or {}),
            "policy": dict(policy or {}),
            "handoff": dict(handoff or {}),
            "idempotency_key": str(idempotency_key or "").strip(),
        },
    )


async def data_source_list_browser_collection_templates(auth_token: str) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    return await call_mcp_tool(
        "data_source_list_browser_collection_templates",
        {"auth_token": auth_token},
    )


async def data_source_get_browser_collection_template_configuration(
    auth_token: str,
    *,
    template_key: str,
    version: int,
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not str(template_key or "").strip():
        return {"success": False, "error": "template_key 不能为空"}
    return await call_mcp_tool(
        "data_source_get_browser_collection_template_configuration",
        {
            "auth_token": auth_token,
            "template_key": str(template_key).strip(),
            "version": int(version),
        },
    )


async def data_source_update_browser_playbook_credential(
    auth_token: str,
    source_id: str,
    *,
    credential_username: str,
    credential_password: str,
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not source_id:
        return {"success": False, "error": "source_id 不能为空"}
    if not str(credential_username or "").strip():
        return {"success": False, "error": "登录账号不能为空"}
    if not credential_password:
        return {"success": False, "error": "密码不能为空"}

    return await call_mcp_tool(
        "data_source_update_browser_playbook_credential",
        {
            "auth_token": auth_token,
            "source_id": source_id,
            "credential_username": credential_username,
            "credential_password": credential_password,
        },
    )


async def data_source_retry_browser_playbook_verification(
    auth_token: str,
    source_id: str,
    *,
    verification_biz_date: str = "",
    dataset_id: str = "",
    force_collection: bool = True,
) -> dict[str, Any]:
    """Create a new verification sync job for an existing browser task."""
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not source_id:
        return {"success": False, "error": "source_id 不能为空"}

    return await call_mcp_tool(
        "data_source_retry_browser_playbook_verification",
        {
            "auth_token": auth_token,
            "source_id": source_id,
            "verification_biz_date": verification_biz_date,
            "dataset_id": dataset_id,
            "force_collection": bool(force_collection),
        },
    )


async def data_source_finalize_browser_playbook_registration(
    auth_token: str,
    *,
    verification_sync_job_id: str,
) -> dict[str, Any]:
    """Activate playbook + binding after the verification sync_job succeeded."""
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not verification_sync_job_id:
        return {"success": False, "error": "verification_sync_job_id 不能为空"}

    return await call_mcp_tool(
        "data_source_finalize_browser_playbook_registration",
        {
            "auth_token": auth_token,
            "verification_sync_job_id": verification_sync_job_id,
        },
    )


async def data_source_authorize(
    auth_token: str,
    source_id: str,
    *,
    return_path: str = "/",
    mode: str = "",
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not source_id:
        return {"success": False, "error": "source_id 不能为空"}

    normalized_mode = _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    if normalized_mode == "mock":
        return _mock_authorize_data_source(auth_token, source_id, return_path=return_path)

    result = await call_mcp_tool(
        "data_source_authorize",
        {
            "auth_token": auth_token,
            "source_id": source_id,
            "return_path": return_path,
            "mode": normalized_mode,
        },
    )
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return _mock_authorize_data_source(auth_token, source_id, return_path=return_path)
    return _attach_mode(result, normalized_mode)


async def data_source_handle_callback(
    source_id: str,
    *,
    state: str = "",
    code: str = "",
    error: str = "",
    error_description: str = "",
    mode: str = "",
) -> dict[str, Any]:
    if not source_id:
        return {"success": False, "error": "source_id 不能为空"}

    normalized_mode = _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    if normalized_mode == "mock":
        return _mock_handle_data_source_callback(
            source_id,
            state=state,
            code=code,
            error=error,
            error_description=error_description,
        )

    result = await call_mcp_tool(
        "data_source_handle_callback",
        {
            "source_id": source_id,
            "state": state,
            "code": code,
            "error": error,
            "error_description": error_description,
            "mode": normalized_mode,
        },
    )
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return _mock_handle_data_source_callback(
            source_id,
            state=state,
            code=code,
            error=error,
            error_description=error_description,
        )
    return _attach_mode(result, normalized_mode)


async def data_source_trigger_sync(
    auth_token: str,
    source_id: str,
    *,
    idempotency_key: str = "",
    window_start: str = "",
    window_end: str = "",
    params: dict[str, Any] | None = None,
    mode: str = "",
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not source_id:
        return {"success": False, "error": "source_id 不能为空"}

    normalized_mode = "mock" if _is_mock_source_id(source_id) else _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    if normalized_mode == "mock":
        return _mock_trigger_sync(
            auth_token,
            source_id,
            idempotency_key=idempotency_key,
            window_start=window_start,
            window_end=window_end,
            params=params,
        )

    args: dict[str, Any] = {
        "auth_token": auth_token,
        "source_id": source_id,
        "mode": normalized_mode,
    }
    if idempotency_key:
        args["idempotency_key"] = idempotency_key
    if window_start:
        args["window_start"] = window_start
    if window_end:
        args["window_end"] = window_end
    if params:
        args["params"] = params
    result = await call_mcp_tool("data_source_trigger_sync", args)
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return _mock_trigger_sync(
            auth_token,
            source_id,
            idempotency_key=idempotency_key,
            window_start=window_start,
            window_end=window_end,
            params=params,
        )
    return _attach_mode(result, normalized_mode)


async def data_source_trigger_dataset_collection(
    auth_token: str,
    source_id: str,
    *,
    dataset_id: str = "",
    resource_key: str = "",
    biz_date: str = "",
    idempotency_key: str = "",
    trigger_mode: str = "",
    background: bool | None = None,
    params: dict[str, Any] | None = None,
    mode: str = "",
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not source_id:
        return {"success": False, "error": "source_id 不能为空"}
    if not dataset_id and not resource_key:
        return {"success": False, "error": "dataset_id 或 resource_key 不能为空"}

    normalized_mode = _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    if normalized_mode == "mock" or _is_mock_source_id(source_id):
        trigger_result = _mock_trigger_sync(
            auth_token,
            source_id,
            params={
                **dict(params or {}),
                "dataset_id": dataset_id,
                "resource_key": resource_key,
                "biz_date": biz_date,
            },
        )
        return _attach_mode(trigger_result, "mock")
    payload: dict[str, Any] = {
        "auth_token": auth_token,
        "source_id": source_id,
        "mode": normalized_mode,
    }
    if dataset_id:
        payload["dataset_id"] = dataset_id
    if resource_key:
        payload["resource_key"] = resource_key
    if biz_date:
        payload["biz_date"] = biz_date
    if idempotency_key:
        payload["idempotency_key"] = idempotency_key
    if trigger_mode:
        payload["trigger_mode"] = trigger_mode
    if background is not None:
        payload["background"] = bool(background)
    if params:
        payload["params"] = params
    result = await call_mcp_tool("data_source_trigger_dataset_collection", payload)
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        trigger_result = _mock_trigger_sync(
            auth_token,
            source_id,
            params={
                **dict(params or {}),
                "dataset_id": dataset_id,
                "resource_key": resource_key,
                "biz_date": biz_date,
            },
        )
        return _attach_mode(trigger_result, "mock")
    return _attach_mode(result, normalized_mode)


async def data_source_get_sync_job(
    auth_token: str,
    sync_job_id: str,
    *,
    mode: str = "",
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not sync_job_id:
        return {"success": False, "error": "sync_job_id 不能为空"}

    normalized_mode = _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    if normalized_mode == "mock":
        return _mock_get_sync_job(auth_token, sync_job_id)

    result = await call_mcp_tool(
        "data_source_get_sync_job",
        {"auth_token": auth_token, "sync_job_id": sync_job_id, "mode": normalized_mode},
    )
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return _mock_get_sync_job(auth_token, sync_job_id)
    return _attach_mode(result, normalized_mode)


async def data_source_clear_browser_sync_job(
    auth_token: str,
    sync_job_id: str,
    *,
    reason: str = "",
    mode: str = "",
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not sync_job_id:
        return {"success": False, "error": "sync_job_id 不能为空"}

    normalized_mode = _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    if normalized_mode == "mock":
        return {
            "success": True,
            "mode": "mock",
            "job": {
                "id": sync_job_id,
                "sync_job_id": sync_job_id,
                "job_status": "cancelled",
                "status": "cancelled",
                "browser_fail_reason": "MANUAL_CLEARED",
                "error_message": "MANUAL_CLEARED: operator cleared stuck browser task",
            },
            "message": "当前浏览器任务已清除，可重新下发或等待后续任务执行",
        }

    payload: dict[str, Any] = {
        "auth_token": auth_token,
        "sync_job_id": sync_job_id,
        "mode": normalized_mode,
    }
    if str(reason or "").strip():
        payload["reason"] = str(reason).strip()
    result = await call_mcp_tool("data_source_clear_browser_sync_job", payload)
    return _attach_mode(result, normalized_mode)


async def data_source_list_sync_jobs(
    auth_token: str,
    *,
    source_id: str = "",
    limit: int = 20,
    mode: str = "",
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}

    normalized_mode = _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    if normalized_mode == "mock":
        return _mock_list_sync_jobs(auth_token, source_id=source_id, limit=limit)

    args: dict[str, Any] = {"auth_token": auth_token, "limit": max(1, min(limit, 100)), "mode": normalized_mode}
    if source_id:
        args["source_id"] = source_id
    result = await call_mcp_tool("data_source_list_sync_jobs", args)
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return _mock_list_sync_jobs(auth_token, source_id=source_id, limit=limit)
    return _attach_mode(result, normalized_mode)


async def data_source_get_dataset_collection_detail(
    auth_token: str,
    source_id: str,
    *,
    dataset_id: str = "",
    resource_key: str = "",
    limit: int = 10,
    sample_limit: int = 20,
    mode: str = "",
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not source_id:
        return {"success": False, "error": "source_id 不能为空"}

    normalized_mode = _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    args: dict[str, Any] = {
        "auth_token": auth_token,
        "source_id": source_id,
        "limit": max(1, min(limit, 50)),
        "sample_limit": max(1, min(sample_limit, 50)),
        "mode": normalized_mode,
    }
    if dataset_id:
        args["dataset_id"] = dataset_id
    if resource_key:
        args["resource_key"] = resource_key
    result = await call_mcp_tool("data_source_get_dataset_collection_detail", args)
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return {
            "success": True,
            "source_id": source_id,
            "resource_key": resource_key,
            "collection_status": {
                "status": "not_started",
                "message": "当前环境尚未接入采集详情",
                "can_initialize": False,
            },
            "semantic_status": {
                "status": "waiting_for_samples",
                "message": "等待真实样本",
                "can_refresh": False,
            },
            "field_groups": [],
            "sample_limit": max(1, min(sample_limit, 50)),
            "jobs": [],
            "rows": [],
            "count": 0,
            "row_count": 0,
            "message": "当前环境尚未接入采集详情",
        }
    return _attach_mode(result, normalized_mode)


async def data_source_list_collection_records(
    auth_token: str,
    source_id: str,
    *,
    dataset_id: str = "",
    resource_key: str = "",
    biz_date: str = "",
    limit: int = 20,
    mode: str = "",
    filters: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not source_id:
        return {"success": False, "error": "source_id 不能为空"}

    normalized_mode = _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    args: dict[str, Any] = {
        "auth_token": auth_token,
        "source_id": source_id,
        "limit": max(1, min(limit, 1000)),
        "mode": normalized_mode,
    }
    if dataset_id:
        args["dataset_id"] = dataset_id
    if resource_key:
        args["resource_key"] = resource_key
    if biz_date:
        args["biz_date"] = biz_date
    if filters:
        args["filters"] = filters

    result = await call_mcp_tool("data_source_list_collection_records", args)
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return _mock_list_collection_records(
            auth_token,
            source_id,
            dataset_id=dataset_id,
            resource_key=resource_key,
            biz_date=biz_date,
            limit=limit,
        )
    return _attach_mode(result, normalized_mode)



async def data_source_preview(
    auth_token: str,
    source_id: str,
    *,
    limit: int = 20,
    mode: str = "",
    resource_key: str = "",
    dataset_id: str = "",
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not source_id:
        return {"success": False, "error": "source_id 不能为空"}

    normalized_mode = "mock" if _is_mock_source_id(source_id) else _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    if normalized_mode == "mock":
        return _mock_preview_data_source(auth_token, source_id, limit=limit)

    payload: dict[str, Any] = {
        "auth_token": auth_token,
        "source_id": source_id,
        "limit": max(1, min(limit, 100)),
        "mode": normalized_mode,
    }
    if resource_key:
        payload["resource_key"] = resource_key
    if dataset_id:
        payload["dataset_id"] = dataset_id
    result = await call_mcp_tool("data_source_preview", payload)
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return _mock_preview_data_source(auth_token, source_id, limit=limit)
    return _attach_mode(result, normalized_mode)


async def data_source_get_dataset_detail(
    auth_token: str,
    source_id: str,
    *,
    dataset_id: str = "",
    resource_key: str = "",
    sample_limit: int = 10,
    refresh: bool = False,
    mode: str = "",
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not source_id:
        return {"success": False, "error": "source_id 不能为空"}
    normalized_mode = "mock" if _is_mock_source_id(source_id) else _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    payload: dict[str, Any] = {
        "auth_token": auth_token,
        "source_id": source_id,
        "sample_limit": max(1, min(sample_limit, 50)),
        "refresh": bool(refresh),
        "mode": normalized_mode,
    }
    if dataset_id:
        payload["dataset_id"] = dataset_id
    if resource_key:
        payload["resource_key"] = resource_key
    result = await call_mcp_tool("data_source_get_dataset_detail", payload)
    return _attach_mode(result, normalized_mode)


async def data_source_discover_datasets(
    auth_token: str,
    source_id: str,
    *,
    persist: bool = True,
    limit: int = 500,
    offset: int = 0,
    schema_whitelist: list[str] | None = None,
    target_resource_keys: list[str] | None = None,
    discover_mode: str = "",
    openapi_url: str = "",
    openapi_spec: Any = None,
    manual_endpoints: list[dict[str, Any]] | None = None,
    mode: str = "",
    connection_config: dict[str, Any] | None = None,
    auth_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not source_id:
        return {"success": False, "error": "source_id 不能为空"}

    normalized_mode = _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    if normalized_mode == "mock":
        return _mock_discover_data_source_datasets(
            auth_token,
            source_id,
            persist=persist,
            limit=limit,
            offset=offset,
            target_resource_keys=target_resource_keys,
            discover_mode=discover_mode,
            openapi_url=openapi_url,
            openapi_spec=openapi_spec,
            manual_endpoints=manual_endpoints,
        )

    args: dict[str, Any] = {
        "auth_token": auth_token,
        "source_id": source_id,
        "persist": bool(persist),
        "limit": max(1, min(limit, 2000)),
        "offset": max(0, int(offset or 0)),
        "mode": normalized_mode,
    }
    if schema_whitelist:
        args["schema_whitelist"] = [str(item).strip() for item in schema_whitelist if str(item).strip()]
    if target_resource_keys:
        args["target_resource_keys"] = [str(item).strip() for item in target_resource_keys if str(item).strip()]
    if discover_mode:
        args["discover_mode"] = discover_mode
    if openapi_url:
        args["openapi_url"] = openapi_url
    if openapi_spec is not None:
        args["openapi_spec"] = openapi_spec
    if manual_endpoints:
        args["manual_endpoints"] = manual_endpoints
    if isinstance(connection_config, dict) and connection_config:
        args["connection_config"] = connection_config
    if isinstance(auth_config, dict) and auth_config:
        args["auth_config"] = auth_config

    result = await call_mcp_tool("data_source_discover_datasets", args)
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return _mock_discover_data_source_datasets(
            auth_token,
            source_id,
            persist=persist,
            limit=limit,
            offset=offset,
            target_resource_keys=target_resource_keys,
            discover_mode=discover_mode,
            openapi_url=openapi_url,
            openapi_spec=openapi_spec,
            manual_endpoints=manual_endpoints,
        )
    return _attach_mode(result, normalized_mode)


async def data_source_list_datasets(
    auth_token: str,
    *,
    source_id: str = "",
    status: str = "",
    include_deleted: bool = False,
    limit: int = 500,
    keyword: str = "",
    schema_name: str = "",
    object_type: str = "",
    publish_status: str = "",
    business_object_type: str = "",
    only_published: bool = False,
    page: int = 1,
    page_size: int = 50,
    sort_by: str = "",
    include_heavy: bool = False,
    mode: str = "",
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}

    normalized_mode = _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    if normalized_mode == "mock":
        return _mock_list_data_source_datasets(
            auth_token,
            source_id=source_id,
            status=status,
            include_deleted=include_deleted,
            limit=limit,
            keyword=keyword,
            schema_name=schema_name,
            object_type=object_type,
            publish_status=publish_status,
            business_object_type=business_object_type,
            only_published=only_published,
            page=page,
            page_size=page_size,
            sort_by=sort_by,
            include_heavy=include_heavy,
        )

    args: dict[str, Any] = {
        "auth_token": auth_token,
        "include_deleted": bool(include_deleted),
        "limit": max(1, min(limit, 2000)),
        "keyword": keyword,
        "schema_name": schema_name,
        "object_type": object_type,
        "publish_status": publish_status,
        "business_object_type": business_object_type,
        "only_published": bool(only_published),
        "page": max(1, int(page or 1)),
        "page_size": max(1, min(int(page_size or 50), 200)),
        "sort_by": sort_by,
        "include_heavy": bool(include_heavy),
        "mode": normalized_mode,
    }
    if source_id:
        args["source_id"] = source_id
    if status:
        args["status"] = status
    result = await call_mcp_tool("data_source_list_datasets", args)
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return _mock_list_data_source_datasets(
            auth_token,
            source_id=source_id,
            status=status,
            include_deleted=include_deleted,
            limit=limit,
            keyword=keyword,
            schema_name=schema_name,
            object_type=object_type,
            publish_status=publish_status,
            business_object_type=business_object_type,
            only_published=only_published,
            page=page,
            page_size=page_size,
            sort_by=sort_by,
            include_heavy=include_heavy,
        )
    return _attach_mode(result, normalized_mode)


async def data_source_get_dataset(
    auth_token: str,
    *,
    dataset_id: str = "",
    source_id: str = "",
    dataset_code: str = "",
    resource_key: str = "",
    mode: str = "",
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not dataset_id and not source_id:
        return {"success": False, "error": "dataset_id 或 source_id 至少提供一个"}

    normalized_mode = _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    if normalized_mode == "mock":
        return _mock_get_data_source_dataset(
            auth_token,
            dataset_id=dataset_id,
            source_id=source_id,
            dataset_code=dataset_code,
            resource_key=resource_key,
        )

    args: dict[str, Any] = {
        "auth_token": auth_token,
        "mode": normalized_mode,
    }
    if dataset_id:
        args["dataset_id"] = dataset_id
    if source_id:
        args["source_id"] = source_id
    if dataset_code:
        args["dataset_code"] = dataset_code
    if resource_key:
        args["resource_key"] = resource_key
    result = await call_mcp_tool("data_source_get_dataset", args)
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return _mock_get_data_source_dataset(
            auth_token,
            dataset_id=dataset_id,
            source_id=source_id,
            dataset_code=dataset_code,
            resource_key=resource_key,
        )
    return _attach_mode(result, normalized_mode)


async def data_source_upsert_dataset(
    auth_token: str,
    source_id: str,
    payload: dict[str, Any],
    *,
    mode: str = "",
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not source_id:
        return {"success": False, "error": "source_id 不能为空"}

    normalized_mode = _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    if normalized_mode == "mock":
        return _mock_upsert_data_source_dataset(auth_token, source_id, payload)

    args: dict[str, Any] = {"auth_token": auth_token, "source_id": source_id, "mode": normalized_mode}
    args.update(payload or {})
    result = await call_mcp_tool("data_source_upsert_dataset", args)
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return _mock_upsert_data_source_dataset(auth_token, source_id, payload)
    return _attach_mode(result, normalized_mode)


async def data_source_disable_dataset(
    auth_token: str,
    dataset_id: str,
    *,
    reason: str = "",
    mode: str = "",
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not dataset_id:
        return {"success": False, "error": "dataset_id 不能为空"}

    normalized_mode = _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    if normalized_mode == "mock":
        return _mock_disable_data_source_dataset(auth_token, dataset_id, reason=reason)

    args: dict[str, Any] = {"auth_token": auth_token, "dataset_id": dataset_id, "mode": normalized_mode}
    if reason:
        args["reason"] = reason
    result = await call_mcp_tool("data_source_disable_dataset", args)
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return _mock_disable_data_source_dataset(auth_token, dataset_id, reason=reason)
    return _attach_mode(result, normalized_mode)


def _mock_extract_dataset_field_names(dataset: dict[str, Any]) -> list[str]:
    schema_summary = dataset.get("schema_summary")
    names: list[str] = []
    if isinstance(schema_summary, dict):
        columns = schema_summary.get("columns")
        if isinstance(columns, list):
            for column in columns:
                if not isinstance(column, dict):
                    continue
                name = str(column.get("name") or column.get("column_name") or "").strip()
                if name and name not in names:
                    names.append(name)
    return names


def _mock_build_dataset_semantic_profile(dataset: dict[str, Any]) -> dict[str, Any]:
    dataset_name = str(dataset.get("dataset_name") or dataset.get("dataset_code") or "业务数据集").strip() or "业务数据集"
    field_names = _mock_extract_dataset_field_names(dataset)
    field_label_map = {name: name for name in field_names}
    key_fields = list(field_label_map.values())[:6]
    fields = [
        {
            "raw_name": name,
            "display_name": field_label_map[name],
            "semantic_type": "",
            "business_role": "",
            "description": "",
            "confidence": 0.6,
            "sample_values": [],
            "confirmed_by_user": False,
        }
        for name in field_names
    ]
    return {
        "version": 1,
        "status": "generated_basic",
        "business_name": dataset_name,
        "business_description": f"{dataset_name}，用于 mock 数据连接场景。",
        "key_fields": key_fields,
        "field_label_map": field_label_map,
        "fields": fields,
        "low_confidence_fields": field_names,
        "generated_from": {
            "source_kind": str(dataset.get("source_kind") or ""),
            "provider_code": str(dataset.get("provider_code") or ""),
            "dataset_kind": str(dataset.get("dataset_kind") or ""),
            "resource_key": str(dataset.get("resource_key") or ""),
            "has_sample_rows": False,
        },
        "updated_at": _now_iso(),
    }


def _mock_apply_dataset_semantic_profile(
    auth_token: str,
    dataset_id: str,
    semantic_profile: dict[str, Any],
) -> dict[str, Any]:
    user_key = _auth_user_key(auth_token)
    dataset_map, _ = _mock_ensure_data_source_context(user_key)
    target: dict[str, Any] | None = None
    for rows in dataset_map.values():
        if dataset_id in rows:
            target = rows[dataset_id]
            break
    if not target:
        return {"success": False, "mode": "mock", "error": "not_found", "message": "数据集不存在"}

    meta = dict(target.get("meta") or {})
    meta["semantic_profile"] = semantic_profile
    target["meta"] = meta
    target["business_name"] = str(semantic_profile.get("business_name") or target.get("dataset_name") or "")
    target["business_description"] = str(semantic_profile.get("business_description") or "")
    target["key_fields"] = [item for item in semantic_profile.get("key_fields") or [] if str(item or "").strip()]
    target["field_label_map"] = dict(semantic_profile.get("field_label_map") or {})
    target["semantic_fields"] = [item for item in semantic_profile.get("fields") or [] if isinstance(item, dict)]
    target["low_confidence_fields"] = [
        item for item in semantic_profile.get("low_confidence_fields") or [] if str(item or "").strip()
    ]
    target["semantic_status"] = str(semantic_profile.get("status") or "manual_updated")
    target["semantic_updated_at"] = str(semantic_profile.get("updated_at") or _now_iso())
    target["updated_at"] = _now_iso()
    return {
        "success": True,
        "mode": "mock",
        "dataset": target,
        "message": "数据集语义层已更新",
    }


def _mock_update_dataset_publish_status(
    auth_token: str,
    *,
    dataset_id: str = "",
    source_id: str = "",
    dataset_code: str = "",
    resource_key: str = "",
    publish_status: str,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    result = _mock_get_data_source_dataset(
        auth_token,
        dataset_id=dataset_id,
        source_id=source_id,
        dataset_code=dataset_code,
        resource_key=resource_key,
    )
    if not result.get("success"):
        return result
    target = result.get("dataset")
    if not isinstance(target, dict):
        return {"success": False, "mode": "mock", "error": "not_found", "message": "数据集不存在"}

    patch = dict(payload or {})
    target["publish_status"] = publish_status
    for key in (
        "schema_name",
        "object_name",
        "object_type",
        "business_domain",
        "business_object_type",
        "grain",
        "search_text",
        "last_used_at",
    ):
        if key in patch and patch.get(key) is not None:
            target[key] = patch.get(key)
    if patch.get("usage_count") is not None:
        try:
            target["usage_count"] = max(0, int(patch.get("usage_count") or 0))
        except Exception:
            target["usage_count"] = 0
    meta = dict(target.get("meta") or {})
    catalog_profile = dict(meta.get("catalog_profile") or {})
    catalog_profile.update(
        {
            "publish_status": publish_status,
            "schema_name": str(target.get("schema_name") or ""),
            "object_name": str(target.get("object_name") or ""),
            "object_type": str(target.get("object_type") or ""),
            "business_domain": str(target.get("business_domain") or ""),
            "business_object_type": str(target.get("business_object_type") or ""),
            "grain": str(target.get("grain") or ""),
            "usage_count": int(target.get("usage_count") or 0),
            "last_used_at": str(target.get("last_used_at") or ""),
            "search_text": str(target.get("search_text") or ""),
            "updated_at": _now_iso(),
        }
    )
    meta["catalog_profile"] = catalog_profile
    target["meta"] = meta
    target["updated_at"] = _now_iso()
    message = "数据集已发布" if publish_status == "published" else "数据集已取消发布"
    return {"success": True, "mode": "mock", "dataset": target, "message": message}


def _mock_list_dataset_candidates(
    auth_token: str,
    *,
    binding_scope: str = "scheme",
    scene_type: str = "recon",
    role_code: str = "",
    keyword: str = "",
    filters: dict[str, Any] | None = None,
    page: int = 1,
    page_size: int = 30,
) -> dict[str, Any]:
    listing = _mock_list_data_source_datasets(
        auth_token,
        source_id=str((filters or {}).get("source_id") or ""),
        status=str((filters or {}).get("status") or ""),
        include_deleted=False,
        keyword=keyword,
        schema_name=str((filters or {}).get("schema_name") or ""),
        object_type=str((filters or {}).get("object_type") or ""),
        publish_status="published",
        business_object_type=str((filters or {}).get("business_object_type") or ""),
        only_published=True,
        page=1,
        page_size=2000,
        sort_by="-updated_at",
        include_heavy=True,
    )
    if not listing.get("success"):
        return listing
    rows = [item for item in listing.get("datasets") or [] if isinstance(item, dict)]
    required_fields = [item for item in (filters or {}).get("required_fields") or [] if isinstance(item, str)]
    candidates: list[dict[str, Any]] = []
    for row in rows:
        if str(row.get("status") or "").lower() != "active":
            continue
        if not bool(row.get("enabled", True)):
            continue
        score = 45.0 + 20.0
        reasons = ["已发布", "可用状态"]
        if required_fields:
            schema_fields = {
                str(item).lower()
                for item in (row.get("schema_summary", {}).get("fields") or [])
                if str(item).strip()
            }
            expected = {item.lower() for item in required_fields}
            covered = len([item for item in expected if item in schema_fields])
            coverage = covered / max(1, len(expected))
            score += coverage * 15.0
            reasons.append(f"字段覆盖率 {int(round(coverage * 100))}%")
        if role_code:
            score += 2.0
        candidates.append(
            {
                **row,
                "score": round(score, 2),
                "reason": "；".join(reasons[:4]),
            }
        )
    candidates.sort(
        key=lambda item: (
            float(item.get("score") or 0.0),
            int(item.get("usage_count") or 0),
            str(item.get("updated_at") or ""),
        ),
        reverse=True,
    )
    safe_page = max(1, int(page or 1))
    safe_page_size = max(1, min(int(page_size or 30), 200))
    start = (safe_page - 1) * safe_page_size
    end = start + safe_page_size
    paged = candidates[start:end]
    return {
        "success": True,
        "mode": "mock",
        "binding_scope": binding_scope,
        "scene_type": scene_type,
        "role_code": role_code,
        "count": len(paged),
        "total": len(candidates),
        "page": safe_page,
        "page_size": safe_page_size,
        "candidates": paged,
    }


async def data_source_refresh_dataset_semantic_profile(
    auth_token: str,
    *,
    dataset_id: str = "",
    source_id: str = "",
    dataset_code: str = "",
    resource_key: str = "",
    sample_limit: int = 10,
    mode: str = "",
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not dataset_id and not source_id:
        return {"success": False, "error": "dataset_id 或 source_id 至少提供一个"}

    normalized_mode = _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    if normalized_mode == "mock":
        result = _mock_get_data_source_dataset(
            auth_token,
            dataset_id=dataset_id,
            source_id=source_id,
            dataset_code=dataset_code,
            resource_key=resource_key,
        )
        if not result.get("success"):
            return result
        dataset = dict(result.get("dataset") or {})
        semantic_profile = _mock_build_dataset_semantic_profile(dataset)
        semantic_profile["status"] = "generated_basic"
        return _mock_apply_dataset_semantic_profile(auth_token, str(dataset.get("id") or dataset_id), semantic_profile)

    args: dict[str, Any] = {
        "auth_token": auth_token,
        "mode": normalized_mode,
        "sample_limit": max(1, min(sample_limit, 100)),
    }
    if dataset_id:
        args["dataset_id"] = dataset_id
    if source_id:
        args["source_id"] = source_id
    if dataset_code:
        args["dataset_code"] = dataset_code
    if resource_key:
        args["resource_key"] = resource_key
    result = await call_mcp_tool("data_source_refresh_dataset_semantic_profile", args)
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return await data_source_refresh_dataset_semantic_profile(
            auth_token,
            dataset_id=dataset_id,
            source_id=source_id,
            dataset_code=dataset_code,
            resource_key=resource_key,
            sample_limit=sample_limit,
            mode="mock",
        )
    return _attach_mode(result, normalized_mode)


async def data_source_update_dataset_semantic_profile(
    auth_token: str,
    *,
    dataset_id: str = "",
    source_id: str = "",
    dataset_code: str = "",
    resource_key: str = "",
    semantic_profile: dict[str, Any] | None = None,
    business_name: str = "",
    business_description: str = "",
    key_fields: list[str] | None = None,
    field_label_map: dict[str, Any] | None = None,
    fields: list[dict[str, Any]] | None = None,
    status: str = "",
    mode: str = "",
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not dataset_id and not source_id:
        return {"success": False, "error": "dataset_id 或 source_id 至少提供一个"}

    normalized_mode = _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    if normalized_mode == "mock":
        result = _mock_get_data_source_dataset(
            auth_token,
            dataset_id=dataset_id,
            source_id=source_id,
            dataset_code=dataset_code,
            resource_key=resource_key,
        )
        if not result.get("success"):
            return result
        dataset = dict(result.get("dataset") or {})
        next_profile = dict(semantic_profile or dataset.get("meta", {}).get("semantic_profile") or {})
        if not next_profile:
            next_profile = _mock_build_dataset_semantic_profile(dataset)
        if business_name.strip():
            next_profile["business_name"] = business_name.strip()
        if business_description.strip():
            next_profile["business_description"] = business_description.strip()
        if isinstance(key_fields, list):
            next_profile["key_fields"] = [str(item).strip() for item in key_fields if str(item).strip()]
        if isinstance(field_label_map, dict):
            next_profile["field_label_map"] = {
                str(key).strip(): (str(value).strip() or str(key).strip())
                for key, value in field_label_map.items()
                if str(key).strip()
            }
        if isinstance(fields, list):
            next_profile["fields"] = [item for item in fields if isinstance(item, dict)]
        next_profile["status"] = status.strip() or "manual_updated"
        next_profile["updated_at"] = _now_iso()
        return _mock_apply_dataset_semantic_profile(auth_token, str(dataset.get("id") or dataset_id), next_profile)

    args: dict[str, Any] = {
        "auth_token": auth_token,
        "mode": normalized_mode,
    }
    if dataset_id:
        args["dataset_id"] = dataset_id
    if source_id:
        args["source_id"] = source_id
    if dataset_code:
        args["dataset_code"] = dataset_code
    if resource_key:
        args["resource_key"] = resource_key
    if semantic_profile is not None:
        args["semantic_profile"] = semantic_profile
    if business_name.strip():
        args["business_name"] = business_name.strip()
    if business_description.strip():
        args["business_description"] = business_description.strip()
    if isinstance(key_fields, list):
        args["key_fields"] = [str(item).strip() for item in key_fields if str(item).strip()]
    if isinstance(field_label_map, dict):
        args["field_label_map"] = field_label_map
    if isinstance(fields, list):
        args["fields"] = fields
    if status.strip():
        args["status"] = status.strip()

    result = await call_mcp_tool("data_source_update_dataset_semantic_profile", args)
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return await data_source_update_dataset_semantic_profile(
            auth_token,
            dataset_id=dataset_id,
            source_id=source_id,
            dataset_code=dataset_code,
            resource_key=resource_key,
            semantic_profile=semantic_profile,
            business_name=business_name,
            business_description=business_description,
            key_fields=key_fields,
            field_label_map=field_label_map,
            fields=fields,
            status=status,
            mode="mock",
        )
    return _attach_mode(result, normalized_mode)


async def data_source_publish_dataset(
    auth_token: str,
    *,
    dataset_id: str = "",
    source_id: str = "",
    dataset_code: str = "",
    resource_key: str = "",
    payload: dict[str, Any] | None = None,
    mode: str = "",
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not dataset_id and not source_id:
        return {"success": False, "error": "dataset_id 或 source_id 至少提供一个"}
    normalized_mode = _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    if normalized_mode == "mock":
        return _mock_update_dataset_publish_status(
            auth_token,
            dataset_id=dataset_id,
            source_id=source_id,
            dataset_code=dataset_code,
            resource_key=resource_key,
            publish_status="published",
            payload=payload,
        )
    args: dict[str, Any] = {"auth_token": auth_token, "mode": normalized_mode}
    if dataset_id:
        args["dataset_id"] = dataset_id
    if source_id:
        args["source_id"] = source_id
    if dataset_code:
        args["dataset_code"] = dataset_code
    if resource_key:
        args["resource_key"] = resource_key
    if isinstance(payload, dict) and payload:
        args.update(payload)
    result = await call_mcp_tool("data_source_publish_dataset", args)
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return _mock_update_dataset_publish_status(
            auth_token,
            dataset_id=dataset_id,
            source_id=source_id,
            dataset_code=dataset_code,
            resource_key=resource_key,
            publish_status="published",
            payload=payload,
        )
    if not result.get("success"):
        logger.warning(
            "data_source_publish_dataset failed: source_id=%s dataset_id=%s dataset_code=%s resource_key=%s error=%s message=%s",
            source_id,
            dataset_id,
            dataset_code,
            resource_key,
            result.get("error"),
            result.get("message"),
        )
    return _attach_mode(result, normalized_mode)


async def data_source_unpublish_dataset(
    auth_token: str,
    *,
    dataset_id: str = "",
    source_id: str = "",
    dataset_code: str = "",
    resource_key: str = "",
    payload: dict[str, Any] | None = None,
    mode: str = "",
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not dataset_id and not source_id:
        return {"success": False, "error": "dataset_id 或 source_id 至少提供一个"}
    normalized_mode = _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    if normalized_mode == "mock":
        return _mock_update_dataset_publish_status(
            auth_token,
            dataset_id=dataset_id,
            source_id=source_id,
            dataset_code=dataset_code,
            resource_key=resource_key,
            publish_status="unpublished",
            payload=payload,
        )
    args: dict[str, Any] = {"auth_token": auth_token, "mode": normalized_mode}
    if dataset_id:
        args["dataset_id"] = dataset_id
    if source_id:
        args["source_id"] = source_id
    if dataset_code:
        args["dataset_code"] = dataset_code
    if resource_key:
        args["resource_key"] = resource_key
    if isinstance(payload, dict) and payload:
        args.update(payload)
    result = await call_mcp_tool("data_source_unpublish_dataset", args)
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return _mock_update_dataset_publish_status(
            auth_token,
            dataset_id=dataset_id,
            source_id=source_id,
            dataset_code=dataset_code,
            resource_key=resource_key,
            publish_status="unpublished",
            payload=payload,
        )
    if not result.get("success"):
        logger.warning(
            "data_source_unpublish_dataset failed: source_id=%s dataset_id=%s dataset_code=%s resource_key=%s error=%s message=%s",
            source_id,
            dataset_id,
            dataset_code,
            resource_key,
            result.get("error"),
            result.get("message"),
        )
    return _attach_mode(result, normalized_mode)


async def data_source_list_dataset_candidates(
    auth_token: str,
    *,
    binding_scope: str = "scheme",
    scene_type: str = "recon",
    role_code: str = "",
    keyword: str = "",
    filters: dict[str, Any] | None = None,
    page: int = 1,
    page_size: int = 30,
    mode: str = "",
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    normalized_mode = _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    if normalized_mode == "mock":
        return _mock_list_dataset_candidates(
            auth_token,
            binding_scope=binding_scope,
            scene_type=scene_type,
            role_code=role_code,
            keyword=keyword,
            filters=filters,
            page=page,
            page_size=page_size,
        )
    args: dict[str, Any] = {
        "auth_token": auth_token,
        "binding_scope": binding_scope,
        "scene_type": scene_type,
        "role_code": role_code,
        "keyword": keyword,
        "filters": dict(filters or {}),
        "page": max(1, int(page or 1)),
        "page_size": max(1, min(int(page_size or 30), 200)),
        "mode": normalized_mode,
    }
    result = await call_mcp_tool("data_source_list_dataset_candidates", args)
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return _mock_list_dataset_candidates(
            auth_token,
            binding_scope=binding_scope,
            scene_type=scene_type,
            role_code=role_code,
            keyword=keyword,
            filters=filters,
            page=page,
            page_size=page_size,
        )
    return _attach_mode(result, normalized_mode)


async def data_source_import_openapi(
    auth_token: str,
    source_id: str,
    *,
    openapi_url: str = "",
    openapi_spec: Any = None,
    persist: bool = True,
    mode: str = "",
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not source_id:
        return {"success": False, "error": "source_id 不能为空"}
    if not openapi_url and openapi_spec is None:
        return {"success": False, "error": "请提供 OpenAPI 文档地址或文档内容"}

    normalized_mode = _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    if normalized_mode == "mock":
        return _mock_discover_data_source_datasets(
            auth_token,
            source_id,
            persist=persist,
            discover_mode="openapi",
            openapi_url=openapi_url,
            openapi_spec=openapi_spec,
        )

    args: dict[str, Any] = {
        "auth_token": auth_token,
        "source_id": source_id,
        "persist": bool(persist),
        "mode": normalized_mode,
    }
    if openapi_url:
        args["openapi_url"] = openapi_url
    if openapi_spec is not None:
        args["openapi_spec"] = openapi_spec
    result = await call_mcp_tool("data_source_import_openapi", args)
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return _mock_discover_data_source_datasets(
            auth_token,
            source_id,
            persist=persist,
            discover_mode="openapi",
            openapi_url=openapi_url,
            openapi_spec=openapi_spec,
        )
    return _attach_mode(result, normalized_mode)


async def data_source_list_events(
    auth_token: str,
    *,
    source_id: str = "",
    sync_job_id: str = "",
    event_level: str = "",
    limit: int = 200,
    mode: str = "",
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}

    normalized_mode = _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    if normalized_mode == "mock":
        return _mock_list_data_source_events(
            auth_token,
            source_id=source_id,
            sync_job_id=sync_job_id,
            event_level=event_level,
            limit=limit,
        )

    args: dict[str, Any] = {
        "auth_token": auth_token,
        "limit": max(1, min(limit, 1000)),
        "mode": normalized_mode,
    }
    if source_id:
        args["source_id"] = source_id
    if sync_job_id:
        args["sync_job_id"] = sync_job_id
    if event_level:
        args["event_level"] = event_level
    result = await call_mcp_tool("data_source_list_events", args)
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return _mock_list_data_source_events(
            auth_token,
            source_id=source_id,
            sync_job_id=sync_job_id,
            event_level=event_level,
            limit=limit,
        )
    return _attach_mode(result, normalized_mode)


async def data_source_preflight_rule_binding(
    auth_token: str,
    *,
    binding_scope: str,
    binding_code: str,
    stale_after_minutes: int = 24 * 60,
    mode: str = "",
) -> dict[str, Any]:
    if not auth_token:
        return {"success": False, "error": "未提供认证 token，请先登录"}
    if not binding_scope:
        return {"success": False, "error": "binding_scope 不能为空"}
    if not binding_code:
        return {"success": False, "error": "binding_code 不能为空"}

    normalized_mode = _normalize_mode(mode, default_mode=_DATA_SOURCE_CONNECTION_MODE)
    if normalized_mode == "mock":
        return _mock_preflight_rule_binding(
            auth_token,
            binding_scope=binding_scope,
            binding_code=binding_code,
            stale_after_minutes=stale_after_minutes,
        )

    args: dict[str, Any] = {
        "auth_token": auth_token,
        "binding_scope": binding_scope,
        "binding_code": binding_code,
        "stale_after_minutes": max(1, min(stale_after_minutes, 30 * 24 * 60)),
        "mode": normalized_mode,
    }
    result = await call_mcp_tool("data_source_preflight_rule_binding", args)
    if not result.get("success") and _is_unknown_tool_error(result.get("error")):
        return {
            "success": False,
            "mode": normalized_mode,
            "error": "任务前检查能力暂不可用，请联系管理员检查数据连接服务",
        }
    return _attach_mode(result, normalized_mode)


async def recon_queue_enqueue(
    company_id: str,
    run_plan_code: str,
    biz_date: str = "",
    trigger_mode: str = "schedule",
    run_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return await call_mcp_tool("recon_queue_enqueue", {
        "company_id": company_id,
        "run_plan_code": run_plan_code,
        "biz_date": biz_date,
        "trigger_mode": trigger_mode,
        "run_context": run_context or {},
    })


async def recon_queue_dequeue(worker_token: str) -> dict[str, Any]:
    return await call_mcp_tool("recon_queue_dequeue", {"worker_token": worker_token})


async def recon_queue_complete(worker_token: str, job_id: str) -> dict[str, Any]:
    return await call_mcp_tool("recon_queue_complete", {"worker_token": worker_token, "job_id": job_id})


async def recon_queue_fail(worker_token: str, job_id: str, error: str = "") -> dict[str, Any]:
    return await call_mcp_tool("recon_queue_fail", {"worker_token": worker_token, "job_id": job_id, "error": error})


async def recon_queue_reclaim_stale(worker_token: str, timeout_minutes: int = 15) -> dict[str, Any]:
    return await call_mcp_tool("recon_queue_reclaim_stale", {
        "worker_token": worker_token,
        "timeout_minutes": timeout_minutes,
    })


async def recon_queue_waiting_data(worker_token: str, job_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    return await call_mcp_tool("recon_queue_waiting_data", {"worker_token": worker_token, "job_id": job_id, **payload})


async def recon_queue_requeue_ready_waiting(worker_token: str) -> dict[str, Any]:
    return await call_mcp_tool("recon_queue_requeue_ready_waiting", {"worker_token": worker_token})


async def recon_queue_fail_expired_waiting(worker_token: str) -> dict[str, Any]:
    return await call_mcp_tool("recon_queue_fail_expired_waiting", {"worker_token": worker_token})


async def recon_queue_find_active(
    company_id: str,
    trigger_mode: str,
    target_run_id: str,
) -> dict[str, Any]:
    """查 queued/running 中 trigger_mode+target_run_id 匹配的 job，用于入队前去重。"""
    return await call_mcp_tool("recon_queue_find_active", {
        "company_id": company_id,
        "trigger_mode": trigger_mode,
        "target_run_id": target_run_id,
    })


async def recon_runs_pending_redigestion(
    company_id: str,
    since_date: str,
) -> dict[str, Any]:
    """列出 since_date 起待回填消化的 run(success + open 异常 + 有 plan_code)。"""
    return await call_mcp_tool("recon_runs_pending_redigestion", {
        "company_id": company_id,
        "since_date": since_date,
    })


async def alipay_auth_invite_describe(token: str) -> dict[str, Any]:
    return await call_mcp_tool("alipay_auth_invite_describe", {"token": token})


async def alipay_auth_invite_continue(token: str) -> dict[str, Any]:
    return await call_mcp_tool("alipay_auth_invite_continue", {"token": token})


async def browser_handoff_session_describe(token: str) -> dict[str, Any]:
    return await call_mcp_tool("browser_handoff_session_describe", {"token": token})


async def browser_handoff_session_control_open(
    token: str,
    controller_id: str,
    agent_online: bool,
) -> dict[str, Any]:
    return await call_mcp_tool(
        "browser_handoff_session_control_open",
        {
            "token": token,
            "controller_id": controller_id,
            "agent_online": agent_online,
        },
    )


async def browser_handoff_session_event(payload: dict[str, Any]) -> dict[str, Any]:
    return await call_mcp_tool("browser_handoff_session_event", payload)


async def browser_handoff_session_expire(payload: dict[str, Any]) -> dict[str, Any]:
    return await call_mcp_tool("browser_handoff_session_expire", payload)


async def browser_authoring_session_create(
    auth_token: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    return await call_mcp_tool(
        "browser_template_authoring_session_create",
        {"auth_token": auth_token, **payload},
    )


async def browser_authoring_session_get(
    auth_token: str,
    session_id: str,
) -> dict[str, Any]:
    return await call_mcp_tool(
        "browser_template_authoring_session_get",
        {"auth_token": auth_token, "session_id": session_id},
    )


async def browser_authoring_session_update(
    auth_token: str,
    session_id: str,
    patch: dict[str, Any],
    *,
    expected_statuses: list[str] | None = None,
    expected_draft_revision: int | None = None,
    expected_instruction_revision: int | None = None,
    increment_instruction_revision: bool = False,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "auth_token": auth_token,
        "session_id": session_id,
        "patch": patch,
    }
    if expected_statuses is not None:
        payload["expected_statuses"] = expected_statuses
    if expected_draft_revision is not None:
        payload["expected_draft_revision"] = expected_draft_revision
    if expected_instruction_revision is not None:
        payload["expected_instruction_revision"] = expected_instruction_revision
    if increment_instruction_revision:
        payload["increment_instruction_revision"] = True
    return await call_mcp_tool(
        "browser_template_authoring_session_update",
        payload,
    )


async def browser_authoring_result_candidate_record(
    auth_token: str,
    session_id: str,
    *,
    browser_agent_id: str,
    instruction_revision: int,
    delivery_id: str,
    summary: dict[str, Any],
) -> dict[str, Any]:
    return await call_mcp_tool(
        "browser_template_authoring_result_candidate_record",
        {
            "auth_token": auth_token,
            "session_id": session_id,
            "browser_agent_id": browser_agent_id,
            "instruction_revision": instruction_revision,
            "delivery_id": delivery_id,
            "summary": summary,
        },
    )


async def browser_authoring_recoverable_list(
    auth_token: str,
    browser_agent_id: str,
) -> dict[str, Any]:
    return await call_mcp_tool(
        "browser_template_authoring_recoverable_list",
        {"auth_token": auth_token, "browser_agent_id": browser_agent_id},
    )


async def browser_authoring_event_append(
    auth_token: str,
    session_id: str,
    event_type: str,
    actor: str,
    summary: dict[str, Any],
) -> dict[str, Any]:
    return await call_mcp_tool(
        "browser_template_authoring_event_append",
        {
            "auth_token": auth_token,
            "session_id": session_id,
            "event_type": event_type,
            "actor": actor,
            "summary": summary,
        },
    )


async def browser_authoring_session_cancel(
    auth_token: str,
    session_id: str,
) -> dict[str, Any]:
    return await call_mcp_tool(
        "browser_template_authoring_session_cancel",
        {"auth_token": auth_token, "session_id": session_id},
    )


async def browser_authoring_trace_append(
    auth_token: str, session_id: str, trace: dict[str, Any]
) -> dict[str, Any]:
    return await call_mcp_tool(
        "browser_template_authoring_trace_append",
        {"auth_token": auth_token, "session_id": session_id, "trace": trace},
    )


async def browser_authoring_trace_list(auth_token: str, session_id: str) -> dict[str, Any]:
    return await call_mcp_tool(
        "browser_template_authoring_trace_list",
        {"auth_token": auth_token, "session_id": session_id},
    )


async def browser_authoring_result_confirm(
    auth_token: str, session_id: str, result_contract: dict[str, Any]
) -> dict[str, Any]:
    return await call_mcp_tool(
        "browser_template_authoring_result_confirm",
        {"auth_token": auth_token, "session_id": session_id, "result_contract": result_contract},
    )


async def browser_authoring_draft_compile(auth_token: str, session_id: str) -> dict[str, Any]:
    return await call_mcp_tool(
        "browser_template_authoring_draft_compile",
        {"auth_token": auth_token, "session_id": session_id},
    )


async def browser_authoring_draft_get(auth_token: str, session_id: str) -> dict[str, Any]:
    return await call_mcp_tool("browser_template_authoring_draft_get", {"auth_token": auth_token, "session_id": session_id})


async def browser_authoring_validation_record(auth_token: str, session_id: str, validation: dict[str, Any]) -> dict[str, Any]:
    return await call_mcp_tool("browser_template_authoring_validation_record", {"auth_token": auth_token, "session_id": session_id, "validation": validation})


async def browser_authoring_validation_list(auth_token: str, session_id: str) -> dict[str, Any]:
    return await call_mcp_tool("browser_template_authoring_validation_list", {"auth_token": auth_token, "session_id": session_id})


async def browser_authoring_publish(auth_token: str, session_id: str) -> dict[str, Any]:
    return await call_mcp_tool("browser_template_authoring_publish", {"auth_token": auth_token, "session_id": session_id})


async def browser_template_lifecycle_get(auth_token: str, template_key: str) -> dict[str, Any]:
    return await call_mcp_tool("browser_template_lifecycle_get", {"auth_token": auth_token, "template_key": template_key})


async def browser_template_lifecycle_rollback(auth_token: str, batch_id: str) -> dict[str, Any]:
    return await call_mcp_tool("browser_template_lifecycle_rollback", {"auth_token": auth_token, "batch_id": batch_id})
