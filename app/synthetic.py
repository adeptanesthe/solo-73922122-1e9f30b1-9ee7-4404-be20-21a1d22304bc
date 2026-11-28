"""合成数据：供 /docs 示例与 GET /api/demo 使用（非真实交易）。"""

from __future__ import annotations

import copy
import hashlib
from typing import Any


def txid(tag: str) -> str:
    """由标签生成确定性的 64 位十六进制假 txid。"""
    return hashlib.sha256(f"offline-cpfp-demo/v1/{tag}".encode()).hexdigest()


# --------------------------------------------------------------------------- #
# 示例 1（默认）：找零不够，需要加一个补资 UTXO；最吃紧时高费祖先已确认
# --------------------------------------------------------------------------- #

ROOT = txid("root-shared-a1")
HIGHFEE = txid("high-fee-a2")
LOWFEE_B = txid("low-fee-b1")
PAYMENT = txid("payment-p")
OTHER = txid("unrelated-x")
FUND_TINY = txid("confirmed-funding-tiny")
FUND_MAIN = txid("confirmed-funding-main")
FUND_HEAVY = txid("confirmed-funding-heavy")

EXAMPLE_FUNDING_NEEDED: dict[str, Any] = {
    "target_rate_sat_vb": "10",
    "payment_txid": PAYMENT,
    "transactions": [
        {
            "txid": ROOT,
            "label": "A1 共享根祖先",
            "fee_sats": 500,
            "vsize": 250,
            "depends_on": [],
        },
        {
            "txid": HIGHFEE,
            "label": "A2 高费祖先（自身 20 sat/vB）",
            "fee_sats": 4000,
            "vsize": 200,
            "depends_on": [ROOT],
        },
        {
            "txid": LOWFEE_B,
            "label": "B1 低费分支祖先（依赖同一个 A1）",
            "fee_sats": 600,
            "vsize": 300,
            "depends_on": [ROOT],
        },
        {
            "txid": PAYMENT,
            "label": "P 待加速付款（依赖 A2、B1）",
            "fee_sats": 1000,
            "vsize": 250,
            "depends_on": [HIGHFEE, LOWFEE_B],
        },
        {
            "txid": OTHER,
            "label": "X 与付款无关的其它未确认交易",
            "fee_sats": 9999,
            "vsize": 111,
            "depends_on": [],
        },
    ],
    "payment_change": {
        "txid": PAYMENT,
        "vout": 1,
        "amount_sats": 6000,
        "label": "付款找零",
        "source_note": "来自未确认付款交易 P 的 1 号输出",
        "confirmations": 0,
    },
    "change_min_sats": 2000,
    "change_only_child_vsize": 110,
    "funding_utxos": [
        {
            "txid": FUND_TINY,
            "vout": 0,
            "amount_sats": 500,
            "child_vsize": 148,
            "label": "F0 小额补资（不够）",
            "source_note": "已确认交易中的旧 UTXO（合成来源）",
            "confirmations": 3,
        },
        {
            "txid": FUND_MAIN,
            "vout": 2,
            "amount_sats": 2500,
            "child_vsize": 148,
            "label": "F1 主补资 UTXO",
            "source_note": "已确认交易中的收款 UTXO（合成来源）",
            "confirmations": 12,
        },
        {
            "txid": FUND_HEAVY,
            "vout": 0,
            "amount_sats": 10000,
            "child_vsize": 205,
            "label": "F2 大额但更重的旧地址 UTXO",
            "source_note": "已确认交易，脚本类型导致子交易 vSize 更大（合成来源）",
            "confirmations": 144,
        },
    ],
}


# --------------------------------------------------------------------------- #
# 示例 2：只用付款找零就够；最吃紧的是初始状态（无祖先确认）
# --------------------------------------------------------------------------- #

PARENT2 = txid("ex2-parent")
PAYMENT2 = txid("ex2-payment")

EXAMPLE_CHANGE_ONLY_OK: dict[str, Any] = {
    "target_rate_sat_vb": "5",
    "payment_txid": PAYMENT2,
    "transactions": [
        {
            "txid": PARENT2,
            "label": "低费父交易（1 sat/vB）",
            "fee_sats": 200,
            "vsize": 200,
            "depends_on": [],
        },
        {
            "txid": PAYMENT2,
            "label": "待加速付款 P",
            "fee_sats": 2000,
            "vsize": 400,
            "depends_on": [PARENT2],
        },
    ],
    "payment_change": {
        "txid": PAYMENT2,
        "vout": 1,
        "amount_sats": 5000,
        "label": "付款找零",
        "source_note": "来自未确认付款交易 P 的 1 号输出",
        "confirmations": 0,
    },
    "change_min_sats": 1000,
    "change_only_child_vsize": 110,
    "funding_utxos": [],
}


# --------------------------------------------------------------------------- #
# 示例 3：无解（找零下限太高、补资太小）
# --------------------------------------------------------------------------- #

FUND_HOPELESS = txid("ex3-funding-small")

