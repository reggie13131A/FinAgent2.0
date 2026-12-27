"""Skill 2.4（yanbao-writer v2.4）核心接入：台账适配 + 正式交付门禁。

- 把已保存快照映射为 skill 要求的 registry.yaml（管「数」）与 sources.yaml（管「证」）。
- 正式交付前调用 skill 自带 scripts/validate_report.py 对生成的 docx 执行 B1–B28 校验
  （含 B28 三表模型留痕），以校验器输出作为 audit_status 与阻断原因的唯一来源，
  不再硬编码门禁原因。
- 校验器输出、台账与门禁报告落盘到 data/exports/<case>/<version>-gate/，便于复核。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from .domain.schemas import Evidence, Locator, Snapshot
from .domain.metrics import dictionary, VERSION as METRIC_VERSION

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SKILL_NAME = "yanbao-writer"
SKILL_VERSION = "2.4"
GATE_TIMEOUT_SECONDS = 120


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def skill24_root() -> Path:
    override = os.getenv("SKILL24_DIR")
    if override:
        return Path(override)
    return PROJECT_ROOT / "skills2.4" / "skills2.0"


def validator_path() -> Path:
    return skill24_root() / "scripts" / "validate_report.py"


def skill24_available() -> bool:
    return validator_path().exists()


def skill24_status() -> dict[str, Any]:
    path = validator_path()
    return {
        "name": SKILL_NAME,
        "version": SKILL_VERSION,
        "available": path.exists(),
        "path": str(path),
        "note": "正式交付由 validate_report.py 执行 B1–B28 门禁（含 B28 三表模型留痕）；未通过返回 blocked 与真实校验原因。",
    }


# ---------------------------------------------------------------------------
# 台账适配：快照 → sources.yaml / registry.yaml
# ---------------------------------------------------------------------------


def _locator_text(locator: Locator) -> str:
    parts: list[str] = []
    labels = {
        "pdf_page": "PDF 页",
        "table_cell": "表格",
        "api_field": "结构化字段",
        "text_span": "正文段落",
        "fixture_record": "演示记录",
    }
    parts.append(labels.get(locator.locator_type, locator.locator_type or "定位"))
    if locator.page:
        parts.append(f"第 {locator.page} 页")
    if locator.table:
        parts.append(f"表 {locator.table}")
    if locator.cell:
        parts.append(f"单元格 {locator.cell}")
    if locator.field:
        parts.append(f"字段 {locator.field}")
    if locator.record_key:
        parts.append(f"记录 {locator.record_key}")
    if locator.span:
        parts.append(f"字符区间 {locator.span[0]}–{locator.span[1]}")
    return " · ".join(parts) or "未提供定位"


def _source_class(ev: Evidence, doc_type: str, simulated: bool) -> tuple[str, str]:
    """返回 (来源类型, 来源等级)。上传材料与演示材料不冒充一手公告（L4）。"""
    if simulated:
        return "演示材料（虚构，仅用于离线演示）", "L4"
    if doc_type == "upload":
        return "用户上传材料", "L4"
    low = doc_type.lower()
    if low == "announcement" and ev.locator.locator_type == "api_field":
        return "公告题录", "L3"
    if "report" in low or "research" in low:
        return "券商研报", "L4"
    if "announcement" in low or "annual" in low or "公告" in doc_type:
        return "一手公告", "L1"
    return "公开资料", "L3"


def build_sources(snapshot: Snapshot) -> dict[str, dict[str, Any]]:
    """按角标顺序把已准入证据映射为 sources.yaml 条目（S1..Sn 对应 [E1]..[En]）。"""
    ev_by_id = {e.evidence_id: e for e in snapshot.evidence if e.admission_status == "admitted"}
    src_by_id = {s.source_id: s for s in snapshot.sources}
    cited: dict[str, list[str]] = {}
    for block in snapshot.blocks:
        ids = set(block.evidence_ids)
        for eid in snapshot.citation_map.values():
            # 渲染模板以 {e:evidence_id} 引用证据；也兼容已渲染的 [E#] 角标
            if f"{{e:{eid}}}" in block.text_template or eid in block.text_template:
                ids.add(eid)
        for eid in ids:
            cited.setdefault(eid, []).append(block.block_id)

    def _marker_no(marker: str) -> int:
        return int(marker[1:]) if marker[1:].isdigit() else 0

    needed = {v.source_evidence_id for v in snapshot.variables if v.source_evidence_id}
    for b in snapshot.blocks:
        needed.update(b.evidence_ids)
    for c in snapshot.claims:
        needed.update(c.support_evidence_ids)
    for h in snapshot.hypotheses:
        needed.update(h.support_evidence_ids)
    for e in snapshot.evidence:
        if "同行估值|" in e.quote:
            needed.add(e.evidence_id)
    ordered = [eid for _, eid in sorted(snapshot.citation_map.items(), key=lambda kv: _marker_no(kv[0])) if eid in needed]
    ordered += [eid for _, eid in sorted(snapshot.citation_map.items(), key=lambda kv: _marker_no(kv[0])) if eid not in needed]
    sources: dict[str, dict[str, Any]] = {}
    for idx, eid in enumerate(ordered, 1):
        ev = ev_by_id.get(eid)
        if ev is None:
            continue
        src = src_by_id.get(ev.source_id)
        doc_type = (src.doc_type if src else ev.doc_type) or ""
        simulated = bool(ev.simulated or (src and src.simulated))
        stype, level = _source_class(ev, doc_type, simulated)
        when = (src.disclosed_at if src and src.disclosed_at else None) or ev.available_at
        sources[f"S{idx}"] = {
            "type": stype,
            "title": (src.title if src else "") or ev.source_id,
            "doc_no": "",
            "date": when.strftime("%Y-%m-%d") if when else "",
            "level": level,
            "locator": _locator_text(ev.locator),
            "quote": ev.quote,
            "quote_type": "数据表" if ev.locator.locator_type == "api_field" else "直接引文",
            "url": (src.url if src else "") or "",
            "cited_at": cited.get(eid, []),
        }
    return sources


def _num(value: Decimal) -> float | int | None:
    try:
        num = float(value)
    except Exception:
        return None
    if num != num or num in (float("inf"), float("-inf")):
        return None
    return int(num) if num == int(num) and abs(num) < 1e15 else num


def build_registry(snapshot: Snapshot, sources: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """把快照中的变量、计算与假设映射为 registry.yaml（唯一真源）。

    未登记三表模型（model 段缺失）时保持缺失：由 B28 如实阻断，不伪造工作簿。
    """
    marker_of = {eid: marker for marker, eid in snapshot.citation_map.items()}
    vars_block: dict[str, dict[str, Any]] = {}

    for var in snapshot.variables:
        if var.provenance == "evidence":
            base_key = var.variable_key.upper()
            key = base_key
            seq = 2
            while key in vars_block:
                key = f"{base_key}_{seq}"
                seq += 1
            marker = marker_of.get(var.source_evidence_id or "")
            src_key = f"S{marker[1:]}" if marker else ""
            level = (sources.get(src_key) or {}).get("level", "L4")
            entry: dict[str, Any] = {
                "value": _num(var.value),
                "unit": var.unit or "",
                "period": var.period or "",
                "source": src_key or (var.source_evidence_id or ""),
                "level": level,
                "value_type": var.value_type,
                "period_type": var.period_type,
                "currency": var.currency,
                "consolidation": var.consolidation or "未注明",
                "label": var.label,
                "alias": [],
                "chapters": [],
            }
            if var.segment:
                entry["segment"] = var.segment
            vars_block[key] = entry

    for var in snapshot.variables:
        if var.provenance != "assumption":
            continue
        base_key = var.variable_key.upper()
        key = base_key
        seq = 2
        while key in vars_block:
            key = f"{base_key}_{seq}"
            seq += 1
        vars_block[key] = {
            "value": _num(var.value),
            "unit": var.unit or "",
            "period": "用户假设",
            "source": "用户假设",
            "level": "ASSUMPTION",
            "alias": [],
            "note": "用户假设：仅用于情景测算，不得写成已发生事实",
        }

    for calc in snapshot.calculations:
        if calc.output is None:
            continue
        key = calc.calc_id.replace("-", "_")
        vars_block[key] = {
            "value": _num(calc.output),
            "unit": calc.unit or "",
            "period": snapshot.as_of.strftime("%Y-%m-%d"),
            "source": "本报告测算",
            "level": "EST",
            "formula": calc.formula,
            "label": calc.label or calc.calc_id,
            "scenario": bool(calc.scenario),
            "alias": [],
            "chapters": [],
        }

    registry: dict[str, Any] = {
        "meta": {
            "ticker": f"{snapshot.subject.market}:{snapshot.subject.ticker}",
            "name": snapshot.subject.name,
            "report_type": "公司深度/首次覆盖",
            "t0_data_cutoff": snapshot.as_of.strftime("%Y-%m-%d"),
            "report_date": snapshot.created_at.strftime("%Y-%m-%d"),
            "registry_version": snapshot.version_id,
            "metric_dictionary_version": METRIC_VERSION,
            "question": snapshot.question,
            "mode": snapshot.mode,
            "rule_version": snapshot.rule_version,
            "skill_version": snapshot.skill_version,
            "source_skill": f"{SKILL_NAME} {SKILL_VERSION}",
        },
        "vars": vars_block,
        "segments": {}, "sotp": {}, "attribution": {},
    }
    return registry


def write_ledgers(
    snapshot: Snapshot,
    out_dir: str | Path,
    registry: dict[str, Any] | None = None,
    sources: dict[str, dict[str, Any]] | None = None,
) -> tuple[Path, Path]:
    import yaml

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    if sources is None:
        sources = build_sources(snapshot)
    if registry is None:
        registry = build_registry(snapshot, sources)
    (out / "metric_dictionary.yaml").write_text(yaml.safe_dump(dictionary(), allow_unicode=True, sort_keys=False), encoding="utf-8")
    reg_path = out / "registry.yaml"
    src_path = out / "sources.yaml"
    reg_path.write_text(yaml.safe_dump(registry, allow_unicode=True, sort_keys=False), encoding="utf-8")
    src_path.write_text(yaml.safe_dump({"sources": sources}, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return reg_path, src_path


# ---------------------------------------------------------------------------
# 门禁执行
# ---------------------------------------------------------------------------


def _group_reasons(blockers: list[dict[str, Any]]) -> list[str]:
    grouped: dict[str, list[str]] = {}
    order: list[str] = []
    for b in blockers:
        code = str(b.get("code") or "GATE")
        msg = str(b.get("msg") or "").strip()
        detail = str(b.get("detail") or "").strip()
        text = f"{msg}（{detail}）" if detail else msg
        if code not in grouped:
            grouped[code] = []
            order.append(code)
        grouped[code].append(text)
    reasons: list[str] = []
    for code in order:
        msgs = grouped[code]
        shown = "；".join(msgs[:3])
        more = f"；等共 {len(msgs)} 项" if len(msgs) > 3 else ""
        reasons.append(f"[{code}] {shown}{more}")
    return reasons


def _warn_lines(warnings: list[dict[str, Any]]) -> list[str]:
    return [f"[{w.get('code', 'WARN')}] {w.get('msg', '')}" for w in warnings[:80]]


def run_formal_gate(snapshot: Snapshot, docx_path: str | Path, out_dir: str | Path) -> dict[str, Any]:
    """对 docx 执行 Skill 2.4 门禁，返回可持久化的门禁结果（status / reasons / details）。"""
    # 子进程 cwd 在 scripts 目录，相对路径会解析错位；统一转绝对路径避免「文件不存在」。
    docx_path = Path(docx_path).resolve()
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    checked_at = _now()
    base: dict[str, Any] = {
        "skill": SKILL_NAME,
        "skill_version": SKILL_VERSION,
        "validator": "validate_report.py",
        "checked_at": checked_at,
        "docx": str(docx_path),
        "artifacts": {},
    }

    if not skill24_available():
        msg = f"Skill {SKILL_VERSION} 校验器不可用：未找到 {validator_path()}"
        return {
            **base,
            "status": "blocked",
            "returncode": None,
            "blocker_count": 1,
            "warn_count": 0,
            "blockers": [{"code": "GATE-UNAVAILABLE", "msg": msg}],
            "warnings": [],
            "reasons": [f"[GATE-UNAVAILABLE] {msg}"],
        }

    sources = build_sources(snapshot)
    registry = build_registry(snapshot, sources)
    # 三表模型（B28）：基础变量齐备时构建并复核五表联动模型，登记 registry.model；缺输入不伪造
    from .skill_model import build_and_verify_model

    model_result = build_and_verify_model(snapshot, out / "models")
    model_meta: dict[str, Any] = {
        "status": model_result.get("status"),
        "reason": model_result.get("reason"),
        "workbook": model_result.get("workbook"),
    }
    if model_result.get("model"):
        registry["model"] = model_result["model"]
    reg_path, src_path = write_ledgers(snapshot, out, registry=registry, sources=sources)
    report_path = out / "gate_report.json"
    if report_path.exists():
        report_path.unlink()
    min_figs = 5 if snapshot.mode == "verify" else 6
    cmd = [
        sys.executable,
        str(validator_path()),
        str(docx_path),
        "--registry", str(reg_path),
        "--sources", str(src_path),
        "--json", str(report_path),
        "--min-figs", str(min_figs),
    ]
    stdout_tail = ""
    stderr_tail = ""
    returncode: int | None = None
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(validator_path().parent),
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=GATE_TIMEOUT_SECONDS,
        )
        returncode = proc.returncode
        stdout_tail = (proc.stdout or "")[-4000:]
        stderr_tail = (proc.stderr or "")[-2000:]
    except Exception as exc:
        stderr_tail = f"{type(exc).__name__}: {exc}"

    blockers: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    cover: dict[str, Any] = {}
    if report_path.exists():
        try:
            data = json.loads(report_path.read_text(encoding="utf-8"))
            blockers = [b for b in (data.get("blocker") or []) if isinstance(b, dict)]
            warnings = [w for w in (data.get("warn") or []) if isinstance(w, dict)]
            cover = data.get("cover") or {}
        except Exception as exc:
            blockers.append({"code": "GATE-ERROR", "msg": f"门禁报告无法解析：{type(exc).__name__}"})
    if returncode not in (0, 1) or not report_path.exists():
        detail = (stderr_tail.strip() or stdout_tail.strip())[:500]
        blockers.append(
            {"code": "GATE-ERROR", "msg": f"校验器异常退出（退出码 {returncode}）", **({"detail": detail} if detail else {})}
        )

    # 文档结构通过不代表研究任务已产出。禁止仅有自动图表的空报告正式交付。
    if snapshot.mode == "coverage" and not any(
        c.verification_status == "verified" and c.support_evidence_ids for c in snapshot.claims
    ):
        blockers.append({"code": "RESEARCH", "msg": "没有已核验且带证据的研究论断，请先补跑分析任务"})
    if snapshot.check_status != "passed":
        blockers.append({"code": "CHECK", "msg": "工作底稿基础检查未通过"})
    status = "passed" if (returncode == 0 and not blockers) else "blocked"
    reasons = _group_reasons(blockers)
    return {
        **base,
        "status": status,
        "returncode": returncode,
        "blocker_count": len(blockers),
        "warn_count": len(warnings),
        "blockers": blockers[:120],
        "warnings": warnings[:120],
        "reasons": reasons,
        "warn_lines": _warn_lines(warnings),
        "cover": cover,
        "stdout_tail": stdout_tail[-2000:],
        "stderr_tail": stderr_tail[-1000:],
        "artifacts": {
            "registry": str(reg_path),
            "sources": str(src_path),
            "report_json": str(report_path),
            "docx": str(docx_path),
            **({"model_workbook": model_meta["workbook"]} if model_meta.get("workbook") else {}),
        },
        "model": model_meta,
    }
