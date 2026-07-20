from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from mcp import Tool

from auth.jwt_utils import get_user_from_token
from browser_playbook import authoring_repository as repository
from browser_playbook.authoring_models import ALLOWED_STATUSES, normalize_create_command
from browser_playbook.authoring_publish_service import validate_persisted_authoring_payload


AUTHORING_TOOL_NAMES = {
    "browser_template_authoring_session_create",
    "browser_template_authoring_session_get",
    "browser_template_authoring_session_update",
    "browser_template_authoring_event_append",
    "browser_template_authoring_result_candidate_record",
    "browser_template_authoring_recoverable_list",
    "browser_template_authoring_session_cancel",
    "browser_template_authoring_trace_append",
    "browser_template_authoring_trace_list",
    "browser_template_authoring_result_confirm",
    "browser_template_authoring_draft_save",
    "browser_template_authoring_draft_get",
    "browser_template_authoring_draft_compile",
    "browser_template_authoring_validation_record",
    "browser_template_authoring_validation_list",
    "browser_template_authoring_publish",
    "browser_template_lifecycle_get",
    "browser_template_lifecycle_rollback",
}

UPDATABLE_SESSION_FIELDS = {
    "status",
    "browser_agent_id",
    "provider_session_id",
    "control_actor",
    "current_error",
    "extracted_business_spec",
    "result_contract",
    "result_confirmed_at",
    "published_template_version",
    "agent_cleanup_confirmed",
}
ALLOWED_CONTROL_ACTORS = {"agent", "admin", "none"}
ALLOWED_EVENT_ACTORS = {"admin", "agent", "browser_agent", "system"}


