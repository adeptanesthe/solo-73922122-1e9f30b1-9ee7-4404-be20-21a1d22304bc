"""HTTP 层测试：/docs、示例、报价、错误码。"""

from __future__ import annotations

import json
from decimal import Decimal

from fastapi.testclient import TestClient

from app.main import app
from app.synthetic import (
    BODY_EXAMPLES,
    EXAMPLE_CHANGE_ONLY_OK,
    EXAMPLE_FUNDING_NEEDED,
    EXAMPLE_NO_SOLUTION,
    EXAMPLE_NUMERIC_BOUNDARY,
    EXAMPLE_TARGET_TOO_HIGH,
)

client = TestClient(app)


def _post_with_raw_target(payload: dict, raw_target: str) -> object:
    """把 target_rate_sat_vb 替换成原始 JSON 字面量（数字 / 字符串 / 科学计数法）。"""
    body = json.dumps(payload, ensure_ascii=False)
    marker = '"target_rate_sat_vb": ' + json.dumps(
        payload["target_rate_sat_vb"], ensure_ascii=False
    )
    assert marker in body, marker
    body = body.replace(marker, '"target_rate_sat_vb": ' + raw_target, 1)
    return client.post(
        "/api/cpfp/quote",
        content=body.encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )


def test_healthz():
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_root_redirects_to_docs():
    r = client.get("/", follow_redirects=False)
    assert r.status_code in (302, 307)
    assert r.headers["location"] == "/docs"


def test_docs_and_openapi_examples_present():
    r = client.get("/docs")
    assert r.status_code == 200
    assert "swagger" in r.text.lower()

    schema = client.get("/openapi.json").json()
    assert "/api/cpfp/quote" in schema["paths"]
    post = schema["paths"]["/api/cpfp/quote"]["post"]
    examples = post["requestBody"]["content"]["application/json"]["examples"]
    assert {
        "1_funding_needed",
        "2_change_only_ok",
        "3_no_solution",
        "4_numeric_boundary",
        "5_target_too_high",
    } <= set(examples)
    # 边界样例必须能在 /docs 直接 Execute，且目标费率保留原字面量
    assert examples["4_numeric_boundary"]["value"]["target_rate_sat_vb"] == (
        "5.0000000000000001"
    )
    # 高目标样例用 JSON 数字提交（不带引号的 10^30），可直接 Try it out
    assert examples["5_target_too_high"]["value"]["target_rate_sat_vb"] == 10**30


def test_quote_demo_example_over_http():
    r = client.post("/api/cpfp/quote", json=EXAMPLE_FUNDING_NEEDED)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["feasible"] is True
    assert body["selected"]["child_fee_sats"] == 5380
    assert body["selected"]["tightest_state"]["confirmed_count"] == 2
    # 短别名也可用
    r2 = client.post("/quote", json=EXAMPLE_FUNDING_NEEDED)
    assert r2.status_code == 200
    assert r2.json()["selected"]["child_fee_sats"] == 5380


def test_demo_endpoint():
    r = client.get("/api/demo")
    assert r.status_code == 200
    body = r.json()
    assert body["result"]["feasible"] is True
    assert "scenario" in body


def test_invalid_cycle_returns_422_structured():
    bad = dict(EXAMPLE_FUNDING_NEEDED)
    txs = [dict(t) for t in bad["transactions"]]
    # 让根祖先反过来依赖高费祖先，制造环
    txs[0]["depends_on"] = [txs[1]["txid"]]
    bad["transactions"] = txs
    r = client.post("/api/cpfp/quote", json=bad)
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "dependency_cycle"


def test_schema_limit_violation_422():
    bad = dict(EXAMPLE_FUNDING_NEEDED)
    bad["funding_utxos"] = bad["funding_utxos"] * 3  # 9 个 > 8
    r = client.post("/api/cpfp/quote", json=bad)
    assert r.status_code == 422


def test_decimal_target_as_json_number_is_exact_enough():
    payload = dict(EXAMPLE_FUNDING_NEEDED)
    payload["target_rate_sat_vb"] = 10.0
    r = client.post("/api/cpfp/quote", json=payload)
    assert r.status_code == 200
    assert r.json()["selected"]["child_fee_sats"] == 5380


# --------------------------------------------------------------------------- #
# 数字 / 字符串 / 科学计数法：同一费率必须同结果
# --------------------------------------------------------------------------- #


def test_numeric_boundary_does_not_lose_a_satoshi():
    payload = EXAMPLE_NUMERIC_BOUNDARY
    as_string = _post_with_raw_target(payload, '"5.0000000000000001"')
    as_number = _post_with_raw_target(payload, "5.0000000000000001")
    assert as_string.status_code == 200
    assert as_number.status_code == 200
    assert as_string.json() == as_number.json()

    body = as_number.json()
    by_id = {o["option_id"]: o for o in body["options"]}
    co = by_id["change_only"]
    # 若退化成 5.0 会是 1350 聪，恰好等于上限，被误报为可行
    assert co["required_fee_sats"] == 1351
    assert co["max_fee_under_change_rule_sats"] == 1350
    assert co["feasible"] is False
    assert co["shortfall_sats"] == 1
    assert body["selected"]["option_id"].startswith("funding:")
    assert body["selected"]["child_fee_sats"] == 1551


