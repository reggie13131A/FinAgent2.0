"""业务目录：三个入口只定义输入校验、必要研究问题、所需能力、交付格式与完成条件。

新增“解读最新财报”时，若输入输出和依赖仍相同，只需增加一份业务定义、一张方法卡和测试。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from .domain.schemas import (
    CHAPTER_ORDER,
    Brief,
    Changes,
    RunRequest,
    Snapshot,
    Subject,
)

MARKET_TZ = timezone(timedelta(hours=8))  # Asia/Shanghai（首版市场时区）
KNOWN_ASSUMPTIONS = {"price_change", "target_profit_cny"}
TICKER_RE = __import__("re").compile(r"^[A-Z0-9.\-]{1,16}$")


class RequestValidationError(Exception):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


class RequestConflictError(Exception):
    """409：父版本过期、幂等键冲突等业务冲突。"""


class NotFoundError(Exception):
    """404：档案或版本不存在。"""


@dataclass(frozen=True)
class TaskDef:
    task_id: str
    title: str
    question: str
    method_skill: str
    outputs: tuple[str, ...] = ("claims", "hypotheses", "candidate_variables", "counter_evidence", "gaps", "next_checks")


@dataclass(frozen=True)
class UseCase:
    id: str
    name: str
    description: str
    required_inputs: tuple[str, ...]
    capabilities: tuple[str, ...]
    deliverable: str
    completion: str
    task_ids: tuple[str, ...]
    required_questions: dict[str, str] = field(default_factory=dict)


TASKS: dict[str, TaskDef] = {
    "T-FACTS": TaskDef(
        task_id="T-FACTS",
        title="确认公司与基期事实",
        question="确认公司身份、主营产品与可定位的基期经营变量（销量、售价、单位变动成本、固定成本、收入构成等），并记录缺失项。",
        method_skill="business",
    ),
    "T-THESIS": TaskDef(
        task_id="T-THESIS",
        title="形成可证伪假设",
        question="把用户观点拆成可检验的论断与可证伪假设：写清驱动链、关键变量、假设值、失效条件和下一核验事件。",
        method_skill="thesis",
    ),
    "T-COUNTER": TaskDef(
        task_id="T-COUNTER",
        title="针对性反证检索",
        question="围绕假设做至少一次针对性反证检索（长协锁价、折扣、库存、原料上涨、客户流失、新增供给等），记录结果或无法进行的原因。",
        method_skill="challenge",
    ),
    "T-SCENARIO": TaskDef(
        task_id="T-SCENARIO",
        title="情景与阈值计算",
        question="区分已披露事实与用户假设，按公式计算情景、达标判断与临界值；缺少输入时只报告缺口，不填补数值。",
        method_skill="price_transmission",
    ),
    "T-RISK": TaskDef(
        task_id="T-RISK",
        title="风险与失效条件",
        question="列出短期与中期风险，分别关联具体假设、验证事件、相反证据和影响路径。",
        method_skill="challenge",
    ),
    "T-BUSINESS": TaskDef(
        task_id="T-BUSINESS",
        title="公司与业务章节",
        question="归集产品、客户、盈利机制、竞争、分部收入权重及原文。",
        method_skill="business",
    ),
    "T-FINANCIALS": TaskDef(
        task_id="T-FINANCIALS",
        title="财务与估值章节",
        question="整理历史财务、利润与现金流匹配、估值适用条件、情景与输入；没有合格模型则显示估值缺口。",
        method_skill="financial",
    ),
    "T-CONCLUSION": TaskDef(
        task_id="T-CONCLUSION",
        title="结论与核验计划",
        question="只综合可用内容，写清支持范围、争议、改变判断的条件与下次核验时间。",
        method_skill="thesis",
    ),
    "T-REWRITE": TaskDef(
        task_id="T-REWRITE",
        title="单段改写",
        question="锁定事实与数值，只重写选定 block_id 的表述并复查引用。",
        method_skill="thesis",
    ),
}

USE_CASES: dict[str, UseCase] = {
    "verify": UseCase(
        id="verify",
        name="验证一个观点",
        description="拆出可检验的判断，列出支持、反证、缺失变量、影响测算、失效条件和下次核验事件。",
        required_inputs=("subject", "as_of", "question"),
        capabilities=("admission", "research", "finance", "review", "quant_port"),
        deliverable="验证卡（同一快照可切换五章报告与 Word 工作底稿）",
        completion="必答项有结论或明确缺口；事实可回原文，衍生值可复算，情景与事实分开标注。",
        task_ids=("T-FACTS", "T-THESIS", "T-COUNTER", "T-SCENARIO", "T-RISK"),
        required_questions={
            "T-FACTS": TASKS["T-FACTS"].question,
            "T-THESIS": TASKS["T-THESIS"].question,
            "T-COUNTER": TASKS["T-COUNTER"].question,
            "T-SCENARIO": TASKS["T-SCENARIO"].question,
            "T-RISK": TASKS["T-RISK"].question,
        },
    ),
    "coverage": UseCase(
        id="coverage",
        name="研究一家公司",
        description="归集数据并形成研究底稿，输出所选章节，关键数字可回原文或计算。",
        required_inputs=("subject", "as_of"),
        capabilities=("admission", "research", "finance", "review", "quant_port", "chapter_render"),
        deliverable="按固定章序输出所选章节；只采集时仅交付证据与缺口清单",
        completion="所选章节有依据或明确标注暂不能判断；未选章节不输出。",
        task_ids=("T-FACTS", "T-BUSINESS", "T-THESIS", "T-FINANCIALS", "T-RISK", "T-CONCLUSION"),
        required_questions={
            "T-FACTS": TASKS["T-FACTS"].question,
            "T-BUSINESS": TASKS["T-BUSINESS"].question,
            "T-THESIS": TASKS["T-THESIS"].question,
            "T-FINANCIALS": TASKS["T-FINANCIALS"].question,
            "T-RISK": TASKS["T-RISK"].question,
            "T-CONCLUSION": TASKS["T-CONCLUSION"].question,
        },
    ),
    "refresh": UseCase(
        id="refresh",
        name="更新上次判断",
        description="逐条对比原预期、新事实、支持程度变化和计算差异，旧版本仍可打开。",
        required_inputs=("case_id", "parent_version_id", "changes"),
        capabilities=("admission", "research", "finance", "review", "quant_port", "diff"),
        deliverable="新版本快照 + 与父版本的逐条差异；旧版本保持不变",
        completion="至少一项变化已重做且受影响下游已复核；采集失败明确覆盖缺口而非“没有变化”。",
        task_ids=("T-FACTS", "T-SCENARIO", "T-RISK", "T-REWRITE"),
        required_questions={
            "T-FACTS": TASKS["T-FACTS"].question,
            "T-SCENARIO": TASKS["T-SCENARIO"].question,
            "T-RISK": TASKS["T-RISK"].question,
            "T-REWRITE": TASKS["T-REWRITE"].question,
        },
    ),
}

CHAPTER_TASK = {
    "company": "T-BUSINESS",
    "thesis": "T-THESIS",
    "financials": "T-FINANCIALS",
    "risks": "T-RISK",
    "conclusion": "T-CONCLUSION",
}


def load_fixtures(fixtures_path: str | Path) -> dict[str, Any]:
    path = Path(fixtures_path)
    if not path.exists():
        return {"companies": {}, "materials": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def known_companies(fixtures: dict[str, Any]) -> dict[str, str]:
    return {ticker: info["name"] for ticker, info in fixtures.get("companies", {}).items()}


def normalize_as_of(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=MARKET_TZ)
    return dt


def _parse_decimal(value: Any, key: str, errors: list[str]) -> Decimal | None:
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError):
        errors.append(f"假设 {key} 不是合法十进制数：{value!r}")
        return None
    if not dec.is_finite():
        errors.append(f"假设 {key} 不是有限数值：{value!r}")
        return None
    return dec


def validate_assumptions(raw: dict[str, Any], errors: list[str]) -> dict[str, Decimal]:
    out: dict[str, Decimal] = {}
    for key, value in raw.items():
        if key not in KNOWN_ASSUMPTIONS:
            errors.append(f"未知假设字段 {key}；可用字段：{', '.join(sorted(KNOWN_ASSUMPTIONS))}")
            continue
        dec = _parse_decimal(value, key, errors)
        if dec is None:
            continue
        if key == "price_change" and not (Decimal("-0.9") <= dec <= Decimal("5")):
            errors.append("假设 price_change 超出合理范围（-90% 至 +500%）")
            continue
        if key == "target_profit_cny" and dec < 0:
            errors.append("假设 target_profit_cny 不能为负")
            continue
        out[key] = dec
    return out


def validate_subject(subject: Subject, fixtures: dict[str, Any], errors: list[str]) -> None:
    registry = known_companies(fixtures)
    ticker = subject.ticker.strip()
    name = subject.name.strip()
    if not TICKER_RE.match(ticker):
        errors.append(f"公司代码格式不合法：{ticker!r}")
    if len(name) < 2:
        errors.append("公司名称过短")
    if subject.market == "DEMO":
        if ticker not in registry:
            errors.append(f"未知的演示公司代码 {ticker}；可用：{', '.join(sorted(registry))}")
        elif registry[ticker] != name:
            errors.append(f"公司代码与名称冲突：{ticker} 对应 {registry[ticker]}，请求名称为 {name}")
    elif ticker in registry:
        errors.append(f"DEMO 演示代码 {ticker} 不得用于真实市场 {subject.market}")


def _changes_payload(changes: Changes | None) -> dict[str, Any]:
    if changes is None:
        return {}
    return changes.model_dump(exclude_none=True, mode="json")


def build_brief(
    req: RunRequest,
    store: Any,
    fixtures: dict[str, Any],
    settings: Any,
) -> tuple[Brief, str, str | None, str]:
    """校验请求并生成 Brief。返回 (brief, case_id, parent_version_id, request_hash)。

    非法请求在这里（入图前）以 RequestValidationError 拒绝，零模型调用。
    """
    errors: list[str] = []
    registry = known_companies(fixtures)
    parent: Snapshot | None = None
    case_id: str | None = None
    parent_version_id: str | None = None

    if req.mode == "verify":
        if req.subject is None:
            errors.append("verify 需要 subject（公司）")
        if req.as_of is None:
            errors.append("verify 需要 as_of（截止日）")
        if not req.question or len(req.question.strip()) < 2:
            errors.append("verify 需要用户观点 question")
        if req.chapters:
            errors.append("verify 不接受 chapters；章节输出属于 coverage")
        if req.changes is not None:
            errors.append("verify 不接受 changes；更新判断请使用 refresh")
    elif req.mode == "coverage":
        if req.subject is None:
            errors.append("coverage 需要 subject（公司）")
        if req.as_of is None:
            errors.append("coverage 需要 as_of（截止日）")
        if req.changes is not None:
            errors.append("coverage 不接受 changes")
        seen: set[str] = set()
        for ch in req.chapters:
            if ch in seen:
                errors.append(f"章节重复：{ch}")
            seen.add(ch)
        if not req.chapters and not req.collect_only:
            errors.append("coverage 需要至少一个章节，或设置 collect_only=true 只收集材料")
        if not req.question:
            req = req.model_copy(update={"question": "公司研究：归集数据并输出所选章节"})
    elif req.mode == "refresh":
        if not req.case_id:
            errors.append("refresh 需要 case_id")
        if not req.parent_version_id:
            errors.append("refresh 需要 parent_version_id")
        if req.changes is None:
            errors.append("refresh 需要 changes（至少包含一项变化）")
        else:
            ch = req.changes
            has_change = bool(ch.assumptions) or bool(ch.add_material_ids) or bool(ch.exclude_source_ids) or ch.as_of is not None or bool(ch.rewrite_block_id)
            if not has_change:
                errors.append("refresh 的 changes 至少需要 add_material_ids、exclude_source_ids、assumptions、as_of、rewrite_block_id 之一")
        if req.subject is not None or req.as_of is not None:
            errors.append("refresh 的公司与截止日沿用父版本或由 changes.as_of 提供")
    else:
        errors.append(f"未知业务模式：{req.mode}")

    if req.subject is not None:
        validate_subject(req.subject, fixtures, errors)
    assumptions = validate_assumptions(req.assumptions, errors)

    # refresh：检查档案、父版本、过期与变化内容
    if req.mode == "refresh" and req.case_id and req.parent_version_id and not errors:
        case = store.get_case(req.case_id)
        if case is None:
            raise NotFoundError(f"档案 {req.case_id} 不存在")
        parent = store.get_snapshot(req.case_id, req.parent_version_id)
        if parent is None:
            raise NotFoundError(f"版本 {req.parent_version_id} 不存在或不属于档案 {req.case_id}")
        if case["current_version_id"] != req.parent_version_id:
            raise RequestConflictError(
                f"父版本过期：{req.parent_version_id} 不是档案 {req.case_id} 的当前版本（当前为 {case['current_version_id']}）"
            )
        case_id = req.case_id
        parent_version_id = req.parent_version_id
        assert req.changes is not None
        ch = req.changes
        parent_assumptions = {k: Decimal(str(v)) for k, v in parent.assumptions.items()}
        changed_assumptions = {
            k: Decimal(str(v)) for k, v in ch.assumptions.items() if k in KNOWN_ASSUMPTIONS
        }
        assumptions = {**parent_assumptions, **changed_assumptions}
        if ch.rewrite_block_id and ch.rewrite_block_id not in {b.block_id for b in parent.blocks}:
            errors.append(f"rewrite_block_id {ch.rewrite_block_id} 不在父版本 {req.parent_version_id} 中")
        if ch.exclude_source_ids:
            known_ev = {e.evidence_id for e in parent.evidence} | {e.source_id for e in parent.evidence}
            known_src = {s.source_id for s in parent.sources}
            for sid in ch.exclude_source_ids:
                if sid not in known_ev and sid not in known_src:
                    errors.append(f"exclude_source_ids 中的 {sid} 不在父版本记录中")
        if ch.add_material_ids:
            for mid in ch.add_material_ids:
                if not mid.startswith("MAT-"):
                    errors.append(f"add_material_ids 中的 {mid} 不是合法材料 ID")
        # 校验变化后的合并假设
        if ch.assumptions:
            validate_assumptions({k: str(v) for k, v in ch.assumptions.items()}, errors)

    if errors:
        raise RequestValidationError(errors)

    # 组装 Brief
    if req.mode == "refresh":
        assert parent is not None and req.changes is not None and case_id is not None
        ch = req.changes
        subject = parent.subject
        as_of = normalize_as_of(ch.as_of) or parent.as_of
        question = parent.question
        depth = parent.depth
        chapters = parent.chapters
        collect_only = parent.collect_only
        material_ids = list(parent_materials(parent))
        add_ids = [m for m in ch.add_material_ids if m not in material_ids]
        material_ids = material_ids + add_ids
        exclude_source_ids = list(ch.exclude_source_ids)
        changed_keys = _changed_keys(ch)
        required_task_ids = _refresh_tasks(ch)
        rewrite_block_id = ch.rewrite_block_id
        quant_requested = req.quant_requested
    else:
        assert req.subject is not None and req.as_of is not None
        subject = req.subject.model_copy(update={"ticker": req.subject.ticker.strip(), "name": req.subject.name.strip()})
        as_of = normalize_as_of(req.as_of)
        assert as_of is not None
        question = (req.question or "").strip()
        depth = req.depth
        chapters = [c for c in CHAPTER_ORDER if c in req.chapters] if req.chapters else []
        collect_only = req.collect_only
        material_ids = list(dict.fromkeys(req.material_ids))
        exclude_source_ids = []
        changed_keys = []
        required_task_ids = _initial_tasks(req.mode, chapters, collect_only)
        rewrite_block_id = None
        quant_requested = req.quant_requested

    # 材料存在性校验：DEMO 材料来自 fixture，其他来自上传表
    fixture_materials = fixtures.get("materials", {})
    if req.mode != "refresh" and not material_ids and subject.market == "DEMO":
        # 演示模式下默认使用该公司的常规虚构材料（opt_in 材料必须显式指定）
        material_ids = [
            mid for mid, mat in fixture_materials.items()
            if mat.get("company") == subject.ticker and not mat.get("opt_in")
        ]
    for mid in material_ids:
        if mid in fixture_materials:
            continue
        mat = store.get_material(mid)
        if mat is None:
            errors.append(f"材料 {mid} 不存在")
        elif mat["status"] != "parsed":
            errors.append(f"材料 {mid} 解析状态为 {mat['status']}，不可使用：{mat.get('reason') or ''}")
    if errors:
        raise RequestValidationError(errors)

    if case_id is None:
        case_id = store.create_case(subject.model_dump())

    budget_id = f"BUD-{case_id}"
    brief = Brief(
        brief_id=f"BRIEF-{case_id}",
        mode=req.mode,
        subject=subject,
        as_of=as_of,
        target_period=None,
        question=question,
        scope=_scope_text(req.mode, chapters, collect_only),
        depth=depth,
        chapters=chapters,
        collect_only=collect_only,
        budget_id=budget_id,
        assumptions=assumptions,
        material_ids=material_ids,
        exclude_source_ids=exclude_source_ids,
        quant_requested=quant_requested,
        changed_keys=changed_keys,
        required_task_ids=required_task_ids,
        parent_version_id=parent_version_id,
        rewrite_block_id=rewrite_block_id,
    )
    request_hash = hashlib.sha256(
        json.dumps(req.model_dump(mode="json"), sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    ).hexdigest()
    return brief, case_id, parent_version_id, request_hash


def parent_materials(parent: Snapshot) -> list[str]:
    return list(dict.fromkeys([s.material_id for s in parent.sources if s.material_id]))


def _initial_tasks(mode: str, chapters: list[str], collect_only: bool) -> list[str]:
    if mode == "verify":
        return list(USE_CASES["verify"].task_ids)
    if mode == "coverage":
        if collect_only:
            return ["T-FACTS"]
        tasks = ["T-FACTS"]
        for ch in chapters:
            tid = CHAPTER_TASK.get(ch)
            if tid and tid not in tasks:
                tasks.append(tid)
        return tasks
    return []


def _refresh_tasks(ch: Changes) -> list[str]:
    tasks: list[str] = []
    if ch.add_material_ids or ch.exclude_source_ids or ch.as_of is not None:
        tasks.append("T-FACTS")
    if ch.assumptions:
        tasks.append("T-SCENARIO")
    if ch.assumptions or ch.exclude_source_ids or ch.add_material_ids:
        tasks.append("T-RISK")
    if ch.rewrite_block_id:
        tasks.append("T-REWRITE")
    return tasks


def _changed_keys(ch: Changes) -> list[str]:
    keys: list[str] = []
    if ch.assumptions:
        keys.append("assumptions")
        keys.extend(f"assumptions.{k}" for k in sorted(ch.assumptions))
    if ch.add_material_ids:
        keys.append("add_material_ids")
    if ch.exclude_source_ids:
        keys.append("exclude_source_ids")
    if ch.as_of is not None:
        keys.append("as_of")
    if ch.rewrite_block_id:
        keys.append("rewrite_block_id")
    return keys


def _scope_text(mode: str, chapters: list[str], collect_only: bool) -> str:
    if mode == "verify":
        return "验证用户观点：事实、假设、情景、反证与核验事件"
    if mode == "coverage":
        if collect_only:
            return "只收集材料与缺口清单，不写作章节"
        return "公司研究：" + "、".join(chapters)
    return "增量更新：只重做受影响部分，其余复用父版本"


def validate_run_request(req: RunRequest, store: Any, fixtures: dict[str, Any], settings: Any) -> tuple[Brief, str, str | None, str]:
    return build_brief(req, store, fixtures, settings)
