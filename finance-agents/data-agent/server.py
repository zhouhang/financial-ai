"""FastAPI 服务器 — 暴露 WebSocket /chat、POST /upload、GET /stream 接口。"""

from __future__ import annotations

# 必须在 langchain/langgraph 导入之前加载 .env，否则 LangSmith 会缓存未设置的环境变量，追踪失效
from contextlib import AsyncExitStack
from pathlib import Path
import re
from dotenv import load_dotenv

ROOT_ENV_PATH = Path(__file__).resolve().parents[2] / ".env"

load_dotenv(ROOT_ENV_PATH)

import json
import logging
import uuid
import asyncio
from datetime import datetime
from typing import Any, Optional

from fastapi import (
    Body,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.types import Command
from pydantic import BaseModel
from psycopg import connect, sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from config import (
    HOST,
    PORT,
    BROWSER_AGENT_WS_MAX_SIZE,
    MAX_FILE_SIZE,
    LANGGRAPH_CHECKPOINT_DATABASE_URL,
    LANGGRAPH_CHECKPOINT_SCHEMA,
    BROWSER_COLLECTION_ALERTS_ENABLED,
    BROWSER_COLLECTION_ALERT_POLL_SECONDS,
)
from graphs.main_graph import create_app
from utils.db import ensure_tables
from tools.mcp_client import (
    auth_login as mcp_auth_login,
    auth_me as mcp_auth_me,
    auth_register as mcp_auth_register,
    list_company as mcp_list_company,
    list_departments as mcp_list_departments,
    create_conversation as mcp_create_conversation,
    save_message as mcp_save_message,
    list_conversations as mcp_list_conversations,
    get_conversation as mcp_get_conversation,
    delete_conversation as mcp_delete_conversation,
    data_source_preflight_rule_binding,
    call_mcp_tool,
)

mcp_call_tool = call_mcp_tool

# 导入 proc 路由
from graphs.proc.api import router as proc_router
from graphs.rule_generation.api import router as rule_generation_router
from graphs.recon.api import router as recon_router
from graphs.recon.auto_run_api import router as recon_auto_router
from graphs.recon.scheme_design.api import router as recon_scheme_design_router
from graphs.platform.api import router as platform_router
from graphs.data_source.api import router as data_source_router
from graphs.collaboration.api import router as collaboration_router
from graphs.browser_authoring.api import router as browser_authoring_router
from services.browser_alerts import send_pending_browser_alerts
from services.browser_agent_gateway import (
    BrowserAgentConnection,
    handle_domain_message,
    verify_system_token,
)
from services import browser_handoff_gateway
from services import browser_authoring_gateway
from services.browser_model_proxy import router as browser_model_proxy_router

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(name)s %(levelname)s %(message)s",
)
logger = logging.getLogger(__name__)

_SCHEMA_NAME_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


TRACKED_NODE_NAMES = {
    "get_rule_node",
    "check_file_node",
    "proc_task_execute_node",
    "result_node",
    "recon_task_execution_node",
    "recon_result_node",
}

NO_STREAM_NODES = {
    "file_analysis",
    "field_mapping",
    "rule_config",
    "validation_preview",
    "edit_field_mapping",
    "edit_rule_config",
    "result_analysis",
}

_STATE_UPDATE_NODE = "__start__"


def _should_track_node_status(node_name: str) -> bool:
    return node_name in TRACKED_NODE_NAMES


def _get_langgraph_app():
    if langgraph_app is None:
        raise RuntimeError("LangGraph app 尚未初始化")
    return langgraph_app


def _get_checkpoint_conn_string() -> str:
    """构造带 search_path 的 checkpoint 连接串。"""
    if not LANGGRAPH_CHECKPOINT_SCHEMA:
        return LANGGRAPH_CHECKPOINT_DATABASE_URL

    return make_conninfo(
        LANGGRAPH_CHECKPOINT_DATABASE_URL,
        options=f"-csearch_path={LANGGRAPH_CHECKPOINT_SCHEMA}",
    )


def _ensure_checkpoint_schema() -> None:
    """确保 LangGraph checkpoint 使用独立 schema。"""
    if not LANGGRAPH_CHECKPOINT_SCHEMA:
        return

    if not _SCHEMA_NAME_PATTERN.fullmatch(LANGGRAPH_CHECKPOINT_SCHEMA):
        raise ValueError(f"非法的 LANGGRAPH_CHECKPOINT_SCHEMA: {LANGGRAPH_CHECKPOINT_SCHEMA}")

    with connect(LANGGRAPH_CHECKPOINT_DATABASE_URL, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(
                    sql.Identifier(LANGGRAPH_CHECKPOINT_SCHEMA)
                )
            )


async def _resolve_task_kind(config: dict[str, Any], explicit_task_code: str) -> str:
    if explicit_task_code in {"proc", "recon"}:
        return explicit_task_code

    try:
        snapshot = await _get_langgraph_app().aget_state(config)
    except Exception:
        return ""

    selected_task_code = snapshot.values.get("selected_task_code", "")
    return selected_task_code if selected_task_code in {"proc", "recon"} else ""


def _build_running_node_label(node_name: str, task_kind: str) -> str:
    labels = {
        ("proc", "get_rule_node"): "读取整理规则",
        ("proc", "check_file_node"): "校验整理文件",
        ("proc", "proc_task_execute_node"): "执行数据整理",
        ("proc", "result_node"): "生成整理结果",
        ("recon", "get_rule_node"): "读取对账规则",
        ("recon", "check_file_node"): "校验对账文件",
        ("recon", "recon_task_execution_node"): "执行数据对账",
        ("recon", "recon_result_node"): "生成对账结果",
    }
    return labels.get((task_kind, node_name), node_name)


def _build_running_node_detail(node_name: str, task_kind: str) -> str:
    details = {
        ("proc", "get_rule_node"): "请稍候，正在读取并整理当前规则配置。",
        ("proc", "check_file_node"): "请稍候，正在检查文件格式、数量和表头。",
        ("proc", "proc_task_execute_node"): "请稍候，正在按规则执行整理任务。",
        ("proc", "result_node"): "请稍候，正在汇总整理结果。",
        ("recon", "get_rule_node"): "请稍候，正在读取并整理当前对账规则。",
        ("recon", "check_file_node"): "请稍候，正在检查对账文件格式与匹配关系。",
        ("recon", "recon_task_execution_node"): "请稍候，正在执行对账计算与差异分析。",
        ("recon", "recon_result_node"): "请稍候，正在生成对账结果报告。",
    }
    return details.get((task_kind, node_name), "请稍候，正在处理您的请求。")


def _build_legacy_reconciliation_state_reset() -> dict[str, Any]:
    """Legacy reconciliation state has been removed."""
    return {}


def _format_exception_message(exc: Exception) -> str:
    """为前端返回稳定的错误文案，避免空字符串异常。"""
    detail = str(exc).strip()
    if detail:
        return detail
    return f"{exc.__class__.__name__}: 未提供详细错误信息"


def _sanitize_preflight_backend_error(detail: str) -> str:
    text = str(detail or "").strip()
    if not text:
        return "任务前检查暂时不可用，请稍后重试"
    lowered = text.lower()
    if any(token in lowered for token in ("unknown tool", "未知的工具", "no such tool")):
        return "任务前检查能力暂不可用，请联系管理员检查数据连接服务"
    if any(token in lowered for token in ("timeout", "超时")):
        return "任务前检查超时，请稍后重试"
    if any(token in lowered for token in ("traceback", "jsonrpc", "runtimeerror", "exception", "stack")):
        return "任务前检查失败，请稍后重试或联系管理员"
    if len(text) > 180:
        return "任务前检查失败，请稍后重试或联系管理员"
    return text