def create_tools() -> list[Tool]:
    auth_token = {"type": "string", "description": "登录或系统访问 token"}
    session_id = {"type": "string", "description": "模板制作会话 ID"}
    return [
        Tool(
            name="browser_template_authoring_session_create",
            description="创建浏览器系统模板制作会话，仅平台管理员可用。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": auth_token,
                    "natural_language_goal": {"type": "string", "maxLength": 12000},
                    "mode": {"type": "string", "enum": ["create", "regenerate"]},
                    "template_key": {"type": "string"},
                    "base_template_version": {"type": "integer", "minimum": 1},
                    "browser_profile_reference": {"type": "string"},
                },
                "required": ["auth_token", "natural_language_goal"],
            },
        ),
        Tool(
            name="browser_template_authoring_session_get",
            description="读取模板制作会话及其持久化事件摘要。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": auth_token,
                    "session_id": session_id,
                    "after_sequence_no": {"type": "integer", "minimum": 0},
                },
                "required": ["auth_token", "session_id"],
            },
        ),
        Tool(
            name="browser_template_authoring_session_update",
            description="更新模板制作会话的运行状态或业务规格。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": auth_token,
                    "session_id": session_id,
                    "patch": {"type": "object"},
                    "expected_statuses": {
                        "type": "array",
                        "items": {"type": "string", "enum": sorted(ALLOWED_STATUSES)},
                    },
                    "expected_draft_revision": {"type": "integer", "minimum": 1},
                    "expected_instruction_revision": {"type": "integer", "minimum": 1},
                    "increment_instruction_revision": {"type": "boolean"},
                },
                "required": ["auth_token", "session_id", "patch"],
            },
        ),
        Tool(
            name="browser_template_authoring_result_candidate_record",
            description="按制作轮次和 browser-agent 绑定原子接收候选结果。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": auth_token,
                    "session_id": session_id,
                    "browser_agent_id": {"type": "string"},
                    "instruction_revision": {"type": "integer", "minimum": 1},
                    "delivery_id": {"type": "string"},
                    "summary": {"type": "object"},
                },
                "required": [
                    "auth_token", "session_id", "browser_agent_id",
                    "instruction_revision", "delivery_id", "summary",
                ],
            },
        ),
        Tool(
            name="browser_template_authoring_recoverable_list",
            description="读取某 browser-agent 可恢复或待清理的制作会话。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": auth_token,
                    "browser_agent_id": {"type": "string"},
                },
                "required": ["auth_token", "browser_agent_id"],
            },
        ),
        Tool(
            name="browser_template_authoring_event_append",
            description="追加不含凭证、Cookie 或 token 的模板制作事件摘要。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": auth_token,
                    "session_id": session_id,
                    "event_type": {"type": "string"},
                    "actor": {"type": "string", "enum": sorted(ALLOWED_EVENT_ACTORS)},
                    "summary": {"type": "object"},
                },
                "required": ["auth_token", "session_id", "event_type", "actor", "summary"],
            },
        ),
        Tool(
            name="browser_template_authoring_session_cancel",
            description="取消模板制作会话，仅平台管理员可用。",
            inputSchema={
                "type": "object",
                "properties": {"auth_token": auth_token, "session_id": session_id},
                "required": ["auth_token", "session_id"],
            },
        ),
        Tool(
            name="browser_template_authoring_trace_append",
            description="追加经过脱敏的浏览器制作动作轨迹。",
            inputSchema={"type": "object", "properties": {
                "auth_token": auth_token, "session_id": session_id, "trace": {"type": "object"},
            }, "required": ["auth_token", "session_id", "trace"]},
        ),
        Tool(
            name="browser_template_authoring_trace_list",
            description="读取浏览器制作动作轨迹。",
            inputSchema={"type": "object", "properties": {
                "auth_token": auth_token, "session_id": session_id,
            }, "required": ["auth_token", "session_id"]},
        ),
        Tool(
            name="browser_template_authoring_result_confirm",
            description="确认采集结果契约并进入 Playbook 编译。",
            inputSchema={"type": "object", "properties": {
                "auth_token": auth_token, "session_id": session_id,
                "result_contract": {"type": "object"},
            }, "required": ["auth_token", "session_id", "result_contract"]},
        ),
        Tool(
            name="browser_template_authoring_draft_save",
            description="保存一个已经通过 PlaybookBody 校验的不可变草稿修订。",
            inputSchema={"type": "object", "properties": {
                "auth_token": auth_token, "session_id": session_id,
                "playbook_body": {"type": "object"}, "generation_summary": {"type": "object"},
            }, "required": ["auth_token", "session_id", "playbook_body"]},
        ),
        Tool(
            name="browser_template_authoring_draft_get",
            description="读取模板制作会话的最新 Playbook 草稿。",
            inputSchema={"type": "object", "properties": {
                "auth_token": auth_token, "session_id": session_id,
            }, "required": ["auth_token", "session_id"]},
        ),
        Tool(
            name="browser_template_authoring_draft_compile",
            description="根据已确认结果契约和成功轨迹确定性编译 Playbook 草稿。",
            inputSchema={"type": "object", "properties": {
                "auth_token": auth_token, "session_id": session_id,
            }, "required": ["auth_token", "session_id"]},
        ),
        Tool(name="browser_template_authoring_validation_record", description="保存重放或抽样验证结果。", inputSchema={"type":"object","properties":{"auth_token":auth_token,"session_id":session_id,"validation":{"type":"object"}},"required":["auth_token","session_id","validation"]}),
        Tool(name="browser_template_authoring_validation_list", description="读取模板验证记录。", inputSchema={"type":"object","properties":{"auth_token":auth_token,"session_id":session_id},"required":["auth_token","session_id"]}),
        Tool(name="browser_template_authoring_publish", description="发布已通过重放和抽样验证的系统模板。", inputSchema={"type":"object","properties":{"auth_token":auth_token,"session_id":session_id},"required":["auth_token","session_id"]}),
        Tool(name="browser_template_lifecycle_get", description="读取模板健康状态和升级回滚批次。", inputSchema={"type":"object","properties":{"auth_token":auth_token,"template_key":{"type":"string"}},"required":["auth_token","template_key"]}),
        Tool(name="browser_template_lifecycle_rollback", description="回滚一个模板全量升级批次。", inputSchema={"type":"object","properties":{"auth_token":auth_token,"batch_id":{"type":"string"}},"required":["auth_token","batch_id"]}),
    ]


def _require_super_admin(auth_token: str) -> dict[str, Any]:
    user = get_user_from_token(str(auth_token or ""))
    if not user or str(user.get("role") or "").lower() != "super_admin":
        raise PermissionError("仅平台管理员可以制作系统模板")
    return user


