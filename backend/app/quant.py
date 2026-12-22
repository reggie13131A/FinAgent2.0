"""量化分析 Agent 的唯一调用接口：契约、关闭实现与依赖注入入口。

本轮不接回测平台、不装量化 SDK、不建因子库、不调用真实量化模型。
业务代码只依赖 QuantPort，未来在组装应用时替换实现即可。
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, model_validator

QuantStatus = Literal["disabled", "ok", "insufficient_data", "unsupported", "timeout", "error"]


class QuantModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class QuantSignal(QuantModel):
    id: str
    version: str = "1"
    availability: str = "first_tradable_after_disclosure"


class QuantRequest(QuantModel):
    schema_version: str = "1.0"
    request_id: str
    run_id: str
    hypothesis_id: str
    evidence_set_id: str
    as_of: datetime
    market: str
    question: str
    signal: QuantSignal
    universe_id: str
    benchmark_id: str
    horizon_trading_days: list[int] = Field(default_factory=list)
    dataset_snapshot_id: str
    input_revision: str
    timeout_ms: int = 10000


class QuantResultItem(QuantModel):
    horizon_trading_days: int
    n_effective: int
    sample_start: str
    sample_end: str
    metric: str
    estimate: float | None = None
    unit: str = ""
    benchmark: str = ""
    ci_low: float | None = None
    ci_high: float | None = None
    ci_method: str = ""
    ci_note: str = ""


class QuantProvenance(QuantModel):
    data_snapshot_id: str
    signal_id: str
    signal_version: str
    calc_version: str
    sample_filter: str
    disclosure_lag: str
    benchmark_definition: str
    cost_assumption: str
    limitations: list[str] = Field(default_factory=list)
    result_ref: str


class QuantResult(QuantModel):
    schema_version: str = "1.0"
    request_id: str
    hypothesis_id: str
    input_revision: str
    status: QuantStatus
    reason: str = ""
    results: list[QuantResultItem] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    provenance: QuantProvenance | None = None

    @model_validator(mode="after")
    def _check_contract(self) -> "QuantResult":
        if self.status != "ok":
            if not self.reason:
                raise ValueError("非 ok 状态必须给出原因")
            if self.results:
                raise ValueError("非 ok 状态必须返回空 results")
        else:
            if self.provenance is None:
                raise ValueError("ok 状态必须携带可复核 provenance")
            if not self.results:
                raise ValueError("ok 状态必须给出有效结果")
            for item in self.results:
                if item.estimate is None:
                    raise ValueError("ok 结果必须包含估计值（真实零值也须显式给出 0）")
        return self


@runtime_checkable
class QuantPort(Protocol):
    async def analyze(self, request: QuantRequest) -> QuantResult:  # pragma: no cover - 协议定义
        ...


class DisabledQuant:
    """默认实现：始终返回 disabled，不产生任何数值。"""

    async def analyze(self, request: QuantRequest) -> QuantResult:
        return QuantResult(
            request_id=request.request_id,
            hypothesis_id=request.hypothesis_id,
            input_revision=request.input_revision,
            status="disabled",
            reason="当前版本未接入历史量化验证",
            results=[],
            limitations=["历史量化验证端口默认关闭；未进行任何回测或统计计算"],
            provenance=None,
        )


def validate_quant_result(request: QuantRequest, result: QuantResult) -> tuple[bool, str]:
    """关联与过期校验：request_id、假设 ID 与输入修订号必须匹配。"""
    if result.request_id != request.request_id:
        return False, f"量化结果 request_id 不匹配：{result.request_id} != {request.request_id}"
    if result.hypothesis_id != request.hypothesis_id:
        return False, f"量化结果假设 ID 不匹配：{result.hypothesis_id} != {request.hypothesis_id}"
    if result.input_revision != request.input_revision:
        return False, f"量化结果输入修订号不匹配：{result.input_revision} != {request.input_revision}"
    return True, ""