def _build_preflight_issue_message(result: dict[str, Any]) -> str:
    preflight = result.get("preflight") if isinstance(result.get("preflight"), dict) else {}
    issues = [item for item in (preflight.get("issues") or []) if isinstance(item, dict)]
    if not issues:
        return "规则绑定的数据源或数据集暂不可用，请先检查数据连接配置"

    blocking = [item for item in issues if str(item.get("level") or "").lower() == "error"]
    focus = blocking[0] if blocking else issues[0]
    code = str(focus.get("code") or "").strip().lower()
    issue_message = str(focus.get("message") or "").strip()
    source_name = str(focus.get("source_name") or focus.get("source_id") or "").strip()
    dataset_name = str(focus.get("dataset_name") or focus.get("resource_key") or "").strip()

    if code == "source_missing":
        main = "当前规则未绑定数据源，请先在数据连接中完成规则绑定"
    elif code == "dataset_missing":
        target = dataset_name or "所需数据集"
        main = f"规则依赖的数据集“{target}”未配置，请先补齐数据集"
    elif code == "source_disabled":
        target = source_name or "数据源"
        main = f"数据源“{target}”未启用或状态异常，请先修复后重试"
    elif code == "source_unhealthy":
        target = source_name or "数据源"
        if "auth_expired" in issue_message:
            main = f"数据源“{target}”授权已过期，请先重新授权"
        else:
            main = f"数据源“{target}”健康状态异常，请先修复后重试"
    elif code == "dataset_disabled":
        target = dataset_name or "数据集"
        main = f"数据集“{target}”未启用，请先启用后重试"
    elif code == "dataset_unhealthy":
        target = dataset_name or "数据集"
        if "auth_expired" in issue_message:
            main = f"数据集“{target}”授权已失效，请先重新授权"
        else:
            main = f"数据集“{target}”健康状态异常，请先修复后重试"
    elif code == "dataset_stale":
        target = dataset_name or "数据集"
        main = f"数据集“{target}”最近采集记录已过旧，请先执行同步后重试"
    elif code == "dataset_sync_time_invalid":
        target = dataset_name or "数据集"
        main = f"数据集“{target}”最近采集时间异常，请先执行同步后重试"
    else:
        main = issue_message or "规则绑定的数据源或数据集暂不可用，请先检查后重试"

    extra_count = max(0, len(blocking or issues) - 1)
    if extra_count > 0:
        main = f"{main}（另有 {extra_count} 项问题待处理）"
    return main


async def _resolve_preflight_binding(
    config: dict[str, Any],
    explicit_task_code: str,
    explicit_rule_code: str,
) -> tuple[str, str]:
    task_kind = explicit_task_code if explicit_task_code in {"proc", "recon"} else ""
    rule_code = str(explicit_rule_code or "").strip()
    if task_kind and rule_code:
        return task_kind, rule_code

    try:
        snapshot = await _get_langgraph_app().aget_state(config)
    except Exception:
        return task_kind, rule_code

    values = snapshot.values if snapshot else {}
    if not task_kind:
        selected_task_code = str(values.get("selected_task_code") or "").strip()
        if selected_task_code in {"proc", "recon"}:
            task_kind = selected_task_code
    if not rule_code:
        rule_code = str(values.get("selected_rule_code") or "").strip()
    return task_kind, rule_code


async def _maybe_run_rule_binding_preflight(
    *,
    auth_token: str,
    config: dict[str, Any],
    explicit_task_code: str,
    explicit_rule_code: str,
) -> str | None:
    if not auth_token:
        return None

    task_kind, rule_code = await _resolve_preflight_binding(
        config,
        explicit_task_code=explicit_task_code,
        explicit_rule_code=explicit_rule_code,
    )
    if task_kind not in {"proc", "recon"} or not rule_code:
        return None

    try:
        result = await data_source_preflight_rule_binding(
            auth_token,
            binding_scope=task_kind,
            binding_code=rule_code,
        )
    except Exception as exc:
        return _sanitize_preflight_backend_error(str(exc))

    if not result.get("success"):
        return _sanitize_preflight_backend_error(str(result.get("error") or ""))
    if not bool(result.get("ready")):
        return _build_preflight_issue_message(result)
    return None

# ── FastAPI app ───────────────────────────────────────────────────────────────

app = FastAPI(title="Financial Data Agent", version="0.1.0")

