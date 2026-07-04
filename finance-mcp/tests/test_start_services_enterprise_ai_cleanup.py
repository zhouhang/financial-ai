from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
START_SCRIPT = ROOT / "START_ALL_SERVICES.sh"


def test_start_script_cleans_enterprise_ai_process_tree_before_start():
    script = START_SCRIPT.read_text(encoding="utf-8")

    assert "stop_enterprise_ai_existing()" in script
    assert "/tmp/enterprise-ai-assistant.pid" in script
    assert 'pkill -f "$PROJECT_ROOT/finance-agents/enterprise_ai_assistant"' in script
    assert "enterprise_ai_internal_port()" in script

    start_marker = 'echo "📌 步骤 3b: 启动 enterprise_ai_assistant (端口 8200)..."'
    cleanup_marker = "stop_enterprise_ai_existing"
    enabled_marker = 'if [ "${ENTERPRISE_AI_ENABLED:-true}" = "false" ]; then'
    start_index = script.index(start_marker)
    cleanup_index = script.index(cleanup_marker, start_index)
    enabled_index = script.index(enabled_marker, start_index)

    assert start_index < cleanup_index < enabled_index


def test_start_script_loads_env_before_global_stop_for_enterprise_ai_ports():
    script = START_SCRIPT.read_text(encoding="utf-8")

    stop_marker = 'echo "📌 步骤 1: 停止现有服务..."'
    stop_index = script.index(stop_marker)
    env_index = script.index("load_project_env", script.index("# 停止现有服务"))

    assert env_index < stop_index