EXAMPLE_NO_SOLUTION: dict[str, Any] = {
    "target_rate_sat_vb": "10",
    "payment_txid": PAYMENT,
    "transactions": EXAMPLE_FUNDING_NEEDED["transactions"][:4],
    "payment_change": {
        "txid": PAYMENT,
        "vout": 1,
        "amount_sats": 2600,
        "label": "付款找零（已接近下限）",
        "source_note": "来自未确认付款交易 P 的 1 号输出",
        "confirmations": 0,
    },
    "change_min_sats": 2000,
    "change_only_child_vsize": 110,
    "funding_utxos": [
        {
            "txid": FUND_HOPELESS,
            "vout": 0,
            "amount_sats": 300,
            "child_vsize": 148,
            "label": "太小的补资",
            "source_note": "已确认交易（合成来源）",
            "confirmations": 9,
        }
    ],
}

# --------------------------------------------------------------------------- #
# 示例 4：同一费率用 JSON 数字提交（边界小数，不能退化成 5 / 10）
# --------------------------------------------------------------------------- #

# 与示例 2 相同的图，但把目标费率抬到“刚好高一点点”，并让找零只够 1350 聪
# 手续费，从而暴露“数字被 float 解析后退化”的错报：
#   - 正确（字符串或精确数字）5.0000000000000001 -> 找零方案需 1351 聪 > 上限
#     1350，必须补资（1551 聪）；
#   - 若 JSON 数字被 float 解析成 5.0 -> 1350 聪，误报“只花找零即可”。
# 在 /docs 里把 target_rate_sat_vb 的引号去掉改成数字再 Execute，结果应逐字段相同。
EXAMPLE_NUMERIC_BOUNDARY: dict[str, Any] = copy.deepcopy(EXAMPLE_CHANGE_ONLY_OK)
EXAMPLE_NUMERIC_BOUNDARY["target_rate_sat_vb"] = "5.0000000000000001"
EXAMPLE_NUMERIC_BOUNDARY["change_min_sats"] = 3650  # 5000 - 3650 = 最多 1350 聪手续费
EXAMPLE_NUMERIC_BOUNDARY["funding_utxos"] = [
    {
        "txid": txid("ex4-numeric-funding"),
        "vout": 0,
        "amount_sats": 2000,
        "child_vsize": 150,
        "label": "F 补资 UTXO（数字边界演示）",
        "source_note": "已确认交易（合成来源）",
        "confirmations": 6,
    }
]


# --------------------------------------------------------------------------- #
# 示例 5：目标费率高到所有组合都付不起（应返回 200 / infeasible，而非 500）
# --------------------------------------------------------------------------- #

# 这里故意写成 JSON 数字（int 10^30），OpenAPI 里显示为不带引号的十进制；
# 与字符串 "1e30"、数字 1e30 的返回完全一致。
EXAMPLE_TARGET_TOO_HIGH: dict[str, Any] = copy.deepcopy(EXAMPLE_FUNDING_NEEDED)
EXAMPLE_TARGET_TOO_HIGH["target_rate_sat_vb"] = 10**30

BODY_EXAMPLES: dict[str, dict[str, Any]] = {
    "1_funding_needed": {
        "summary": "① 默认演示：找零不够 → 加一个补资 UTXO（DAG 含共用祖先）",
        "description": (
            "5 笔录入交易（4 笔与付款相关，1 笔无关）。目标 10 sat/vB。"
            "最吃紧情形是 A1+A2 已确认；F1 补资组合手续费最低。"
        ),
        "value": EXAMPLE_FUNDING_NEEDED,
    },
    "2_change_only_ok": {
        "summary": "② 只用付款找零即可（最吃紧为初始状态）",
        "description": "目标 5 sat/vB，找零 5000、下限 1000，最小子交易费 1350 聪。",
        "value": EXAMPLE_CHANGE_ONLY_OK,
    },
    "3_no_solution": {
        "summary": "③ 无解：明确给出每个组合的缺口",
        "description": "找零被下限锁死，小额补资也无法补足费率。",
        "value": EXAMPLE_NO_SOLUTION,
    },
    "4_numeric_boundary": {
        "summary": "④ 边界小数：JSON 数字 5.0000000000000001 与同值字符串结果一致",
        "description": (
            "目标费率只比 5 高一点点，最小手续费应为 1351 聪而不是 1350。"
            "把 target_rate_sat_vb 改成不带引号的数字 5.0000000000000001 "
            "重试，结果与字符串写法逐字节一致；改成 1e1 / \"1e1\" 也等价于 10。"
        ),
        "value": EXAMPLE_NUMERIC_BOUNDARY,
    },
    "5_target_too_high": {
        "summary": "⑤ 目标极高：所有组合都付不起时仍返回 200 与逐项缺口",
        "description": (
            "目标 1e30 sat/vB（科学计数法字符串，也可写成 JSON 数字 1e30）。"
            "返回 feasible=false、status=infeasible，每个组合给出整数聪缺口，"
            "最吃紧局面同时带精确费率与最多 6 位小数近似值。"
        ),
        "value": EXAMPLE_TARGET_TOO_HIGH,
    },
}