# 注册 proc 路由
app.include_router(proc_router)
app.include_router(rule_generation_router)
app.include_router(recon_router)
app.include_router(recon_auto_router)
app.include_router(recon_scheme_design_router)
app.include_router(platform_router)
app.include_router(data_source_router)
app.include_router(collaboration_router)
app.include_router(browser_authoring_router)
app.include_router(browser_model_proxy_router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── LangGraph 实例 ────────────────────────────────────────────────────────────

langgraph_app = None
_checkpoint_stack: AsyncExitStack | None = None
_browser_alert_task = None

# 用于跟踪每个 thread 上传的文件
_thread_files: dict[str, list[dict]] = {}  # 保存文件信息，包含 file_path 和 original_filename
# ⚠️ 修复：跟踪每个 thread 的上一次文件列表（用于检测文件变化）
_thread_files_snapshot: dict[str, list[str]] = {}  # 保存上一次的文件路径列表快照


async def _init_langgraph_app() -> None:
    """初始化 LangGraph 及 Postgres checkpointer。"""
    global langgraph_app, _checkpoint_stack

    if langgraph_app is not None:
        return

    stack = AsyncExitStack()
    try:
        _ensure_checkpoint_schema()
        checkpoint_conn_string = _get_checkpoint_conn_string()
        checkpointer = await stack.enter_async_context(
            AsyncPostgresSaver.from_conn_string(checkpoint_conn_string)
        )
        await checkpointer.setup()
        langgraph_app = create_app(checkpointer)
        _checkpoint_stack = stack
        checkpoint_info = conninfo_to_dict(LANGGRAPH_CHECKPOINT_DATABASE_URL)
        logger.info(
            "LangGraph Postgres checkpointer 已初始化: db=%s schema=%s",
            checkpoint_info.get("dbname", ""),
            LANGGRAPH_CHECKPOINT_SCHEMA or "public",
        )
    except Exception as e:
        await stack.aclose()
        logger.error(f"初始化 LangGraph Postgres checkpointer 失败: {e}")
        raise


async def _close_langgraph_app() -> None:
    """关闭 LangGraph 相关资源。"""
    global langgraph_app, _checkpoint_stack

    if _checkpoint_stack is not None:
        await _checkpoint_stack.aclose()
        _checkpoint_stack = None
    langgraph_app = None


async def _browser_alert_loop() -> None:
    import asyncio

    while True:
        try:
            send_pending_browser_alerts()
        except Exception as exc:
            logger.error("浏览器采集告警巡检失败: %s", exc)
        await asyncio.sleep(max(10.0, float(BROWSER_COLLECTION_ALERT_POLL_SECONDS)))


# ── 启动时初始化 ──────────────────────────────────────────────────────────────

@app.on_event("startup")
async def on_startup():
    global _browser_alert_task
    # 启动时打印 LangSmith 追踪配置（便于排查追踪不生效问题）
    import os
    import asyncio
    tracing = os.getenv("LANGSMITH_TRACING") or os.getenv("LANGCHAIN_TRACING_V2")
    project = os.getenv("LANGSMITH_PROJECT") or os.getenv("LANGCHAIN_PROJECT")
    api_key = os.getenv("LANGSMITH_API_KEY") or os.getenv("LANGCHAIN_API_KEY")
    if tracing and api_key:
        logger.info(f"LangSmith 追踪已启用: project={project or 'default'}")
    else:
        logger.warning(
            "LangSmith 追踪未启用: LANGSMITH_TRACING=%s, LANGSMITH_API_KEY=%s",
            "未设置" if not tracing else "已设置",
            "未设置" if not api_key else "已设置",
        )
    await _init_langgraph_app()
    try:
        ensure_tables()
    except Exception as e:
        logger.warning(f"数据库初始化失败（可稍后重试）: {e}")
    if BROWSER_COLLECTION_ALERTS_ENABLED and _browser_alert_task is None:
        _browser_alert_task = asyncio.create_task(_browser_alert_loop())
        logger.info("浏览器采集最小告警巡检已启动，interval=%ss", BROWSER_COLLECTION_ALERT_POLL_SECONDS)


@app.on_event("shutdown")
async def on_shutdown():
    global _browser_alert_task
    if _browser_alert_task is not None:
        _browser_alert_task.cancel()
        _browser_alert_task = None
    await _close_langgraph_app()


# ── 辅助函数 ──────────────────────────────────────────────────────────────────

def _extract_last_ai_message(messages) -> str | None:
    """从消息列表中提取最后一条 AI 消息。"""
    for m in reversed(messages):
        if isinstance(m, AIMessage):
            return m.content
    return None


async def _get_interrupt_info(config: dict) -> tuple[bool, Any, str | None]:
    """检查图是否处于中断状态。

    Returns:
        (is_interrupted, interrupt_payload, last_ai_content)
    """
    try:
        snapshot = await _get_langgraph_app().aget_state(config)
    except Exception:
        return False, None, None

    if not snapshot or not snapshot.next:
        return False, None, None

    # 图处于中断状态 — 提取 interrupt payload
    payload = None
    if hasattr(snapshot, "tasks"):
        for task in snapshot.tasks:
            if hasattr(task, "interrupts") and task.interrupts:
                payload = task.interrupts[0].value
                break

    last_ai = _extract_last_ai_message(snapshot.values.get("messages", []))
    return True, payload, last_ai


# ══════════════════════════════════════════════════════════════════════════════
# POST /upload — 文件上传
# ══════════════════════════════════════════════════════════════════════════════


class UploadPresignRequest(BaseModel):
    filename: str
    size: int
    content_type: str = ""


class UploadConfirmRequest(BaseModel):
    storage_key: str
    filename: str
    size: int
    content_type: str = ""
    checksum: str = ""
    thread_id: str = "default"


def _extract_bearer_token(headers) -> str:
    authorization = str(headers.get("authorization") or headers.get("Authorization") or "").strip()
    parts = authorization.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return ""
    return parts[1].strip()


def _require_upload_success(result: dict[str, Any], default_error: str) -> dict[str, Any]:
    if not result.get("success"):
        raise HTTPException(400, result.get("error", default_error))
    return result


@app.post("/upload/presign")
async def upload_presign(request: Request, body: UploadPresignRequest):
    auth_token = _extract_bearer_token(request.headers)
    if not auth_token:
        raise HTTPException(401, "缺少 auth_token，请先登录")

    result = await mcp_call_tool(
        "file_upload_presign",
        {
            "auth_token": auth_token,
            "filename": body.filename,
            "size": body.size,
            "content_type": body.content_type,
        },
    )
    return _require_upload_success(result, "获取上传签名失败")


@app.post("/upload/confirm")
async def upload_confirm(request: Request, body: UploadConfirmRequest):
    auth_token = _extract_bearer_token(request.headers)
    if not auth_token:
        raise HTTPException(401, "缺少 auth_token，请先登录")

    payload = {
        "auth_token": auth_token,
        "storage_key": body.storage_key,
        "filename": body.filename,
        "size": body.size,
        "content_type": body.content_type,
        "checksum": body.checksum,
        "thread_id": body.thread_id,
    }
    result = await mcp_call_tool(
        "file_upload_confirm",
        payload,
    )
    normalized = _require_upload_success(result, "确认上传失败").copy()
    normalized["filename"] = (
        normalized.get("filename") or normalized.get("original_filename") or payload["filename"]
    )
    normalized["size"] = normalized.get("size") or normalized.get("size_bytes") or payload["size"]
    return normalized


@app.post("/upload")
async def upload_file(
    file: UploadFile = File(...),
    thread_id: str = Form("default"),
    is_first_file: str = Form("0"),  # 改为 str，通过表单传递 "0" 或 "1"
    auth_token: str = Form(""),  # 登录用户的 auth_token
):
    """上传文件 - 调用 finance-mcp 的 file_upload MCP 工具。

    Args:
        file: 上传的文件
        thread_id: 会话 ID
        is_first_file: 是否是本批上传的第一个文件 ("1"=True, "0"=False)
        auth_token: 登录用户的认证 token
    """
    import base64
    import os
    from tools.mcp_client import call_mcp_tool

    def validate_filename(filename: str) -> bool:
        """验证文件名格式，防止路径遍历攻击"""
        if not filename or len(filename) > 255:
            return False
        if '/' in filename or '\\' in filename or '..' in filename:
            return False
        if any(c in filename for c in ['<', '>', ':', '"', '|', '?', '*', '\0']):
            return False
        return True

    # Validate thread_id to prevent injection attacks
    if not thread_id or not isinstance(thread_id, str) or len(thread_id) > 100:
        raise HTTPException(400, "无效的 thread_id")
    
    # Prevent path traversal in thread_id
    if '..' in thread_id or '/' in thread_id or '\\' in thread_id:
        raise HTTPException(400, "无效的 thread_id")

    if not file.filename:
        raise HTTPException(400, "文件名不能为空")

    # Validate filename to prevent path traversal attacks
    if not validate_filename(file.filename):
        raise HTTPException(400, "非法文件名，可能存在安全风险")

    ext = Path(file.filename).suffix.lower()
    if ext not in {".csv", ".xlsx", ".xls"}:
        raise HTTPException(400, f"不支持的文件类型: {ext}")

    # 读取文件内容
    content = await file.read()
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(413, "文件过大")

    # 转换为 base64
    content_b64 = base64.b64encode(content).decode('utf-8')

    # ⚠️ 修复：正确处理 is_first_file 参数（来自表单的字符串）
    is_first = is_first_file == "1"
    if is_first:
        _thread_files[thread_id] = []
        _thread_files_snapshot[thread_id] = []
        logger.info(f"清空 thread={thread_id} 的历史文件，开始新批次上传")

        # 同时清空 LangGraph state 中的 uploaded_files，确保状态同步
        try:
            config = {"configurable": {"thread_id": thread_id}}
            await _get_langgraph_app().aupdate_state(
                config,
                {
                    "uploaded_files": [],
                    **_build_legacy_reconciliation_state_reset(),
                },
                as_node=_STATE_UPDATE_NODE,
            )
            logger.info(f"已同步清空 state.uploaded_files (thread={thread_id})")
        except Exception as e:
            logger.warning(f"清空 state.uploaded_files 失败: {e}")

    # ⚠️ 如果前端没有传递 token，从 LangGraph state 中获取
    if not auth_token:
        try:
            config = {"configurable": {"thread_id": thread_id}}
            snapshot = await _get_langgraph_app().aget_state(config)
            state_auth_token = snapshot.values.get("auth_token", "")
            if state_auth_token:
                auth_token = state_auth_token
                logger.info(f"从 state 获取 auth_token (thread={thread_id})")
        except Exception as e:
            logger.warning(f"无法从 state 获取 token: {e}")

    if not auth_token:
        raise HTTPException(401, "缺少 auth_token，请先登录")

    # 调用 finance-mcp 的 file_upload MCP 工具
    try:
        mcp_args = {
            "files": [
                {
                    "filename": file.filename,
                    "content": content_b64
                }
            ]
        }
        mcp_args["auth_token"] = auth_token

        result = await call_mcp_tool("file_upload", mcp_args)

        # 🔍 临时调试：打印 MCP 返回的完整结果
        logger.info(f"🔍 [DEBUG] MCP file_upload 返回结果: {result}")

        # 检查上传结果
        if not result.get("success"):
            error_msg = result.get("error", "上传失败")
            if "errors" in result and result["errors"]:
                error_msg = result["errors"][0].get("error", error_msg)
            lowered = str(error_msg).lower()
            if "auth_token" in lowered or "token" in lowered or "登录" in error_msg:
                raise HTTPException(401, error_msg)
            raise HTTPException(500, error_msg)

        # 获取上传的文件信息
        uploaded_files = result.get("uploaded_files", [])
        if not uploaded_files:
            raise HTTPException(500, "上传成功但未返回文件信息")

        file_info = uploaded_files[0]
        file_path = file_info.get("file_path", "")

        # 保存到线程文件映射（包含 file_path 和 original_filename）
        _thread_files.setdefault(thread_id, []).append({
            "file_path": file_path,
            "original_filename": file_info.get("original_filename", file.filename)
        })

        # ⚠️ 修复：更新轻量级快照（只保存文件路径，用于快速比较）
        _thread_files_snapshot[thread_id] = [f.get("file_path", f) if isinstance(f, dict) else f for f in _thread_files[thread_id]]

        current_file_count = len(_thread_files[thread_id])
        logger.info(f"文件已通过 MCP 工具上传: {file_path} (thread={thread_id})")
        logger.info(f"🔍 [DEBUG] 当前 thread={thread_id} 共有 {current_file_count} 个文件: {[f.get('original_filename', 'unknown') for f in _thread_files[thread_id]]}")
        return {
            "file_path": file_path,
            "filename": file.filename,
            "size": len(content)
        }

    except HTTPException:
        raise  # 重新抛出 HTTPException
    except Exception as e:
        logger.error(f"调用 MCP 工具上传文件失败: {e}", exc_info=True)
        raise HTTPException(500, f"文件上传失败: {_format_exception_message(e)}")


# ══════════════════════════════════════════════════════════════════════════════
# WebSocket /chat — 对话
# ══════════════════════════════════════════════════════════════════════════════

@app.websocket("/chat")
async def websocket_chat(ws: WebSocket):
    """WebSocket 对话端点。

    协议：
    - 客户端发送 JSON: {"message": "...", "thread_id": "..."}
    - 服务端返回 JSON: {"type": "message", "content": "..."}
                       {"type": "interrupt", "payload": {...}}
                       {"type": "done"}
    - 当收到 interrupt 时，客户端再次发送:
      {"message": "用户回复", "thread_id": "...", "resume": true}
    """
    await ws.accept()
    logger.info("WebSocket 连接已建立")

    try:
        while True:
            raw = await ws.receive_text()
            logger.info(f"收到 WebSocket 消息: {raw[:200]}")  # 只记录前200个字符
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                logger.error(f"JSON 解析失败: {raw[:100]}")
                await ws.send_json({"type": "error", "content": "无效的 JSON"})
                continue

            user_msg = data.get("message", "")
            thread_id = data.get("thread_id", str(uuid.uuid4()))
            is_resume = data.get("resume", False)
            auth_token = data.get("auth_token", "")
            msg_attachments = data.get("attachments", [])  # 前端随消息发送的附件（含 path）
            conversation_id = data.get("conversation_id", "")  # 会话 ID
            task_code = data.get("employee_code", "")  # 任务类型编码（如 "proc" / "recon"）
            rule_code = data.get("rule_code", "")  # 规则编码（如 "recognition"）
            rule_name = data.get("rule_name", "")  # 规则名称（如 "手工凭证整理"）
            file_rule_code = data.get("file_rule_code", "")  # 文件校验规则编码
            
            logger.info(f"处理消息: user_msg='{user_msg[:50]}...', thread_id={thread_id}, is_resume={is_resume}, has_token={bool(auth_token)}, attachments={len(msg_attachments)}, task_code={task_code}, rule_code={rule_code}, rule_name={rule_name}, file_rule_code={file_rule_code}")

            # ⚠️ 新增：如果消息为空但有token，这是一个认证验证请求（来自WebSocket连接时）
            if not user_msg and not is_resume and auth_token:
                logger.info(f"收到认证验证请求 (token length={len(auth_token)})")
                from tools.mcp_client import auth_me
                try:
                    me_result = await auth_me(auth_token)
                    if me_result.get("success"):
                        try:
                            await _get_langgraph_app().aupdate_state(
                                {"configurable": {"thread_id": thread_id}},
                                {
                                    "auth_token": auth_token,
                                    "current_user": me_result.get("user"),
                                },
                                as_node=_STATE_UPDATE_NODE,
                            )
                        except Exception as state_error:
                            logger.warning(f"认证验证写入 state 失败: {state_error}")
                        logger.info(f"认证验证成功，用户: {me_result.get('user', {}).get('username', 'unknown')}")
                        await ws.send_json({
                            "type": "auth_verify",
                            "success": True,
                            "user": me_result.get("user"),
                        })
                    else:
                        err = str(me_result.get("error", "unknown"))
                        logger.warning(f"认证验证失败: {err}")
                        await ws.send_json({
                            "type": "auth_verify",
                            "success": False,
                            "payload": {
                                "reason": "invalid_token",
                                "message": err,
                            },
                        })
                except Exception as e:
                    logger.error(f"认证验证异常: {str(e)}")
                    await ws.send_json({
                        "type": "auth_verify",
                        "success": False,
                        "payload": {
                            "reason": "service_unavailable",
                            "message": _format_exception_message(e),
                        },
                    })
                continue  # 认证验证完成，不继续处理消息

            config = {"configurable": {"thread_id": thread_id}}
            file_infos = _thread_files.get(thread_id, [])
            logger.info(f"🔍 [DEBUG] thread_id={thread_id}, _thread_files keys={list(_thread_files.keys())}, file_infos={len(file_infos)} files")
            # 前端附件字段是 path；兼容 file_path/path 两种键，且优先使用本次附件覆盖缓存
            if msg_attachments:
                attachment_files = [
                    {
                        "file_path": a.get("file_path") or a.get("path", ""),
                        "original_filename": a.get("original_filename", a.get("name", "")),
                    }
                    for a in msg_attachments
                    if (a.get("file_path") or a.get("path"))
                ]
                if attachment_files:
                    cached_paths = [f.get("file_path", f) if isinstance(f, dict) else f for f in file_infos]
                    incoming_paths = [f.get("file_path", "") for f in attachment_files]
                    if set(cached_paths) != set(incoming_paths):
                        logger.info(
                            f"检测到附件文件与缓存不一致，使用附件覆盖缓存 (thread={thread_id}): cached={len(cached_paths)}, incoming={len(incoming_paths)}"
                        )
                    file_infos = attachment_files
                    _thread_files[thread_id] = attachment_files
                    _thread_files_snapshot[thread_id] = incoming_paths
                    logger.info(f"使用消息附带的 {len(file_infos)} 个文件 (thread={thread_id})")
            # 提取文件路径列表（兼容旧代码）
            files = [f.get("file_path", f) if isinstance(f, dict) else f for f in file_infos]
            
            # 仅在“本条消息实际携带附件”时判定文件变化，避免 workflow 中普通回复触发误清空。
            previous_files = _thread_files_snapshot.get(thread_id, [])
            files_changed = bool(msg_attachments) and (set(files) != set(previous_files))
            if files_changed and files:
                logger.info(f"检测到文件列表变化 (thread={thread_id}): 之前={previous_files}, 现在={files}")
                try:
                    await _get_langgraph_app().aupdate_state(
                        config,
                        {
                            "uploaded_files": file_infos,
                            **_build_legacy_reconciliation_state_reset(),
                        },
                        as_node=_STATE_UPDATE_NODE,
                    )
                    logger.info(f"已清空 LangGraph 状态中的旧分析结果 (thread={thread_id})")
                except Exception as e:
                    logger.warning(f"清空 LangGraph 状态失败: {e}")

                # 更新快照
                _thread_files_snapshot[thread_id] = files

            try:
                if is_resume:
                    input_data = Command(resume=user_msg)
                else:
                    input_data = {
                        "messages": [HumanMessage(content=user_msg)],
                        "uploaded_files": file_infos,
                    }
            
                # ⚠️ 将前端传入的参数放入 input_data，确保 intent_router 能立即获取
                if isinstance(input_data, dict):
                    if auth_token:
                        input_data["auth_token"] = auth_token
                    if file_rule_code:
                        input_data["file_rule_code"] = file_rule_code
                    if rule_code:
                        input_data["selected_rule_code"] = rule_code
                    if rule_name:
                        input_data["selected_rule_name"] = rule_name
                    if task_code:
                        input_data["selected_task_code"] = task_code
                    logger.info(f"[DEBUG] input_data 已注入参数: file_rule_code={file_rule_code}, rule_code={rule_code}")
                else:
                    logger.warning(f"[DEBUG] input_data 不是 dict 类型，无法注入参数: {type(input_data)}")

                # ⚙️ 同时通过 update_state 写入 state（用于后续 resume 时恢复）
                if auth_token or task_code or rule_code or rule_name or file_rule_code:
                    try:
                        update_state = {}
                        if auth_token:
                            update_state["auth_token"] = auth_token
                        if task_code:
                            update_state["selected_task_code"] = task_code
                        if rule_code:
                            update_state["selected_rule_code"] = rule_code
                        if rule_name:
                            update_state["selected_rule_name"] = rule_name
                        if file_rule_code:
                            update_state["file_rule_code"] = file_rule_code
                        await _get_langgraph_app().aupdate_state(
                            config,
                            update_state,
                            as_node=_STATE_UPDATE_NODE,
                        )
                        logger.info(f"已写入 auth/task/rule 信息到 state (thread={thread_id}): has_token={bool(auth_token)}, task_code={task_code}, rule_code={rule_code}, rule_name={rule_name}, file_rule_code={file_rule_code}")
                    except Exception as e:
                        logger.warning(f"写入 task/rule code/name 失败: {e}")

                effective_task_kind = await _resolve_task_kind(config, task_code)
                effective_rule_code = str(rule_code or "").strip()
                if not effective_rule_code and effective_task_kind in {"proc", "recon"}:
                    try:
                        snapshot = await _get_langgraph_app().aget_state(config)
                        effective_rule_code = str(snapshot.values.get("selected_rule_code") or "").strip()
                    except Exception as e:
                        logger.warning(f"读取规则编码失败 (thread={thread_id}): {e}")

                if not is_resume and effective_task_kind in {"proc", "recon"}:
                    if not auth_token:
                        await ws.send_json(
                            {
                                "type": "message",
                                "content": "任务启动前检查未通过：登录状态已失效，请重新登录后重试。",
                                "thread_id": thread_id,
                            }
                        )
                        await ws.send_json({"type": "done", "thread_id": thread_id})
                        continue
                    if not effective_rule_code:
                        await ws.send_json(
                            {
                                "type": "message",
                                "content": "任务启动前检查未通过：请先选择规则后再执行任务。",
                                "thread_id": thread_id,
                            }
                        )
                        await ws.send_json({"type": "done", "thread_id": thread_id})
                        continue
                    preflight_message = await _maybe_run_rule_binding_preflight(
                        auth_token=auth_token,
                        config=config,
                        explicit_task_code=effective_task_kind,
                        explicit_rule_code=effective_rule_code,
                    )
                    if preflight_message:
                        logger.warning(
                            "任务前检查阻断 (thread=%s task=%s rule=%s): %s",
                            thread_id,
                            effective_task_kind,
                            effective_rule_code,
                            preflight_message,
                        )
                        await ws.send_json(
                            {
                                "type": "message",
                                "content": f"任务启动前检查未通过：{preflight_message}",
                                "thread_id": thread_id,
                            }
                        )
                        await ws.send_json({"type": "done", "thread_id": thread_id})
                        continue

                logger.info(f"开始执行 LangGraph: thread_id={thread_id}")
                
                # ── 流式输出策略 ──
                # router: 首 token 检测 JSON → 是则静默，否则流式
                # result_analysis 等: 直接流式
                # task_execution: 手动 AIMessage → message
                # resume 时: 跳过 router 旧消息
                # ⚠️ 修复：添加消息缓冲机制防止分段
                streamed_content = ""
                router_buffer = ""
                router_mode = "detect"  # "detect" | "stream" | "json"
                active_task_kind = effective_task_kind
                event_count = 0
                # 用 dict 作有序集合：既去重又保留插入(=展示/事件)顺序。
                # 不能用 set —— set 迭代顺序不确定，会导致持久化时 seq 乱序、刷新后消息错位。
                sent_contents: dict[str, None] = {}
                baseline_message_len = 0
                emitted_assistant_output = False
                # 消息缓冲（防止每个 token 都单独发送导致分段）
                message_buffer = ""
                BUFFER_SIZE = 100  # 累积 100 字符后发送一次
                current_streaming_node = None  # 跟踪当前流式输出的节点

                try:
                    existing_state = await _get_langgraph_app().aget_state(config)
                    baseline_message_len = len(existing_state.values.get("messages") or [])
                except Exception as e:
                    if is_resume:
                        logger.warning(f"获取历史消息失败: {e}")
                    baseline_message_len = 0
                
                async for event in _get_langgraph_app().astream_events(input_data, config=config, version="v2"):
                    event_count += 1
                    kind = event.get("event")
                    data_obj = event.get("data", {})
                    metadata = event.get("metadata", {})
                    node_name = metadata.get("langgraph_node", "")

                    if kind == "on_chain_start" and node_name:
                        if node_name.endswith("_subgraph") or node_name == "router":
                            continue
                        if _should_track_node_status(node_name):
                            await ws.send_json({
                                "type": "node_status",
                                "status": "running",
                                "node": node_name,
                                "label": _build_running_node_label(node_name, active_task_kind),
                                "detail": _build_running_node_detail(node_name, active_task_kind),
                                "thread_id": thread_id,
                            })
                        continue
                    
                    # ① LLM 流式 token
                    if kind == "on_chat_model_stream" and node_name:
                        chunk = data_obj.get("chunk")
                        if chunk and hasattr(chunk, "content") and chunk.content:
                            token = chunk.content
                            if node_name == "router":
                                # router: 首 token 检测
                                if router_mode == "detect":
                                    router_buffer += token
                                    stripped = router_buffer.strip()
                                    if stripped:
                                        if stripped[0] in ("{", "`"):
                                            router_mode = "json"  # JSON 意图，继续缓冲
                                        # 过滤 router 探测阶段的单字符噪声（如 "A"），避免误切换到 stream
                                        elif len(stripped) == 1 and stripped.isalpha():
                                            continue
                                        else:
                                            router_mode = "stream"  # 普通对话，立即流式
                                            streamed_content += router_buffer
                                            message_buffer += router_buffer
                                            current_streaming_node = "router"
                                            router_buffer = ""
                                elif router_mode == "stream":
                                    streamed_content += token
                                    message_buffer += token
                                    current_streaming_node = "router"
                                    # ⚠️ 修复：缓冲累积而不是每个 token 都发送
                                    if len(message_buffer) >= BUFFER_SIZE:
                                        await ws.send_json({"type": "stream", "content": message_buffer, "thread_id": thread_id})
                                        emitted_assistant_output = True
                                        message_buffer = ""
                                else:  # json
                                    router_buffer += token
                            else:
                                # 其他节点：过滤掉内部 LLM 输出（字段映射/规则配置的解析，不应显示 raw JSON）
                                # 只有 result_analysis 等面向用户的节点才流式输出
                                if node_name not in NO_STREAM_NODES:
                                    streamed_content += token
                                    message_buffer += token
                                    current_streaming_node = node_name
                                    # ⚠️ 修复：缓冲累积而不是每个 token 都发送
                                    if len(message_buffer) >= BUFFER_SIZE:
                                        await ws.send_json({"type": "stream", "content": message_buffer, "thread_id": thread_id})
                                        emitted_assistant_output = True
                                        message_buffer = ""
                    
                    # ② router LLM 结束
                    elif kind == "on_chat_model_end" and node_name == "router":
                        if router_mode == "json":
                            logger.info(f"过滤 router JSON 意图，长度={len(router_buffer)}")
                        elif router_mode == "stream":
                            # ⚠️ 修复：发送缓冲中还未发送的内容
                            if message_buffer:
                                await ws.send_json({"type": "stream", "content": message_buffer, "thread_id": thread_id})
                                emitted_assistant_output = True
                                logger.info(f"router 流式输出完成，发送最后缓冲，长度={len(message_buffer)}")
                                message_buffer = ""
                            sent_contents[streamed_content.strip()] = None
                            logger.info(f"router 流式输出完成，总长度={len(streamed_content)}")
                        elif router_mode == "detect" and router_buffer.strip():
                            # 只有少量 token，未触发检测，作为 message 发送
                            content = router_buffer.strip()
                            # 过滤无意义的单字符抖动输出（例如偶发的 "A"）
                            if len(content) == 1 and content.isalpha():
                                logger.info(f"忽略 router 单字符输出噪声: {content!r}")
                            elif content not in sent_contents:
                                sent_contents[content] = None
                                await ws.send_json({"type": "message", "content": content, "thread_id": thread_id})
                                emitted_assistant_output = True
                        router_buffer = ""
                        router_mode = "detect"
                        current_streaming_node = None
                    
                    # ③ 其他 LLM 结束：记录用于去重
                    elif kind == "on_chat_model_end" and node_name and node_name != "router":
                        # ⚠️ 修复：发送缓冲中还未发送的内容
                        if message_buffer and current_streaming_node == node_name:
                            await ws.send_json({"type": "stream", "content": message_buffer, "thread_id": thread_id})
                            emitted_assistant_output = True
                            logger.info(f"[{node_name}] 流式输出完成，发送最后缓冲，长度={len(message_buffer)}")
                            message_buffer = ""
                            current_streaming_node = None
                        # ⚠️ 只收集面向用户的消息，不收集内部处理的 JSON
                        if node_name not in NO_STREAM_NODES:
                            output = data_obj.get("output")
                            if output and hasattr(output, "content") and output.content:
                                sent_contents[output.content.strip()] = None
                    
                    # ④ 节点完成：发送手动 AIMessage + auth_token 更新
                    elif kind == "on_chain_end" and node_name:
                        if node_name.endswith("_subgraph"):
                            logger.info(f"跳过子图聚合 on_chain_end 消息: node={node_name}")
                            continue

                        # resume 时跳过 router 的旧消息
                        if is_resume and node_name == "router":
                            logger.info(f"resume: 跳过 router 的 on_chain_end 消息")
                            continue
                        
                        # router 节点如果已经通过流式输出发送了内容，就跳过 on_chain_end 的消息
                        if node_name == "router" and streamed_content.strip():
                            logger.info(f"router 节点已通过流式输出发送内容，跳过 on_chain_end 消息")
                            continue
                        
                        output = data_obj.get("output", {})
                        if isinstance(output, dict):
                            # 检查是否有新的 auth_token（登录/注册成功）
                            new_token = output.get("auth_token")
                            new_user = output.get("current_user")
                            if new_token:
                                logger.info(f"检测到新 auth_token（登录/注册成功），发送给前端")
                                await ws.send_json({
                                    "type": "auth",
                                    "token": new_token,
                                    "user": new_user,
                                    "thread_id": thread_id,
                                })
                            
                            output_messages = output.get("messages", [])
                            handled_node_completion = False
                            for msg in output_messages:
                                if hasattr(msg, "type") and msg.type == "ai":
                                    content = (msg.content if hasattr(msg, "content") else "").strip()
                                    if content and content not in sent_contents:
                                        sent_contents[content] = None
                                        logger.info(f"实时发送 [{node_name}] 手动消息，长度={len(content)}")
                                        if _should_track_node_status(node_name) and not handled_node_completion:
                                            await ws.send_json({
                                                "type": "node_status",
                                                "status": "completed",
                                                "node": node_name,
                                                "label": _build_running_node_label(node_name, active_task_kind),
                                                "content": content,
                                                "thread_id": thread_id,
                                            })
                                            handled_node_completion = True
                                        else:
                                            await ws.send_json({"type": "message", "content": content, "thread_id": thread_id})
                                        emitted_assistant_output = True
                            if _should_track_node_status(node_name) and not handled_node_completion:
                                await ws.send_json({
                                    "type": "node_status",
                                    "status": "completed",
                                    "node": node_name,
                                    "label": _build_running_node_label(node_name, active_task_kind),
                                    "content": f"{_build_running_node_label(node_name, active_task_kind)}已完成。",
                                    "thread_id": thread_id,
                                })
                                emitted_assistant_output = True
                
                logger.info(f"astream_events 结束，共 {event_count} 个事件，流式发送 {len(streamed_content)} 字符")

                # Fallback: 仅在本轮完全没有输出时，按基线补发新增 AI 消息（避免重复回放历史）
                if not emitted_assistant_output:
                    try:
                        final_state = await _get_langgraph_app().aget_state(config)
                        messages = final_state.values.get("messages") or []
                        new_msgs = messages[baseline_message_len:] if baseline_message_len >= 0 else messages
                        for msg in new_msgs:
                            if hasattr(msg, "type") and msg.type == "ai" and hasattr(msg, "content"):
                                content = msg.content.strip()
                                if content and content not in sent_contents:
                                    sent_contents[content] = None
                                    logger.info(f"[fallback] 补发新增消息，长度={len(content)}")
                                    await ws.send_json({"type": "message", "content": content, "thread_id": thread_id})
                                    emitted_assistant_output = True
                    except Exception as e:
                        logger.warning(f"fallback 检查遗漏消息失败: {e}")

                # 检查是否处于中断状态
                is_interrupted, payload, last_ai = await _get_interrupt_info(config)

                # 对账任务完成后，清空线程文件缓存，避免下一轮消息复用旧文件再次执行。
                try:
                    final_snapshot = await _get_langgraph_app().aget_state(config)
                    final_values = final_snapshot.values if final_snapshot else {}
                    final_uploaded = final_values.get("uploaded_files", []) if final_values else []
                    recon_ctx = final_values.get("recon_ctx") or {}
                    recon_phase = str(recon_ctx.get("phase") or "").strip()
                    selected_task_code = str(final_values.get("selected_task_code") or "").strip()
                    if (
                        not is_interrupted
                        and not final_uploaded
                        and _thread_files.get(thread_id)
                        and selected_task_code == "recon"
                        and recon_phase == "completed"
                    ):
                        _thread_files[thread_id] = []
                        _thread_files_snapshot[thread_id] = []
                        logger.info(f"对账任务完成后已清空 thread 文件缓存 (thread={thread_id})")
                    elif not auth_token and not msg_attachments and not is_interrupted:
                        final_phase = str(final_values.get("phase") or "").strip()
                        if not final_phase and not final_uploaded and _thread_files.get(thread_id):
                            _thread_files[thread_id] = []
                            _thread_files_snapshot[thread_id] = []
                            logger.info(f"游客非中断回合结束，已清空 thread 文件缓存 (thread={thread_id})")
                except Exception as e:
                    logger.warning(f"回合同步清空 thread 文件缓存失败: {e}")

                if is_interrupted:
                    await ws.send_json({
                        "type": "interrupt",
                        "payload": payload or {},
                        "thread_id": thread_id,
                    })
                else:
                    await ws.send_json({"type": "done", "thread_id": thread_id})
                
                # ── 会话保存 ──────────────────────────────────────────────
                # 如果用户已登录且有消息内容，保存到数据库
                if auth_token and user_msg and not user_msg.startswith("{"):
                    try:
                        # 如果没有 conversation_id，检查是否需要创建新会话
                        if not conversation_id:
                            # 检查是否已存在该 thread_id 对应的会话（通过查找最新的会话）
                            # 如果不存在，创建新会话
                            title = user_msg[:30] + ("..." if len(user_msg) > 30 else "")
                            conv_result = await mcp_create_conversation(auth_token, title)
                            if conv_result.get("success"):
                                conversation_id = conv_result["conversation"]["id"]
                                # 通知前端新会话 ID
                                await ws.send_json({
                                    "type": "conversation_created",
                                    "conversation_id": conversation_id,
                                    "title": title,
                                    "thread_id": thread_id,
                                })
                                logger.info(f"创建新会话: {conversation_id}")
                        
                        if conversation_id:
                            # 保存用户消息（带附件信息）
                            uploaded_files_info = _thread_files.get(thread_id, [])
                            attachments = [
                                {
                                    "name": f.get("filename"),
                                    "path": f.get("file_path"),
                                    "size": f.get("size", 0)
                                }
                                for f in uploaded_files_info
                            ] if uploaded_files_info else []
                            await mcp_save_message(auth_token, conversation_id, "user", user_msg, attachments=attachments)

                            # 保存 AI 回复（只保存面向用户的消息）
                            if sent_contents:
                                for content in sent_contents:
                                    # 跳过 HTML 表单和进度消息
                                    if (content and
                                        not content.startswith("<") and
                                        "{{SPINNER}}" not in content):
                                        await mcp_save_message(auth_token, conversation_id, "assistant", content)

                            logger.info(f"消息已保存到会话 {conversation_id}")
                    except Exception as e:
                        logger.warning(f"保存消息失败: {e}")

            except Exception as e:
                import traceback
                tb = traceback.format_exc()
                logger.error(f"图执行异常: {e}\n{tb}")
                print(f"[ERROR] 图执行异常: {e}\n{tb}", flush=True)
                await ws.send_json({
                    "type": "error",
                    "content": f"处理失败: {_format_exception_message(e)}",
                    "thread_id": thread_id,
                })

    except WebSocketDisconnect:
        logger.info("WebSocket 连接已断开")


# ══════════════════════════════════════════════════════════════════════════════
# WebSocket /browser-agent — 采集机接入
# ══════════════════════════════════════════════════════════════════════════════

@app.websocket("/browser-agent")
async def websocket_browser_agent(ws: WebSocket):
    """采集机 WS 端点:首帧 hello 鉴权(role=system),之后中转领域消息到 finance-mcp。"""
    await ws.accept()
    conn: BrowserAgentConnection | None = None
    pending_cleanup_task: asyncio.Task[Any] | None = None
    send_lock = asyncio.Lock()

    async def _send_to_agent(payload: dict[str, Any]) -> None:
        async with send_lock:
            await ws.send_json(payload)

    try:
        hello = json.loads(await ws.receive_text())
        payload = verify_system_token(str(hello.get("token") or "")) if hello.get("type") == "hello" else None
        if payload is None:
            await _send_to_agent({"type": "hello_ack", "ok": False, "error": "鉴权失败:需要 role=system 的 token"})
            await ws.close()
            return
        conn = BrowserAgentConnection(
            token=str(hello.get("token")),
            agent_id=str(hello.get("agent_id") or ""),
            max_concurrency=int(hello.get("max_concurrency") or 1),
        )
        await browser_handoff_gateway.register_browser_agent(
            agent_id=conn.agent_id,
            token=conn.token,
            send_event=_send_to_agent,
        )
        await browser_authoring_gateway.register_agent(
            agent_id=conn.agent_id,
            capabilities=dict(hello.get("capabilities") or {}),
            send_event=_send_to_agent,
            token=conn.token,
            active_sessions=[
                item
                for item in (hello.get("active_authoring_sessions") or [])
                if isinstance(item, dict)
            ],
        )
        logger.info("browser-agent WS 已连接: agent_id=%s", conn.agent_id)
        await _send_to_agent({"type": "hello_ack", "ok": True})
        pending_cleanup_task = asyncio.create_task(
            browser_authoring_gateway.retry_pending_cancellations(agent_id=conn.agent_id)
        )
        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                await _send_to_agent({"type": "result", "id": "", "ok": False, "error": "无效的 JSON"})
                continue
            request_id = (
                str(msg.get("id") or "")
                if str(msg.get("type") or "")
                in browser_authoring_gateway.RELIABLE_AUTHORING_MESSAGE_TYPES
                else ""
            )
            try:
                authoring_handled = await browser_authoring_gateway.route_agent_message(
                    agent_id=conn.agent_id,
                    token=conn.token,
                    msg=msg,
                )
            except browser_authoring_gateway.AgentMessageDeliveryError as exc:
                if request_id:
                    await _send_to_agent({
                        "type": "result",
                        "id": request_id,
                        "ok": False,
                        "error": str(exc),
                    })
                    continue
                raise
            except Exception:
                if request_id:
                    logger.exception(
                        "browser-agent 制作事件处理失败: type=%s",
                        str(msg.get("type") or ""),
                    )
                    await _send_to_agent({
                        "type": "result",
                        "id": request_id,
                        "ok": False,
                        "error": "制作事件处理失败",
                    })
                    continue
                raise
            if authoring_handled:
                if request_id:
                    await _send_to_agent({
                        "type": "result",
                        "id": request_id,
                        "ok": True,
                        "data": {"success": True},
                    })
                continue
            if await browser_handoff_gateway.route_agent_message(
                agent_id=conn.agent_id,
                token=conn.token,
                msg=msg,
            ):
                continue
            reply = await handle_domain_message(conn, msg)
            await _send_to_agent(reply)
    except WebSocketDisconnect:
        logger.info("browser-agent WS 断开: agent_id=%s", conn.agent_id if conn else "?")
    except Exception:
        logger.exception("browser-agent WS 处理异常")
    finally:
        if pending_cleanup_task is not None and not pending_cleanup_task.done():
            pending_cleanup_task.cancel()
            await asyncio.gather(pending_cleanup_task, return_exceptions=True)
        if conn is not None:
            await browser_authoring_gateway.unregister_agent(conn.agent_id)
            await browser_handoff_gateway.unregister_browser_agent(conn.agent_id)


@app.websocket("/handoff/ws")
async def websocket_handoff(ws: WebSocket, t: str = ""):
    """责任人远程接管页 WS:用 handoff token 换取临时控制连接。"""
    await ws.accept()

    async def _send(payload: dict[str, Any]) -> None:
        await ws.send_json(payload)

    controller: browser_handoff_gateway.HandoffController | None = None
    try:
        controller = await browser_handoff_gateway.open_controller(token=t, send_json=_send)
        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                await ws.send_json({"type": "error", "error": "无效的 JSON"})
                continue
            await browser_handoff_gateway.route_controller_message(controller, msg)
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.warning("handoff WS ended: %s", exc)
    finally:
        if controller is not None:
            await browser_handoff_gateway.close_controller(controller)


@app.websocket("/browser-template-authoring/sessions/{session_id}/stream")
async def websocket_browser_template_authoring(
    ws: WebSocket,
    session_id: str,
    t: str = "",
):
    """Platform-admin workbench stream for one browser authoring session."""
    await ws.accept()
    if browser_authoring_gateway.verify_stream_token(t, session_id=session_id) is None:
        await ws.send_json({"type": "error", "error": "制作会话流令牌无效或已过期"})
        await ws.close(code=4401)
        return

    async def _send(payload: dict[str, Any]) -> None:
        await ws.send_json(payload)

    controller: browser_authoring_gateway.AuthoringController | None = None
    try:
        controller = await browser_authoring_gateway.open_controller(
            session_id=session_id,
            controller_id=str(uuid.uuid4()),
            send_json=_send,
        )
        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                await ws.send_json({"type": "error", "error": "无效的 JSON"})
                continue
            await browser_authoring_gateway.route_controller_message(controller, msg)
    except browser_authoring_gateway.ControllerAlreadyConnectedError as exc:
        await ws.send_json({"type": "error", "error": str(exc)})
        await ws.close(code=4409)
    except WebSocketDisconnect:
        pass
    except Exception:
        logger.exception("browser template authoring WS 处理异常 session_id=%s", session_id)
    finally:
        if controller is not None:
            await browser_authoring_gateway.close_controller(controller)


# ══════════════════════════════════════════════════════════════════════════════
# GET /stream — SSE 流式输出
# ══════════════════════════════════════════════════════════════════════════════

@app.get("/stream")
async def stream_chat(
    message: str,
    thread_id: str | None = None,
    resume: bool = False,
    auth_token: str = "",
    task_code: str = "",
    rule_code: str = "",
):
    """SSE 流式端点。

    参数:
        message: 用户消息
        thread_id: 会话 ID
        resume: 是否恢复中断（为 true 时 message 作为 interrupt 的回复）
    """
    tid = thread_id or str(uuid.uuid4())
    config = {"configurable": {"thread_id": tid}}
    file_infos = _thread_files.get(tid, [])
    # 提取文件路径列表（兼容旧代码）
    files = [f.get("file_path", f) if isinstance(f, dict) else f for f in file_infos]

    async def event_generator():
        try:
            if auth_token or task_code or rule_code:
                update_state: dict[str, Any] = {}
                if auth_token:
                    update_state["auth_token"] = auth_token
                if task_code:
                    update_state["selected_task_code"] = task_code
                if rule_code:
                    update_state["selected_rule_code"] = rule_code
                if update_state:
                    await _get_langgraph_app().aupdate_state(
                        config,
                        update_state,
                        as_node=_STATE_UPDATE_NODE,
                    )

            preflight_error = await _maybe_run_rule_binding_preflight(
                auth_token=auth_token,
                config=config,
                explicit_task_code=task_code,
                explicit_rule_code=rule_code,
            )
            if preflight_error:
                error_payload = json.dumps(
                    {"type": "error", "content": preflight_error, "thread_id": tid},
                    ensure_ascii=False,
                )
                yield f"data: {error_payload}\n\n"
                return

            if resume:
                invoke_input = Command(resume=message)
            else:
                # 传递文件信息对象（包含 file_path 和 original_filename）
                uploaded_files_for_state = file_infos if file_infos else files
                invoke_input = {
                    "messages": [HumanMessage(content=message)],
                    "uploaded_files": uploaded_files_for_state,
                }

            async for event in _get_langgraph_app().astream(
                invoke_input,
                config=config,
                stream_mode="updates",
            ):
                for node_name, node_output in event.items():
                    if node_name == "__interrupt__":
                        continue
                    msgs = node_output.get("messages", [])
                    for m in msgs:
                        if isinstance(m, AIMessage):
                            payload = json.dumps(
                                {"type": "message", "content": m.content, "node": node_name},
                                ensure_ascii=False,
                            )
                            yield f"data: {payload}\n\n"

            # 检查是否中断
            is_interrupted, payload, _ = await _get_interrupt_info(config)
            if is_interrupted:
                interrupt_data = json.dumps(
                    {"type": "interrupt", "payload": payload or {}, "thread_id": tid},
                    ensure_ascii=False,
                )
                yield f"data: {interrupt_data}\n\n"
            else:
                yield f"data: {json.dumps({'type': 'done', 'thread_id': tid})}\n\n"

        except Exception as e:
            logger.error(f"Stream 异常: {e}", exc_info=True)
            error_payload = json.dumps(
                {"type": "error", "content": _format_exception_message(e)},
                ensure_ascii=False,
            )
            yield f"data: {error_payload}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ══════════════════════════════════════════════════════════════════════════════
# GET /health
# ══════════════════════════════════════════════════════════════════════════════

@app.get("/health")
async def health():
    return {"status": "ok", "service": "data-agent"}


# ══════════════════════════════════════════════════════════════════════════════
# POST /auth/login — 用户登录
# ══════════════════════════════════════════════════════════════════════════════

@app.post("/auth/login")
async def auth_login(username: str = Form(...), password: str = Form(...)):
    """用户登录，返回 token 和用户信息"""
    try:
        result = await mcp_auth_login(username, password)
        if result.get("success"):
            return result
        raise HTTPException(status_code=401, detail=result.get("error", "登录失败"))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"登录失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/auth/me")
