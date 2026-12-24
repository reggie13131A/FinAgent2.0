"""第四阶段 V0.4：基金披露筛选与一层穿透。

本模块只负责「截止日可用的基金披露」以及精确穿透汇总：
- 报告期结束日与实际可用时间都不晚于研究截止日的记录才会被使用；
- 同一基金优先最近报告期，同一期取截止时已公开的最新修订；
- 只有公开日期没有时分时，按下一个交易日开盘后可用（保守假设）；
- 权重必须为净资产口径、非负、有限且合计不超过 1；
- 只展开一层，非股票行、基金内部现金与无法识别余额全部计入未识别。
真实公开披露源尚未接入时，使用 fixtures/fund_disclosures.json 的演示披露。
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path

from .portfolio import _canonical_key, _dec_str, _normalize_symbol
from .risk import SESSION_CLOSE, SH_TZ, PortfolioError

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STORE_PATH = PROJECT_ROOT / "fixtures" / "fund_disclosures.json"
MAX_CODES = 30
OPEN_TIME = time(9, 30)


def is_fund_code(symbol: str) -> bool:
    """场内 ETF/基金代码：沪市 5 开头、深市 1 开头；DEMO02 为演示基金。"""
    s = str(symbol or "").strip().upper()
    if len(s) == 8 and s[:2] in ("SH", "SZ", "BJ") and s[2:].isdigit():
        s = s[2:]
    if s == "DEMO02":
        return True
    return len(s) == 6 and s.isdigit() and s[0] in ("5", "1")


def is_stock_symbol(symbol: str) -> bool:
    """可识别的股票代码；ETF/基金、衍生品和非股票行不算股票。"""
    s = str(symbol or "").strip().upper()
    if len(s) == 8 and s[:2] in ("SH", "SZ", "BJ") and s[2:].isdigit():
        s = s[2:]
    if s in ("DEMO", "DEMO01"):
        return True
    return len(s) == 6 and s.isdigit() and s[0] in ("0", "3", "4", "6", "8", "9")


def _load_store(store) -> dict:
    if isinstance(store, dict):
        return store
    path = Path(store) if store else DEFAULT_STORE_PATH
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("invalid store")
        return data
    except Exception as exc:  # noqa: BLE001 - 统一转业务错误
        raise PortfolioError(503, "DATA_UNAVAILABLE", "基金披露数据暂时不可用") from exc


def _cutoff_instant(as_of) -> tuple[date, datetime]:
    text = str(as_of or "").strip()
    if not text:
        raise PortfolioError(422, "INVALID_INPUT", "缺少研究截止日")
    try:
        if len(text) == 10:
            d = date.fromisoformat(text)
            return d, datetime.combine(d, SESSION_CLOSE, tzinfo=SH_TZ)
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=SH_TZ)
        dt = dt.astimezone(SH_TZ)
        return dt.date(), dt
    except ValueError as exc:
        raise PortfolioError(422, "INVALID_INPUT", "研究截止日格式不对") from exc


def _parse_date_text(value) -> date | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if len(text) < 10:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _parse_published(value) -> tuple[str, date | datetime] | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        if len(text) == 10:
            return "date", date.fromisoformat(text)
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=SH_TZ)
        return "datetime", dt.astimezone(SH_TZ)
    except ValueError:
        return None


def _next_trading_day(d: date, provider, cache: dict[date, date]) -> date:
    if d in cache:
        return cache[d]
    nxt: date | None = None
    if provider is not None:
        try:
            dates = provider.trading_dates(d + timedelta(days=1), d + timedelta(days=21))
            for item in dates:
                if isinstance(item, datetime):
                    item = item.date()
                if isinstance(item, date) and item > d:
                    nxt = item
                    break
        except Exception:  # noqa: BLE001 - 日历不可用时退化为工作日
            nxt = None
    if nxt is None:
        cur = d + timedelta(days=1)
        while cur.weekday() >= 5:
            cur += timedelta(days=1)
        nxt = cur
    cache[d] = nxt
    return nxt


def _availability(
    parsed: tuple[str, date | datetime], provider, cache: dict[date, date]
) -> tuple[datetime, str | None]:
    kind, value = parsed
    if kind == "date":
        assert isinstance(value, date)
        nxt = _next_trading_day(value, provider, cache)
        return datetime.combine(nxt, OPEN_TIME, tzinfo=SH_TZ), "next_trading_day_open"
    assert isinstance(value, datetime)
    return value, None


def _validate_record(record: dict) -> tuple[dict | None, str | None]:
    basis = str(record.get("weight_basis", "")).strip().lower()
    if basis not in ("净资产", "net_assets", "net assets", "net asset"):
        return None, "权重口径不一致（不是净资产口径）"
    raw_items = record.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        return None, "没有可识别的股票明细"
    rows: list[tuple[str, str | None, Decimal]] = []
    total = Decimal(0)
    for row in raw_items:
        if not isinstance(row, dict):
            return None, "披露明细格式不对"
        sym = row.get("symbol")
        if not isinstance(sym, str) or not sym.strip():
            return None, "披露明细缺少证券代码"
        try:
            weight = Decimal(str(row.get("weight")))
        except (InvalidOperation, ValueError, TypeError):
            return None, "披露权重不是有效数字"
        if not weight.is_finite() or weight < 0:
            return None, "披露权重非有限或含负权重"
        total += weight
        rows.append((sym.strip().upper(), row.get("name"), weight))
    if total > Decimal("1"):
        return None, "披露权重合计大于 1"

    merged: dict[str, Decimal] = {}
    names: dict[str, str] = {}
    for sym, name, weight in rows:
        key = _canonical_key(sym)
        if not is_stock_symbol(key):
            continue  # 其他基金、衍生品、无法对应股票代码的行归入未识别
        merged[key] = merged.get(key, Decimal(0)) + weight
        if isinstance(name, str) and name.strip() and key not in names:
            names[key] = name.strip()
    if not merged:
        return None, "没有可识别的股票明细"
    identified = sum(merged.values(), Decimal(0))
    items = [
        {"symbol": key, "name": names.get(key, key), "weight": _dec_str(weight)}
        for key, weight in sorted(merged.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    return {"items": items, "identified_weight": identified}, None


def _select_record(
    records_by_fund: dict[str, list[dict]],
    fund: str,
    cutoff_date: date,
    cutoff_dt: datetime,
    provider,
    cache: dict[date, date],
):
    candidates = []
    for record in records_by_fund.get(fund, []):
        report_end = _parse_date_text(record.get("report_end"))
        if report_end is None or report_end > cutoff_date:
            continue
        published = _parse_published(record.get("published_at"))
        if published is None:
            continue  # 公开日缺失的记录不用
        available_at, assumption = _availability(published, provider, cache)
        if available_at > cutoff_dt:
            continue
        rid = str(record.get("id") or "")
        candidates.append((report_end, available_at, rid, record, assumption))
    if not candidates:
        return None
    candidates.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
    report_end, available_at, _rid, record, assumption = candidates[0]
    return {
        "record": record,
        "report_end": report_end.isoformat(),
        "available_at": available_at,
        "assumption": assumption,
    }


def _fund_entry(fund: str, selected) -> dict:
    base = {
        "fund": fund,
        "status": "unknown",
        "fund_name": fund,
        "report_end": None,
        "published_at": None,
        "available_at": None,
        "availability_assumption": None,
        "source": None,
        "weight_basis": None,
        "items": [],
        "identified_weight": "0.00",
        "reason": None,
    }
    if selected is None:
        base["reason"] = "没有在截止日之前公开的可用披露"
        return base
    record = selected["record"]
    base.update(
        {
            "fund_name": str(record.get("fund_name") or fund),
            "report_end": selected["report_end"],
            "published_at": record.get("published_at"),
            "available_at": selected["available_at"].isoformat(),
            "availability_assumption": selected["assumption"],
            "source": record.get("source"),
            "weight_basis": record.get("weight_basis"),
        }
    )
    validated, reason = _validate_record(record)
    if validated is None:
        base["reason"] = reason
        return base
    base["status"] = "ok"
    base["items"] = validated["items"]
    base["identified_weight"] = _dec_str(validated["identified_weight"])
    return base


def load_disclosures(
    etf_codes, as_of, provider=None, store=None
) -> dict:
    """返回截止日可用的基金披露（只含基金类代码）。"""
    if not isinstance(etf_codes, list):
        raise PortfolioError(422, "INVALID_INPUT", "基金代码列表格式不对")
    if len(etf_codes) > MAX_CODES:
        raise PortfolioError(422, "INVALID_INPUT", f"最多同时查询 {MAX_CODES} 只基金")
    codes: list[str] = []
    seen: set[str] = set()
    for raw in etf_codes:
        sym = _normalize_symbol(raw)
        key = _canonical_key(sym)
        if key in seen:
            continue
        seen.add(key)
        codes.append(key)

    cutoff_date, cutoff_dt = _cutoff_instant(as_of)
    data = _load_store(store)
    records = data.get("records") or []
    if not isinstance(records, list):
        raise PortfolioError(503, "DATA_UNAVAILABLE", "基金披露数据格式不对")

    # 同一唯一行标识重复出现时先按 id 去重
    by_id: dict[str, dict] = {}
    for i, rec in enumerate(records):
        if not isinstance(rec, dict):
            continue
        rid = str(rec.get("id") or "").strip() or f"__noid_{i}"
        if rid in by_id:
            continue
        by_id[rid] = rec

    by_fund: dict[str, list[dict]] = defaultdict(list)
    for rec in by_id.values():
        raw_fund = rec.get("fund")
        if not isinstance(raw_fund, str) or not raw_fund.strip():
            continue
        try:
            fund_key = _canonical_key(_normalize_symbol(raw_fund))
        except PortfolioError:
            continue
        by_fund[fund_key].append(rec)

    funds: dict[str, dict] = {}
    cache: dict[date, date] = {}
    for code in codes:
        if code not in by_fund and not is_fund_code(code):
            continue  # 普通股票：不需要穿透
        selected = _select_record(by_fund, code, cutoff_date, cutoff_dt, provider, cache)
        funds[code] = _fund_entry(code, selected)

    return {
        "as_of": str(as_of),
        "cutoff": cutoff_dt.isoformat(),
        "source": data.get("source", "fixture"),
        "notice": data.get("notice", ""),
        "industry_effective_date": data.get("industry_effective_date"),
        "industry_map": data.get("industry_map") or {},
        "funds": funds,
    }


# ---------------------------------------------------------------------------
# 组合方案与一层穿透的精确实现（Fraction），供后端测试与核对
# ---------------------------------------------------------------------------

def build_plans(
    positions: dict[str, int], cash_cny: int, symbol: str, amount_cny: int
) -> list[dict]:
    """S0：生成 不买 / 买一半 / 买全部 三种去重方案，保持账户总额不变。"""
    if isinstance(cash_cny, bool) or not isinstance(cash_cny, int) or cash_cny < 0:
        raise ValueError("现金必须是非负整数元")
    if isinstance(amount_cny, bool) or not isinstance(amount_cny, int):
        raise ValueError("买入金额必须是整数元")
    if amount_cny < 0 or amount_cny > cash_cny:
        raise ValueError("买入金额必须在 0 与可用现金之间")
    clean: dict[str, int] = {}
    for raw, value in positions.items():
        sym = _canonical_key(_normalize_symbol(raw))
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError("持仓市值必须是非负整数元")
        clean[sym] = clean.get(sym, 0) + value
    cand = _canonical_key(_normalize_symbol(symbol))
    cash = int(cash_cny)
    total = cash + sum(clean.values())
    if total <= 0:
        raise ValueError("账户总额必须大于 0")
    amounts = sorted({0, amount_cny // 2, amount_cny})
    plans = []
    for s in amounts:
        pos = dict(clean)
        pos[cand] = pos.get(cand, 0) + s
        plans.append(
            {
                "amount_cny": s,
                "positions": pos,
                "cash_cny": cash - s,
                "total_cny": total,
            }
        )
    return plans


def look_through(plan: dict, disclosures: dict, industry_map: dict | None = None) -> dict:
    """S2：把基金市值拆到一层股票、行业和未识别余额（精确 Fraction）。"""
    positions = plan.get("positions") or {}
    cash = Fraction(int(plan.get("cash_cny", 0)))
    total = Fraction(int(plan.get("total_cny", int(cash) + sum(positions.values()))))
    if total <= 0:
        raise ValueError("账户总额必须大于 0")

    funds_map = (disclosures or {}).get("funds") or {}
    mapping = industry_map if industry_map is not None else (disclosures or {}).get("industry_map") or {}
    industries = {
        _canonical_key(str(k)): str(v).strip()
        for k, v in mapping.items()
        if isinstance(v, str) and v.strip()
    }

    direct: dict[str, Fraction] = defaultdict(Fraction)
    indirect: dict[str, Fraction] = defaultdict(Fraction)
    unknown = Fraction(0)
    unknown_funds = Fraction(0)
    unknown_other = Fraction(0)
    total_funds = Fraction(0)
    identified_funds = Fraction(0)
    details: list[dict] = []
    warnings: list[str] = []

    for raw_sym, raw_value in positions.items():
        if isinstance(raw_value, bool) or not isinstance(raw_value, int) or raw_value < 0:
            raise ValueError("持仓市值必须是非负整数元")
        sym = _canonical_key(_normalize_symbol(raw_sym))
        value = Fraction(raw_value)
        if value == 0:
            continue
        entry = funds_map.get(sym)
        fund_like = entry is not None or is_fund_code(sym)
        if fund_like:
            total_funds += value
            if entry is None or entry.get("status") != "ok":
                reason = (entry or {}).get("reason") or "没有可用的基金披露"
                unknown += value
                unknown_funds += value
                details.append(
                    {
                        "fund": sym,
                        "fund_name": (entry or {}).get("fund_name") or sym,
                        "fund_value": value,
                        "status": "unknown",
                        "reason": reason,
                        "contributions": [],
                    }
                )
                warnings.append(f"{sym} 间接持仓未知：{reason}")
                continue

            raw_items = entry.get("items") or []
            row_sum = Fraction(0)
            recognized_sum = Fraction(0)
            contributions: list[tuple[str, str, Fraction]] = []
            valid = True
            for item in raw_items:
                if not isinstance(item, dict):
                    valid = False
                    break
                try:
                    weight = Fraction(str(item.get("weight")))
                except (ValueError, ZeroDivisionError, TypeError):
                    valid = False
                    break
                if weight < 0:
                    valid = False
                    break
                row_sum += weight
                item_sym = _canonical_key(str(item.get("symbol") or ""))
                if is_stock_symbol(item_sym):
                    recognized_sum += weight
                    contributions.append(
                        (item_sym, str(item.get("name") or item_sym), weight)
                    )
            if not valid or row_sum > 1 or recognized_sum <= 0:
                reason = "披露权重异常或没有可识别的股票明细"
                unknown += value
                unknown_funds += value
                details.append(
                    {
                        "fund": sym,
                        "fund_name": entry.get("fund_name") or sym,
                        "fund_value": value,
                        "status": "unknown",
                        "reason": reason,
                        "contributions": [],
                    }
                )
                warnings.append(f"{sym} 间接持仓未知：{reason}")
                continue

            identified_funds += value * recognized_sum
            contrib_details = []
            for item_sym, item_name, weight in contributions:
                amount = value * weight
                indirect[item_sym] += amount
                contrib_details.append(
                    {
                        "symbol": item_sym,
                        "name": item_name,
                        "weight": weight,
                        "amount": amount,
                        "report_end": entry.get("report_end"),
                        "published_at": entry.get("published_at"),
                        "available_at": entry.get("available_at"),
                        "availability_assumption": entry.get("availability_assumption"),
                        "source": entry.get("source"),
                    }
                )
            remainder = value * (1 - recognized_sum)
            unknown += remainder
            unknown_funds += remainder
            details.append(
                {
                    "fund": sym,
                    "fund_name": entry.get("fund_name") or sym,
                    "fund_value": value,
                    "status": "ok",
                    "report_end": entry.get("report_end"),
                    "published_at": entry.get("published_at"),
                    "available_at": entry.get("available_at"),
                    "availability_assumption": entry.get("availability_assumption"),
                    "source": entry.get("source"),
                    "weight_basis": entry.get("weight_basis"),
                    "identified_weight": recognized_sum,
                    "contributions": contrib_details,
                    "unrecognized_value": remainder,
                    "reason": None,
                }
            )
        elif is_stock_symbol(sym):
            direct[sym] += value
        else:
            unknown += value
            unknown_other += value
            unknown_funds += 0
            warnings.append(f"{sym} 无法识别为股票或基金，金额计入未识别")

    codes = sorted(set(direct) | set(indirect))
    by_stock = {code: direct.get(code, Fraction(0)) + indirect.get(code, Fraction(0)) for code in codes}
    by_industry: dict[str, Fraction] = defaultdict(Fraction)
    industry_unknown = Fraction(0)
    for code, amount in by_stock.items():
        industry = industries.get(code)
        if industry:
            by_industry[industry] += amount
        else:
            industry_unknown += amount

    checks = [
        sum(by_stock.values(), Fraction(0)) + unknown + cash,
        sum(by_industry.values(), Fraction(0)) + industry_unknown + unknown + cash,
    ]
    if any(abs(item - total) > Fraction(1, 10**6) for item in checks):
        raise ValueError("金额合计校验失败")

    return {
        "direct": dict(direct),
        "indirect": dict(indirect),
        "by_stock": by_stock,
        "by_industry": dict(by_industry),
        "industry_unknown": industry_unknown,
        "unknown_cny": unknown,
        "unknown_fund_cny": unknown_funds,
        "unknown_other_cny": unknown_other,
        "cash_cny": cash,
        "total_cny": total,
        "fund_coverage": (identified_funds / total_funds) if total_funds > 0 else None,
        "stock_coverage": (sum(by_stock.values(), Fraction(0)) / total),
        "details": details,
        "warnings": warnings,
    }
