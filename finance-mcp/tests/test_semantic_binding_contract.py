from __future__ import annotations

import json
import sys
from pathlib import Path

FINANCE_MCP_ROOT = Path(__file__).resolve().parents[1]
if str(FINANCE_MCP_ROOT) not in sys.path:
    sys.path.insert(0, str(FINANCE_MCP_ROOT))

from tools.data_sources import _validate_semantic_metrics

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "semantic_binding_contract.json").read_text(encoding="utf-8"))


def test_python_side_matches_contract():
    # 原始列，不追加 biz_date：date_field=="biz_date" 的例外已内化进
    # _validate_semantic_metrics（与 TS validateBinding 的 RUNTIME_ONLY_DATE_FIELD 一致）。
    columns = list(FIXTURE["columns"])
    for case in FIXTURE["cases"]:
        ok, rejected = _validate_semantic_metrics([case["binding"]], columns)
        actual = "accept" if ok and not rejected else "reject"
        assert actual == case["expect"], f"{case['name']}: python={actual} 期望={case['expect']} ({rejected})"
