"""从冻结快照提取同口径实绩与单独上传的同行数据。"""
from datetime import date
from decimal import Decimal, InvalidOperation
import re


def financial_periods(snapshot):
    admitted = {e.evidence_id: e for e in snapshot.evidence
                if e.admission_status == "admitted" and e.company == snapshot.subject.ticker
                and e.available_at and e.available_at <= snapshot.as_of and not e.simulated}
    periods = {}
    conflicts = set()
    for v in snapshot.variables:
        ev = admitted.get(v.source_evidence_id)
        if (not ev or v.provenance != "evidence" or v.value_type != "actual" or v.segment
                or v.unit != "元" or v.currency != "CNY" or v.consolidation != "合并"
                or not v.period or v.period != ev.period or not v.value.is_finite()
                or not re.fullmatch(r"20[0-9]{2}-(03-31|06-30|09-30|12-31)", v.period)):
            continue
        key = v.variable_key.removesuffix("_cny")
        stock = key in {"total_assets", "monetary_funds", "total_liabilities", "total_equity"}
        expected = "point_in_time" if stock else ("annual" if v.period.endswith("12-31") else "cumulative")
        if v.period_type != expected:
            continue
        row = periods.setdefault(v.period, {})
        if key in row and row[key].value != v.value:
            conflicts.add((v.period, key))
        row[key] = v
    for period, key in conflicts:
        periods[period].pop(key)
    return dict(sorted(periods.items()))


def peer_table(snapshot):
    groups = {}
    for e in snapshot.evidence:
        if (e.admission_status != "admitted" or e.simulated or not e.available_at
                or e.available_at > snapshot.as_of or e.evidence_id not in snapshot.citation_map.values()
                or e.locator.locator_type != "text_span"):
            continue
        for line in e.quote.splitlines():
            if not line.startswith("同行估值|"):
                continue
            try:
                _, target, code, name, market, year, notice, cap, rev, cost, profit, source = line.split("|")
                if (target != snapshot.subject.ticker or code == target or not re.fullmatch(r"[0-9]{6}", code)
                        or not re.fullmatch(r"[一-龥A-Za-z0-9]{2,16}", name) or "https://" not in source
                        or not year.endswith("-12-31")
                        or not date.fromisoformat(year) < date.fromisoformat(notice)
                        <= date.fromisoformat(market) <= snapshot.as_of.date()):
                    continue
                if not all(re.fullmatch(r"-?[0-9]{1,18}([.][0-9]{1,6})?", x) for x in (cap, rev, cost, profit)):
                    continue
                m, r, c, p = map(Decimal, (cap, rev, cost, profit))
                if min(m, r, p) <= 0 or c < 0:
                    continue
                row = [name, code, f"{m/p:.2f}", f"{m/r:.2f}", f"{100*(1-c/r):.2f}%"]
                group = groups.setdefault((market, year), {})
                if code in group and group[code][0] != row:
                    return None
                group[code] = (row, e.evidence_id)
            except (ValueError, InvalidOperation):
                continue
    for dates, group in sorted(groups.items(), reverse=True):
        # 门禁 B13 要求可比公司表「≤3 家」即可，≥1 家同行估值即生成表格。
        if len(group) >= 1:
            return dates, [x[0] for x in group.values()], sorted({x[1] for x in group.values()})