async def auth_me(authorization: Optional[str] = Header(None)):
    """获取当前登录用户信息。"""
    auth_token = authorization.replace("Bearer ", "") if authorization and authorization.startswith("Bearer ") else (authorization or "")
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证令牌")

    try:
        result = await mcp_auth_me(auth_token)
        if not result.get("success"):
            raise HTTPException(status_code=401, detail=result.get("error", "认证已失效"))

        user = result.get("user") if isinstance(result.get("user"), dict) else {}
        role = str(user.get("role") or "").strip().lower()
        return {
            **result,
            "role": role,
            "user_role": role,
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取当前用户失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/companies")
async def get_companies():
    """获取公司列表。"""
    try:
        result = await mcp_list_company()
        return result.get("companies", []) if result.get("success") else []
    except Exception as e:
        logger.error(f"获取公司列表失败: {e}")
        return []


@app.get("/departments")
async def get_departments(company_id: str):
    """获取部门列表。"""
    if not company_id:
        return []
    try:
        result = await mcp_list_departments(company_id)
        return result.get("departments", []) if result.get("success") else []
    except Exception as e:
        logger.error(f"获取部门列表失败: {e}")
        return []


@app.post("/auth/register")
async def auth_register(
    username: str = Form(...),
    password: str = Form(...),
    company_id: str = Form(...),
    department_id: str = Form(...),
    email: Optional[str] = Form(None),
    phone: Optional[str] = Form(None),
):
    """用户注册，返回 token 和用户信息"""
    try:
        kwargs = {
            "company_id": company_id.strip(),
            "department_id": department_id.strip(),
        }
        if email and email.strip():
            kwargs["email"] = email.strip()
        if phone and phone.strip():
            kwargs["phone"] = phone.strip()
        result = await mcp_auth_register(username, password, **kwargs)
        if result.get("success"):
            return result
        raise HTTPException(status_code=400, detail=result.get("error", "注册失败"))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"注册失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))

# ══════════════════════════════════════════════════════════════════════════════
# 会话管理 REST API
# ══════════════════════════════════════════════════════════════════════════════

@app.get("/conversations")
async def list_conversations(
    limit: int = 50,
    offset: int = 0,
    authorization: Optional[str] = Header(None),
):
    """获取用户的会话列表"""
    if not authorization:
        raise HTTPException(status_code=401, detail="未提供认证令牌")
    
    # 支持 Bearer token 格式
    auth_token = authorization.replace("Bearer ", "") if authorization.startswith("Bearer ") else authorization
    
    try:
        result = await mcp_list_conversations(auth_token, limit, offset)
        if not result.get("success"):
            raise HTTPException(status_code=400, detail=result.get("error", "获取会话列表失败"))
        return result
    except Exception as e:
        logger.error(f"获取会话列表失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/conversations/{conversation_id}")
async def get_conversation(
    conversation_id: str,
    authorization: Optional[str] = Header(None),
):
    """获取单个会话详情（包含消息）"""
    if not authorization:
        raise HTTPException(status_code=401, detail="未提供认证令牌")
    
    auth_token = authorization.replace("Bearer ", "") if authorization.startswith("Bearer ") else authorization
    
    try:
        result = await mcp_get_conversation(auth_token, conversation_id)
        if not result.get("success"):
            raise HTTPException(status_code=404, detail=result.get("error", "会话不存在"))
        return result
    except Exception as e:
        logger.error(f"获取会话详情失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.delete("/conversations/{conversation_id}")
async def delete_conversation(
    conversation_id: str,
    authorization: Optional[str] = Header(None),
):
    """删除会话"""
    if not authorization:
        raise HTTPException(status_code=401, detail="未提供认证令牌")
    
    auth_token = authorization.replace("Bearer ", "") if authorization.startswith("Bearer ") else authorization
    
    try:
        result = await mcp_delete_conversation(auth_token, conversation_id)
        if not result.get("success"):
            raise HTTPException(status_code=400, detail=result.get("error", "删除会话失败"))
        return result
    except Exception as e:
        logger.error(f"删除会话失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ══════════════════════════════════════════════════════════════════════════════
# 入口
# ══════════════════════════════════════════════════════════════════════════════

def main():
    import uvicorn
    uvicorn.run(
        "server:app",
        host=HOST,
        port=int(PORT),
        reload=False,
        ws_max_size=int(BROWSER_AGENT_WS_MAX_SIZE),
    )


if __name__ == "__main__":
    main()
