"""版本化的观点输入。指数仅描述市场背景，不能证明或推翻公司披露。"""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field
from .domain.schemas import Snapshot
from .regime import RegimeError


class Direction10d(BaseModel):
    probability: float = Field(ge=0, le=1)
    base_rate: float = Field(ge=0, le=1)
    reference_only: Literal[True]
    horizon: Literal["10_sessions"]
    target: Literal["close[t+11] > close[t+1]"]
    model_version: str
    as_of: str
    note: str
    source: str


class MarketContext(BaseModel):
    contract_version: Literal["market.v1"] = "market.v1"
    index: Literal["000300"] = "000300"
    status: str
    requested_as_of: str | None = None
    actual_as_of: str | None = None
    current_interpretation_allowed: bool = False
    trend: str | None = None
    trend_days: int | None = None
    risk_days: int | None = None
    risk_20d: str | None = None
    volatility_20d_ann: float | None = None
    high_volatility_5d: dict[str, float] | None = None
    direction_10d: Direction10d | None = None


class Extensions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    personal_utility: None = None
    portfolio_risk: None = None


def compose(snapshot: Snapshot, service):
    try:
        raw = service.get(snapshot.as_of.isoformat())
    except RegimeError:
        raw = {"status": "unavailable"}
    market = MarketContext.model_validate(raw)
    admitted = {e.evidence_id for e in snapshot.evidence if e.admission_status == "admitted"}
    facts = [c for c in snapshot.claims if c.verification_status == "verified"
             and c.claim_type == "disclosed_fact" and c.support_evidence_ids
             and set(c.support_evidence_ids) <= admitted]
    selected = []
    for role, tasks in (("company", ("T-CONCLUSION", "T-THESIS", "T-FINANCIALS", "T-FACTS", "T-BUSINESS")),
                        ("risk", ("T-RISK",))):
        fact = next((c for t in tasks for c in facts if c.task_id == t), None)
        if fact:
            selected.append(dict(role=role, claim_id=fact.claim_id, text=fact.text,
                                 evidence_ids=fact.support_evidence_ids))
    if not selected or selected[0]["role"] != "company" or snapshot.check_status != "passed":
        stance = "公司依据不足，暂缓形成观点。"
    elif snapshot.research_status != "complete" or any(r.impact == "block" for r in snapshot.reviews):
        stance = "基本面仍有待核实事项，保留条件性观点。"
    else:
        stance = "以已核验的经营事实为基础，跟踪原研报假设是否兑现。"
    if market.status != "ok" or not market.current_interpretation_allowed:
        timing = "同期大盘数据缺失或滞后，暂不评估市场环境。"
        market = MarketContext(status=market.status, requested_as_of=market.requested_as_of,
                               actual_as_of=market.actual_as_of)
    else:
        timing = f"沪深300处于{market.trend}状态，20 日波动风险为{market.risk_20d}。"
        hv = market.high_volatility_5d
        if hv and hv.get("probability") is not None:
            timing += f"未来 5 日高波动概率为 {hv['probability']:.1%}。"
        d = market.direction_10d
        if d and d.as_of == market.actual_as_of:
            timing += f"10 日上涨概率为 {d.probability:.1%}，历史基准为 {d.base_rate:.1%}。方向优势未获统计确认，仅供参考。"
        else:
            market.direction_10d = None
            timing += "同期方向结果缺失。"
    return dict(contract_version="investment-view.v1", case_id=snapshot.case_id, version_id=snapshot.version_id,
                as_of=snapshot.as_of.isoformat(), subject=snapshot.subject.model_dump(),
                research_status=snapshot.research_status, facts=selected,
                next_check=next((n.event for n in snapshot.next_checks if n.event), None),
                market=market.model_dump(), stance=stance, timing=timing,
                boundary="指数方向不改变公司基本面判断。未评估个股估值与价格，不推导个股涨跌或仓位。",
                extensions=Extensions().model_dump())