def test_same_rate_all_representations_identical():
    for number, string in [
        ("10", '"10"'),
        ("10.0", '"10.00"'),
        ("1e1", '"1.0e1"'),
        ("0.1e2", '"10"'),
        ("1e30", '"1e30"'),
        ("5.0000000000000001", '"5.0000000000000001"'),
        ("1.5e-3", '"0.0015"'),
    ]:
        a = _post_with_raw_target(EXAMPLE_FUNDING_NEEDED, number)
        b = _post_with_raw_target(EXAMPLE_FUNDING_NEEDED, string)
        assert a.status_code == 200, (number, a.text)
        assert b.status_code == 200, (string, b.text)
        assert a.json() == b.json(), (number, string)
        assert a.json()["target_rate_sat_vb"] == b.json()["target_rate_sat_vb"]


def test_target_display_is_canonical_decimal():
    cases = {
        '"10"': "10",
        "10.0": "10",
        '"1e1"': "10",
        '"0.10"': "0.1",
        "1e30": "1" + "0" * 30,
        '"5.0000000000000001"': "5.0000000000000001",
        '"1e-7"': "0.0000001",
    }
    for raw, expected in cases.items():
        r = _post_with_raw_target(EXAMPLE_CHANGE_ONLY_OK, raw)
        assert r.status_code == 200, (raw, r.text)
        assert r.json()["target_rate_sat_vb"] == expected, raw


# --------------------------------------------------------------------------- #
# 目标高到所有组合都付不起：仍 200，逐项缺口，最吃紧局面可读
# --------------------------------------------------------------------------- #


def test_target_too_high_returns_200_infeasible_not_500():
    r = _post_with_raw_target(EXAMPLE_TARGET_TOO_HIGH, "1e30")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["feasible"] is False
    assert body["status"] == "infeasible"
    assert body["selected"] is None
    assert body["target_rate_sat_vb"] == "1" + "0" * 30
    assert len(body["options"]) == 4

    for opt in body["options"]:
        assert opt["feasible"] is False
        assert opt["change_output_sats"] is None
        assert opt["infeasible_reason_code"] == "fee_capacity_insufficient"
        cap = opt["max_fee_under_change_rule_sats"]
        need = opt["required_fee_sats"]
        # 整数聪缺口必须逐项、精确
        assert opt["shortfall_sats"] == need - cap > 0

        tight = opt["tightest_state"]
        assert tight["package_fee_sats"] == need + (
            1000 + 500 + 4000 + 600
        ) - sum(
            a["fee_sats"] for a in tight["confirmed_ancestors"]
        )
        # 精确费率与最多 6 位小数近似值都必须是 1e30
        assert tight["effective_rate_exact"] == "1" + "0" * 30
        assert tight["effective_rate_sat_vb"] == "1" + "0" * 30
        assert tight["meets_target"] is True

    assert "无解" in body["summary_zh"]
    for opt in body["options"]:
        assert str(opt["shortfall_sats"]) in body["summary_zh"]


def test_target_too_high_numeric_and_string_agree():
    a = _post_with_raw_target(EXAMPLE_TARGET_TOO_HIGH, "1e30")
    b = _post_with_raw_target(EXAMPLE_TARGET_TOO_HIGH, '"1e30"')
    assert a.status_code == b.status_code == 200
    assert a.json() == b.json()


def test_target_too_high_fractional_shortfall_is_integer_sats():
    # 目标 0.1 sat/vB 下不是“穷到付不起”，但用极大值验证 ceil 仍是整数聪
    r = _post_with_raw_target(EXAMPLE_FUNDING_NEEDED, '"1234.567890123456789"')
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "infeasible"
    for opt in body["options"]:
        assert isinstance(opt["shortfall_sats"], int)
        assert opt["shortfall_sats"] > 0


def test_target_out_of_range_is_422_not_500():
    for raw in ["1e4001", "1e5000", "1e100000"]:
        r = _post_with_raw_target(EXAMPLE_CHANGE_ONLY_OK, raw)
        assert r.status_code == 422, (raw, r.status_code, r.text[:200])
        assert "detail" in r.json()


def test_non_finite_and_non_positive_targets_are_422():
    for raw in ["NaN", "Infinity", "-Infinity", "0", "-1", "-0.5"]:
        r = _post_with_raw_target(EXAMPLE_CHANGE_ONLY_OK, raw)
        assert r.status_code == 422, (raw, r.status_code, r.text[:200])


def test_all_docs_examples_execute():
    """Swagger 下拉里的每个示例都必须能直接 Execute 成功。"""
    for name, example in BODY_EXAMPLES.items():
        r = client.post("/api/cpfp/quote", json=example["value"])
        assert r.status_code == 200, (name, r.text)
        body = r.json()
        assert body["status"] in {"quoted", "infeasible"}, name
        for opt in body["options"]:
            assert isinstance(opt["required_fee_sats"], int)
            tight = opt["tightest_state"]
            # 精确费率始终可读；近似值最多 6 位小数
            assert tight["effective_rate_exact"]
            approx = tight["effective_rate_sat_vb"]
            assert "." not in approx or len(approx.split(".")[1]) <= 6, (name, approx)


def test_infeasible_example_still_reports_each_gap():
    r = client.post("/api/cpfp/quote", json=EXAMPLE_NO_SOLUTION)
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "infeasible"
    for opt in body["options"]:
        assert opt["required_fee_sats"] - opt["max_fee_under_change_rule_sats"] == (
            opt["shortfall_sats"]
        )