def _require_authoring_actor(auth_token: str) -> dict[str, Any]:
    user = get_user_from_token(str(auth_token or ""))
    role = str((user or {}).get("role") or "").lower()
    if role not in {"super_admin", "system"}:
        raise PermissionError("无权更新模板制作会话")
    return user or {}


def _require_system_agent_match(
    actor: dict[str, Any], browser_agent_id: str,
) -> None:
    if str(actor.get("role") or "").lower() != "system":
        return
    actor_id = str(actor.get("user_id") or "").strip()
    allowed_ids = {browser_agent_id, f"browser-agent:{browser_agent_id}"}
    if not browser_agent_id or actor_id not in allowed_ids:
        raise PermissionError("system token 与 browser-agent 身份不匹配")


def _normalize_patch(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("patch 必须是对象")
    validate_persisted_authoring_payload(value)
    unsupported = sorted(set(value) - UPDATABLE_SESSION_FIELDS)
    if unsupported:
        raise ValueError(f"不允许更新字段: {', '.join(unsupported)}")

    patch = dict(value)
    if "status" in patch and patch["status"] not in ALLOWED_STATUSES:
        raise ValueError("无效的模板制作会话状态")
    if "control_actor" in patch and patch["control_actor"] not in ALLOWED_CONTROL_ACTORS:
        raise ValueError("control_actor 必须是 agent 或 none")
    if "extracted_business_spec" in patch and not isinstance(
        patch["extracted_business_spec"], dict
    ):
        raise ValueError("extracted_business_spec 必须是对象")
    return patch


async def handle_tool_call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    try:
        if name == "browser_template_authoring_session_create":
            user = _require_super_admin(arguments.get("auth_token", ""))
            command = normalize_create_command(
                {**arguments, "created_by": user.get("user_id") or user.get("id")}
            )
            validate_persisted_authoring_payload(
                {"natural_language_goal": command["natural_language_goal"]}
            )
            return {"success": True, "session": repository.create_session(command)}

        if name == "browser_template_authoring_session_get":
            _require_super_admin(arguments.get("auth_token", ""))
            session_id = str(arguments.get("session_id") or "").strip()
            if not session_id:
                raise ValueError("session_id 不能为空")
            session = repository.get_session(session_id)
            if not session:
                raise ValueError("模板制作会话不存在")
            events = repository.list_events(
                session_id,
                after_sequence_no=int(arguments.get("after_sequence_no") or 0),
            )
            return {"success": True, "session": session, "events": events}

        if name == "browser_template_authoring_session_update":
            _require_authoring_actor(arguments.get("auth_token", ""))
            session_id = str(arguments.get("session_id") or "").strip()
            if not session_id:
                raise ValueError("session_id 不能为空")
            patch = _normalize_patch(arguments.get("patch"))
            expected_statuses = arguments.get("expected_statuses")
            expected_draft_revision = arguments.get("expected_draft_revision")
            expected_instruction_revision = arguments.get("expected_instruction_revision")
            increment_instruction_revision = bool(arguments.get("increment_instruction_revision"))
            if (
                expected_statuses is not None
                or expected_draft_revision is not None
                or expected_instruction_revision is not None
                or increment_instruction_revision
            ):
                if not isinstance(expected_statuses, list) or not expected_statuses:
                    raise ValueError("expected_statuses 必须是非空数组")
                invalid_statuses = sorted(set(expected_statuses) - ALLOWED_STATUSES)
                if invalid_statuses:
                    raise ValueError("expected_statuses 包含无效状态")
                transition_options: dict[str, Any] = {
                    "expected_statuses": expected_statuses,
                }
                if expected_draft_revision is not None:
                    transition_options["expected_draft_revision"] = int(
                        expected_draft_revision
                    )
                if expected_instruction_revision is not None:
                    transition_options["expected_instruction_revision"] = int(
                        expected_instruction_revision
                    )
                if increment_instruction_revision:
                    transition_options["increment_instruction_revision"] = True
                session = repository.transition_session(
                    session_id,
                    patch,
                    **transition_options,
                )
            else:
                session = repository.update_session(session_id, patch)
            if not session:
                raise ValueError("模板制作会话不存在")
            return {"success": True, "session": session}

        if name == "browser_template_authoring_event_append":
            _require_authoring_actor(arguments.get("auth_token", ""))
            session_id = str(arguments.get("session_id") or "").strip()
            event_type = str(arguments.get("event_type") or "").strip()
            actor = str(arguments.get("actor") or "").strip().lower()
            summary = arguments.get("summary")
            if not session_id or not event_type:
                raise ValueError("session_id 和 event_type 不能为空")
            if actor not in ALLOWED_EVENT_ACTORS:
                raise ValueError("无效的事件 actor")
            if not isinstance(summary, dict):
                raise ValueError("summary 必须是对象")
            validate_persisted_authoring_payload(summary)
            event = repository.append_event(
                session_id=session_id,
                event_type=event_type,
                actor=actor,
                summary=summary,
            )
            return {"success": True, "event": event}

        if name == "browser_template_authoring_result_candidate_record":
            actor = _require_authoring_actor(arguments.get("auth_token", ""))
            summary = arguments.get("summary")
            if not isinstance(summary, dict):
                raise ValueError("summary 必须是对象")
            validate_persisted_authoring_payload(summary)
            browser_agent_id = str(
                arguments.get("browser_agent_id") or ""
            ).strip()
            _require_system_agent_match(actor, browser_agent_id)
            result = repository.accept_result_candidate(
                session_id=str(arguments.get("session_id") or "").strip(),
                browser_agent_id=browser_agent_id,
                instruction_revision=int(arguments.get("instruction_revision") or 0),
                delivery_id=str(arguments.get("delivery_id") or "").strip(),
                summary=summary,
            )
            return {"success": True, **result}

        if name == "browser_template_authoring_recoverable_list":
            actor = _require_authoring_actor(arguments.get("auth_token", ""))
            browser_agent_id = str(arguments.get("browser_agent_id") or "").strip()
            if not browser_agent_id:
                raise ValueError("browser_agent_id 不能为空")
            _require_system_agent_match(actor, browser_agent_id)
            return {
                "success": True,
                "sessions": repository.list_recoverable_sessions(browser_agent_id),
            }

        if name == "browser_template_authoring_session_cancel":
            _require_super_admin(arguments.get("auth_token", ""))
            session_id = str(arguments.get("session_id") or "").strip()
            if not session_id:
                raise ValueError("session_id 不能为空")
            session = repository.cancel_session(session_id)
            if not session:
                raise ValueError("模板制作会话不存在")
            return {"success": True, "session": session}

        if name == "browser_template_authoring_trace_append":
            _require_authoring_actor(arguments.get("auth_token", ""))
            session_id = str(arguments.get("session_id") or "").strip()
            trace = arguments.get("trace")
            if not session_id or not isinstance(trace, dict):
                raise ValueError("session_id 和 trace 不能为空")
            validate_persisted_authoring_payload(trace)
            actor = str(trace.get("actor") or "").strip().lower()
            action = str(trace.get("action") or "").strip()
            if actor not in {"agent", "admin"} or not action:
                raise ValueError("轨迹 actor 或 action 无效")
            return {"success": True, "trace": repository.append_trace(session_id=session_id, trace=trace)}

        if name == "browser_template_authoring_trace_list":
            _require_super_admin(arguments.get("auth_token", ""))
            session_id = str(arguments.get("session_id") or "").strip()
            return {"success": True, "traces": repository.list_traces(session_id)}

        if name == "browser_template_authoring_result_confirm":
            _require_super_admin(arguments.get("auth_token", ""))
            session_id = str(arguments.get("session_id") or "").strip()
            contract = arguments.get("result_contract")
            if not session_id or not isinstance(contract, dict) or not contract:
                raise ValueError("结果契约不能为空")
            validate_persisted_authoring_payload(contract)
            session = repository.transition_session(
                session_id,
                {
                    "result_contract": contract,
                    "result_confirmed_at": datetime.now(timezone.utc),
                    "status": "compiling",
                },
                expected_statuses=["result_review"],
            )
            return {"success": True, "session": session}

        if name == "browser_template_authoring_draft_save":
            _require_authoring_actor(arguments.get("auth_token", ""))
            from browser_playbook.models import PlaybookBody
            session_id = str(arguments.get("session_id") or "").strip()
            raw_body = arguments.get("playbook_body") or {}
            generation_summary = arguments.get("generation_summary") or {}
            validate_persisted_authoring_payload(
                {"playbook_body": raw_body, "generation_summary": generation_summary}
            )
            body = PlaybookBody.model_validate(raw_body).model_dump(
                mode="json", exclude_none=True,
            )
            validate_persisted_authoring_payload(
                {"playbook_body": body, "generation_summary": generation_summary}
            )
            draft = repository.save_draft(
                session_id=session_id, playbook_body=body,
                generation_summary=generation_summary,
            )
            repository.update_session(session_id, {"status": "draft_ready"})
            return {"success": True, "draft": draft}

        if name == "browser_template_authoring_draft_get":
            _require_super_admin(arguments.get("auth_token", ""))
            session_id = str(arguments.get("session_id") or "").strip()
            return {"success": True, "draft": repository.get_latest_draft(session_id)}

        if name == "browser_template_authoring_draft_compile":
            _require_super_admin(arguments.get("auth_token", ""))
            from browser_playbook.authoring_compiler import compile_playbook
            session_id = str(arguments.get("session_id") or "").strip()
            session = repository.get_session(session_id)
            if not session:
                raise ValueError("模板制作会话不存在")
            contract = session.get("result_contract") or {}
            traces = repository.list_traces(session_id)
            validate_persisted_authoring_payload(
                {
                    "extracted_business_spec": session.get("extracted_business_spec") or {},
                    "result_contract": contract,
                    "traces": traces,
                }
            )
            body, summary = compile_playbook(
                session=session,
                traces=traces,
                result_contract=contract,
            )
            validate_persisted_authoring_payload(
                {"playbook_body": body, "generation_summary": summary}
            )
            draft, updated = repository.save_draft_and_transition(
                session_id=session_id,
                playbook_body=body,
                generation_summary=summary,
                expected_status="compiling",
                next_status="draft_ready",
            )
            return {"success": True, "session": updated, "draft": draft}

        if name == "browser_template_authoring_validation_record":
            _require_authoring_actor(arguments.get("auth_token", ""))
            from browser_playbook.authoring_validation_repository import save_validation
            session_id = str(arguments.get("session_id") or "").strip()
            validation = arguments.get("validation")
            if not isinstance(validation, dict):
                raise ValueError("validation 必须是对象")
            validate_persisted_authoring_payload(validation)
            return {"success": True, "validation": save_validation(session_id=session_id, validation=validation)}

        if name == "browser_template_authoring_validation_list":
            _require_super_admin(arguments.get("auth_token", ""))
            from browser_playbook.authoring_validation_repository import list_validations
            session_id = str(arguments.get("session_id") or "").strip()
            return {"success": True, "validations": list_validations(session_id)}

        if name == "browser_template_authoring_publish":
            user = _require_super_admin(arguments.get("auth_token", ""))
            from browser_playbook.authoring_publish_service import publish_session
            session_id = str(arguments.get("session_id") or "").strip()
            template = publish_session(session_id=session_id, created_by=str(user.get("user_id") or user.get("id") or "") or None)
            return {"success": True, "template": template}

        if name == "browser_template_lifecycle_get":
            _require_super_admin(arguments.get("auth_token", ""))
            from browser_playbook.template_lifecycle_service import get_template_lifecycle
            return {"success": True, **get_template_lifecycle(str(arguments.get("template_key") or "").strip())}

        if name == "browser_template_lifecycle_rollback":
            user = _require_super_admin(arguments.get("auth_token", ""))
            from browser_playbook.template_lifecycle_service import rollback_batch
            batch = rollback_batch(batch_id=str(arguments.get("batch_id") or "").strip(), initiated_by=str(user.get("user_id") or user.get("id") or "") or None)
            return {"success": True, "batch": batch}

        return {"success": False, "error": f"未知工具: {name}"}
    except (PermissionError, ValueError) as exc:
        return {"success": False, "error": str(exc)}
