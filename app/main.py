"""FastAPI 应用：离线 CPFP 报价。

启动：
    uvicorn app.main:app --host 0.0.0.0 --port 8000
然后打开 /docs，使用预置合成示例直接 Try it out。
"""

from __future__ import annotations

import json
import sys
from decimal import Decimal
from typing import Any

from fastapi import Body, FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.routing import APIRoute

from .engine import QuoteInputError, calculate_quote
from .models import QuoteRequest, QuoteResponse
from .synthetic import BODY_EXAMPLES, EXAMPLE_FUNDING_NEEDED

# 目标费率上限 1e4000，而调用方给出的 vsize / 金额本身也可能有数千位，
# 精确手续费因此可达约 8000 位；Python 3.11 默认只允许 4300 位的
# “整数转字符串”，会让正常的精确响应变成 500。放宽这一限制，
# 同时用 max_body_size 限制请求体，输出位数因此仍有明确上界。
if hasattr(sys, "set_int_max_str_digits"):
    sys.set_int_max_str_digits(0)

MAX_BODY_BYTES = 256 * 1024


class ExactDecimalRoute(APIRoute):
    """用 Decimal 解析 JSON 小数，避免 float 丢失边界精度。"""

    def get_route_handler(self):
        original_handler = super().get_route_handler()

        async def handler(request: Request):
            body = await request.body()
            if body:
                try:
                    # json.loads 默认把 JSON 数字转成 float；
                    # 5.0000000000000001 会退化成 5.0，导致边界手续费少一聪。
                    # parse_float=Decimal 保留十进制原值；整数仍走 parse_int。
                    # NaN / Infinity 不是合法 JSON 数字，先转成字符串交给
                    # Pydantic 按普通校验错误返回 422，避免错误体无法序列化。
                    request._json = json.loads(
                        body,
                        parse_float=Decimal,
                        parse_constant=str,
                    )
                except (ValueError, UnicodeDecodeError):
                    pass  # 交给 FastAPI 按原逻辑返回 422 / 400
            return await original_handler(request)

        return handler


app = FastAPI(
    title="离线 CPFP 报价服务",
    description=(
        "比特币付款未确认时，判断能否只花**付款找零**做子交易提速，"
        "或**最多加用 1 个**来自已确认交易的补资 UTXO。\n\n"
        "- 至多录入 **16** 笔未确认交易的依赖 / 手续费 / 虚拟大小\n"
        "- 至多 **8** 个备选补资 UTXO，vSize 按“找零 / 找零+该 UTXO”各组合给定\n"
        "- 金额一律**整数聪**；扣费后只保留 1 笔找零且不低于指定下限\n"
        "- 目标费率支持整数、小数与科学计数法；JSON 数字与字符串均按十进制"
        "原值精确计算（`5.0000000000000001` 不会退化成 `5`）\n"
        "- 枚举全部依赖合法的“已确认祖先集合”，保证付款未确认期间，"
        "**无论哪些祖先按依赖先确认**，子交易 + 余下祖先的合计费率都达标；"
        "共用祖先只计一次\n"
        "- 从可行组合中选手续费最低者，列明输入、手续费与最吃紧时已确认的祖先\n"
        "- 目标费率极高、所有组合都付不起时仍返回 `200` 与 `feasible=false`，"
        "逐个组合给出整数聪缺口\n\n"
        "打开下方 `POST /api/cpfp/quote` → **Try it out**，请求体已预置 5 个合成示例。"
    ),
    version="1.1.0",
    max_body_size=MAX_BODY_BYTES,
)

# 必须在注册任何路由之前设置，装饰器会读取 router.route_class。
app.router.route_class = ExactDecimalRoute

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


@app.exception_handler(QuoteInputError)
async def quote_input_error_handler(_: Request, exc: QuoteInputError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"error": exc.to_detail()})


def _json_safe_error_value(value: Any) -> Any:
    """递归清理校验错误里的数值。

    默认处理器会把 Decimal 直接编码成 int / float：
      - 1e5000 转成 5001 位整数时触发 Python 的 4300 位转字符串限制；
      - NaN / Infinity 转成 float 后无法写出合法 JSON。
    这两类只做“展示”，统一改成短字符串；普通数值保持原有类型与展示。
    """
    if isinstance(value, dict):
        return {k: _json_safe_error_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe_error_value(v) for v in value]
    if isinstance(value, Decimal):
        if not value.is_finite() or value.adjusted() >= 4000:
            return str(value)
    return value


def _safe_validation_errors(errors: list[Any]) -> list[Any]:
    """把校验错误整理成一定能被 JSON 序列化的结构，避免错误处理再抛 500。"""
    return jsonable_encoder(_json_safe_error_value(errors))


@app.exception_handler(RequestValidationError)
async def validation_error_handler(
    _: Request, exc: RequestValidationError
) -> JSONResponse:
    # 默认处理器会调用 jsonable_encoder(Decimal)，对 1e5000 这类值会因
    # Python 整数转字符串的 4300 位限制失败，最终变成 500。这里统一兜底。
    return JSONResponse(
        status_code=422,
        content={"detail": _safe_validation_errors(list(exc.errors()))},
    )


@app.get("/", include_in_schema=False)
async def root() -> RedirectResponse:
    return RedirectResponse(url="/docs")


@app.get("/healthz", tags=["meta"], summary="健康检查")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.post(
    "/api/cpfp/quote",
    response_model=QuoteResponse,
    tags=["CPFP 报价"],
    summary="录入未确认依赖图与 UTXO，返回最低手续费 CPFP 方案或无解说明",
)
async def post_quote(
    payload: QuoteRequest = Body(
        ...,
        openapi_examples=BODY_EXAMPLES,
    ),
) -> QuoteResponse:
    return calculate_quote(payload)


# 便于记忆的短别名
@app.post(
    "/quote",
    response_model=QuoteResponse,
    tags=["CPFP 报价"],
    summary="同 /api/cpfp/quote（短路径别名）",
    include_in_schema=False,
)
async def post_quote_alias(
    payload: QuoteRequest = Body(..., openapi_examples=BODY_EXAMPLES),
) -> QuoteResponse:
    return calculate_quote(payload)


@app.get(
    "/api/demo",
    tags=["CPFP 报价"],
    summary="直接运行内置合成数据，返回请求与报价结果",
)
async def demo() -> dict:
    scenario = EXAMPLE_FUNDING_NEEDED
    req = QuoteRequest.model_validate(scenario)
    result = calculate_quote(req)
    return {
        "note_zh": "内置合成场景：5 笔未确认交易 + 3 个补资 UTXO（数据均为虚构）",
        "scenario": scenario,
        "result": result.model_dump(mode="json"),
    }
