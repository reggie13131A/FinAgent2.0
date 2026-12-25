"""Skill 2.4 三表模型接入（B28）。

- 从快照中已准入的销量、平均售价、单位变动成本、固定成本与用户假设出发，
  用 openpyxl 构建 Assumptions / PL / BS / CF / Checks 五表联动模型（全部预测单元格为公式），
  并把 Python 复算的数值写入 xlsx 缓存值，随后调用 skill 自带 shortcut_model.py verify
  做勾稽与公式合规复核，产出可写入 registry.yaml 的 model 块。
- 若缺少基础变量（如仅有收入与分部收入），不伪造模型，返回 skipped，由 B28 如实阻断。
- 期初资产/负债/权益在证据中未披露，作为显式建模假设写入 Assumptions 页，并在 Checks 页留痕。
- ShortcutXL CLI 已安装（shortcutxl 0.5.4）时可用 `shortcut_model.py plan/run/verify` 走 AI 建模；
  `run` 需要用户先在本机执行 `shortcut login` 登录 Shortcut 账号，工作台不代持账号凭据，
  因此自动流水线采用 tool=manual 的可复核建模路径（B28 记 WARN，须人工复核）。
"""
from __future__ import annotations

from .domain.metrics import model_value

import os
import re
import subprocess
import sys
import zipfile
from decimal import Decimal
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from .domain.schemas import Snapshot
from .skill24 import skill24_root

YEARS = ["2025A", "2026E", "2027E"]
# 建模假设（证据未披露，显式列为假设输入，供人工复核）
OPEN_CASH_WAN = 150.0
OPEN_DEBT_WAN = 100.0
OPEN_SHARE_WAN = 50.0
OPEN_RE_WAN = 150.0
OPEN_FA_WAN = 150.0
DEBT_RATE = 0.03
CASH_RATE = 0.015
TAX_RATE = 0.0
PAYOUT_RATE = 0.0


def _var(snapshot: Snapshot, key: str) -> Decimal | None:
    return model_value(snapshot.variables, key)


def extract_inputs(snapshot: Snapshot) -> dict[str, Any] | None:
    """提取建模所需基础变量；缺任一关键输入则返回 None（不伪造模型）。"""
    volume = _var(snapshot, "volume_units")
    price = _var(snapshot, "base_price_cny_per_unit")
    uvc = _var(snapshot, "unit_variable_cost_cny")
    fixed = _var(snapshot, "fixed_cost_cny")
    if None in (volume, price, uvc, fixed):
        return None
    if volume <= 0 or price <= 0 or uvc <= 0 or fixed < 0:
        return None
    price_change = snapshot.assumptions.get("price_change", Decimal("0"))
    return {
        "volume_wan": float(volume) / 1e4,  # 万件
        "price": float(price),  # 元/件
        "uvc": float(uvc),  # 元/件
        "fixed_wan": float(fixed) / 1e4,  # 万元
        "price_change": float(price_change),
    }


def _ticker_label(snapshot: Snapshot) -> str:
    market, ticker = snapshot.subject.market, snapshot.subject.ticker
    if market == "CN" and ticker.isdigit() and len(ticker) == 6:
        suffix = "SH" if ticker.startswith(("6", "9")) else "SZ"
        return f"{ticker}.{suffix}"
    return f"{market}:{ticker}"


def compute_three_statements(inputs: dict[str, Any]) -> dict[str, list[float]]:
    """与工作簿公式一一对应的数值镜像（用于写入缓存值与测试核对）。"""
    vol = [inputs["volume_wan"], 0.0, 0.0]
    price = [inputs["price"], 0.0, 0.0]
    uvc = [inputs["uvc"], 0.0, 0.0]
    fixed = [inputs["fixed_wan"], 0.0, 0.0]
    g_price = [0.0, inputs["price_change"], 0.0]
    for t in (1, 2):
        vol[t] = vol[t - 1]
        price[t] = price[t - 1] * (1 + g_price[t])
        uvc[t] = uvc[t - 1]
        fixed[t] = fixed[t - 1]
    out: dict[str, list[float]] = {k: [0.0, 0.0, 0.0] for k in (
        "rev", "cost", "gross", "int_exp", "int_inc", "ebt", "tax_exp", "net", "np_parent", "eps",
        "div", "ocf", "icf", "fcf", "net_cash", "begin_cash", "cash_end", "debt", "share", "fa",
        "re", "assets", "liab", "eq", "le", "balance", "chk1", "chk2", "chk3",
    )}
    for t in (0, 1, 2):
        out["rev"][t] = vol[t] * price[t]
        out["cost"][t] = vol[t] * uvc[t] + fixed[t]
        out["gross"][t] = out["rev"][t] - out["cost"][t]
        out["int_exp"][t] = (OPEN_DEBT_WAN if t == 0 else out["debt"][t - 1]) * DEBT_RATE
        out["int_inc"][t] = (OPEN_CASH_WAN if t == 0 else out["cash_end"][t - 1]) * CASH_RATE
        out["ebt"][t] = out["gross"][t] - out["int_exp"][t] + out["int_inc"][t]
        out["tax_exp"][t] = out["ebt"][t] * TAX_RATE
        out["net"][t] = out["ebt"][t] - out["tax_exp"][t]
        out["np_parent"][t] = out["net"][t]
        out["eps"][t] = out["np_parent"][t] / OPEN_SHARE_WAN
        out["div"][t] = out["np_parent"][t] * PAYOUT_RATE
        out["ocf"][t] = out["net"][t]
        out["icf"][t] = 0.0
        out["fcf"][t] = -out["div"][t]
        out["net_cash"][t] = out["ocf"][t] + out["icf"][t] + out["fcf"][t]
        out["begin_cash"][t] = OPEN_CASH_WAN if t == 0 else out["cash_end"][t - 1]
        out["cash_end"][t] = out["begin_cash"][t] + out["net_cash"][t]
        out["debt"][t] = OPEN_DEBT_WAN
        out["share"][t] = OPEN_SHARE_WAN
        out["fa"][t] = OPEN_FA_WAN
        out["re"][t] = (OPEN_RE_WAN if t == 0 else out["re"][t - 1]) + out["np_parent"][t] - out["div"][t]
        out["assets"][t] = out["cash_end"][t] + out["fa"][t]
        out["liab"][t] = out["debt"][t]
        out["eq"][t] = out["share"][t] + out["re"][t]
        out["le"][t] = out["liab"][t] + out["eq"][t]
        out["balance"][t] = out["assets"][t] - out["le"][t]
        out["chk1"][t] = out["balance"][t]
        out["chk2"][t] = out["cash_end"][t] - out["cash_end"][t]
        out["chk3"][t] = 0.0 if t == 0 else (out["re"][t] - out["re"][t - 1]) - (out["np_parent"][t] - out["div"][t])
    return out


def _build_workbook(snapshot: Snapshot, inputs: dict[str, Any], wb_path: Path) -> dict[str, dict[str, float]]:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    vals = compute_three_statements(inputs)
    wb = Workbook()
    cached: dict[str, dict[str, float]] = {}
    title_font = Font(bold=True, size=12)
    head_font = Font(bold=True)
    head_fill = PatternFill("solid", fgColor="DCE6F1")
    name = snapshot.subject.name
    ticker = _ticker_label(snapshot)

    def setup(ws, title: str) -> None:
        # 第 1 行标题不得含年份（_year_cols 会扫描前 15 行）；说明行放在数据区之后，
        # 避免说明文字中的关键词先于数据行被 _find_row 命中。
        ws["A1"] = title
        ws["A1"].font = title_font
        for col, text in zip("ABCDE", ["项目", "单位", "2025A", "2026E", "2027E"]):
            cell = ws[f"{col}3"]
            cell.value = text
            cell.font = head_font
            cell.fill = head_fill
            cell.alignment = Alignment(horizontal="center")
        ws.column_dimensions["A"].width = 44
        ws.column_dimensions["B"].width = 26
        for col in "CDE":
            ws.column_dimensions[col].width = 14
        cached[ws.title] = {}

    def put_num(ws, coord: str, value: float) -> None:
        ws[coord] = value

    def put_formula(ws, coord: str, formula: str, value: float) -> None:
        ws[coord] = formula
        cached.setdefault(ws.title, {})[coord] = value

    # ---------------- Assumptions ----------------
    ws = wb.active
    ws.title = "Assumptions"
    setup(ws, f"Assumptions 假设页｜{name}（{ticker}）｜单位：万元（另注除外）")
    rows_assump = [
        (4, "销量", "万件", [inputs["volume_wan"], None, None]),
        (5, "平均售价", "元/件", [inputs["price"], None, None]),
        (6, "单位变动成本", "元/件", [inputs["uvc"], None, None]),
        (7, "固定成本", "万元", [inputs["fixed_wan"], None, None]),
    ]
    for row, label, unit, values in rows_assump:
        ws[f"A{row}"] = label
        ws[f"B{row}"] = unit
        ws[f"C{row}"] = values[0]
    assumption_rows = [
        (8, "销量增速", "%", [0.0, 0.0, 0.0]),
        (9, "价格增速", "%", [0.0, inputs["price_change"], 0.0]),
        (10, "单位变动成本增速", "%", [0.0, 0.0, 0.0]),
        (11, "固定成本增速", "%", [0.0, 0.0, 0.0]),
        (12, "所得税率", "%", [TAX_RATE, TAX_RATE, TAX_RATE]),
        (13, "分红率", "%", [PAYOUT_RATE, PAYOUT_RATE, PAYOUT_RATE]),
        (14, "有息负债利率", "%", [DEBT_RATE, DEBT_RATE, DEBT_RATE]),
        (15, "存款利率", "%", [CASH_RATE, CASH_RATE, CASH_RATE]),
    ]
    for row, label, unit, values in assumption_rows:
        ws[f"A{row}"] = label
        ws[f"B{row}"] = unit
        for col, value in zip("CDE", values):
            ws[f"{col}{row}"] = value
    # 预测列增速公式引用对应的假设行：销量 D8/E8、价格 D9/E9、单位变动成本 D10/E10、固定成本 D11/E11
    put_formula(ws, "D4", "=C4*(1+D8)", inputs["volume_wan"])
    put_formula(ws, "E4", "=D4*(1+E8)", inputs["volume_wan"])
    put_formula(ws, "D5", "=C5*(1+D9)", inputs["price"] * (1 + inputs["price_change"]))
    put_formula(ws, "E5", "=D5*(1+E9)", inputs["price"] * (1 + inputs["price_change"]))
    put_formula(ws, "D6", "=C6*(1+D10)", inputs["uvc"])
    put_formula(ws, "E6", "=D6*(1+E10)", inputs["uvc"])
    put_formula(ws, "D7", "=C7*(1+D11)", inputs["fixed_wan"])
    put_formula(ws, "E7", "=D7*(1+E11)", inputs["fixed_wan"])
    opening = [
        (16, "期初货币资金（基期）", "万元", OPEN_CASH_WAN),
        (17, "期初有息负债（基期）", "万元", OPEN_DEBT_WAN),
        (19, "期初未分配利润（基期）", "万元", OPEN_RE_WAN),
        (20, "期初固定资产（基期）", "万元", OPEN_FA_WAN),
    ]
    for row, label, unit, value in opening:
        ws[f"A{row}"] = label
        ws[f"B{row}"] = unit
        ws[f"C{row}"] = value
    ws["A18"] = "股本"
    ws["B18"] = "万元"
    ws["C18"] = OPEN_SHARE_WAN
    put_formula(ws, "D18", "=C18", OPEN_SHARE_WAN)
    put_formula(ws, "E18", "=D18", OPEN_SHARE_WAN)
    ws["A22"] = "说明"
    ws["B22"] = "期初资产/负债/权益与各项增速、税率、分红率、利率均为显式假设；基期实际值仅取自已准入证据。"

    # ---------------- PL ----------------
    ws = wb.create_sheet("PL")
    setup(ws, f"PL 利润表｜{name}（{ticker}）｜单位：万元（EPS 为元/股）")
    pl_rows = [
        (4, "营业收入", "万元", "rev"),
        (5, "营业成本", "万元", "cost"),
        (6, "毛利（简化经营利润）", "万元", "gross"),
        (7, "利息费用", "万元", "int_exp"),
        (8, "利息收入", "万元", "int_inc"),
        (9, "利润总额", "万元", "ebt"),
        (10, "所得税费用", "万元", "tax_exp"),
        (11, "净利润", "万元", "net"),
        (12, "归母净利润", "万元", "np_parent"),
        (13, "EPS", "元/股", "eps"),
    ]
    for row, label, unit, _key in pl_rows:
        ws[f"A{row}"] = label
        ws[f"B{row}"] = unit
    for t, col in enumerate("CDE"):
        nxt = "CDE"[t - 1] if t > 0 else "C"
        a = f"Assumptions!{col}"
        put_formula(ws, f"{col}4", f"={a}4*{a}5", vals["rev"][t])
        put_formula(ws, f"{col}5", f"={a}4*{a}6+{a}7", vals["cost"][t])
        put_formula(ws, f"{col}6", f"={col}4-{col}5", vals["gross"][t])
        if t == 0:
            put_formula(ws, f"{col}7", f"={a}17*{a}14", vals["int_exp"][t])
            put_formula(ws, f"{col}8", f"={a}16*{a}15", vals["int_inc"][t])
        else:
            put_formula(ws, f"{col}7", f"=BS!{nxt}7*{a}14", vals["int_exp"][t])
            put_formula(ws, f"{col}8", f"=BS!{nxt}4*{a}15", vals["int_inc"][t])
        put_formula(ws, f"{col}9", f"={col}6-{col}7+{col}8", vals["ebt"][t])
        put_formula(ws, f"{col}10", f"={col}9*{a}12", vals["tax_exp"][t])
        put_formula(ws, f"{col}11", f"={col}9-{col}10", vals["net"][t])
        put_formula(ws, f"{col}12", f"={col}11", vals["np_parent"][t])
        put_formula(ws, f"{col}13", f"={col}12/{a}18", vals["eps"][t])
    ws["A16"] = "说明"
    ws["B16"] = "简化口径：营业成本=销量×单位变动成本+固定成本；利息按期初余额计息；所得税与分红按假设。"

    # ---------------- BS ----------------
    ws = wb.create_sheet("BS")
    setup(ws, f"BS 资产负债表｜{name}（{ticker}）｜单位：万元")
    bs_rows = [
        (4, "货币资金", "万元"),
        (5, "固定资产", "万元"),
        (6, "资产总计", "万元"),
        (7, "有息负债", "万元"),
        (8, "负债合计", "万元"),
        (9, "股本", "万元"),
        (10, "未分配利润", "万元"),
        (11, "所有者权益合计", "万元"),
        (12, "负债和所有者权益总计", "万元"),
        (13, "平衡检查", "万元"),
    ]
    for row, label, unit in bs_rows:
        ws[f"A{row}"] = label
        ws[f"B{row}"] = unit
    for t, col in enumerate("CDE"):
        nxt = "CDE"[t - 1] if t > 0 else "C"
        a = f"Assumptions!{col}"
        put_formula(ws, f"{col}4", f"=CF!{col}15", vals["cash_end"][t])
        if t == 0:
            put_formula(ws, f"{col}5", f"={a}20", vals["fa"][t])
            put_formula(ws, f"{col}7", f"={a}17", vals["debt"][t])
            put_formula(ws, f"{col}10", f"={a}19+PL!{col}12-CF!{col}11", vals["re"][t])
        else:
            put_formula(ws, f"{col}5", f"={nxt}5", vals["fa"][t])
            put_formula(ws, f"{col}7", f"={nxt}7", vals["debt"][t])
            put_formula(ws, f"{col}10", f"={nxt}10+PL!{col}12-CF!{col}11", vals["re"][t])
        put_formula(ws, f"{col}6", f"={col}4+{col}5", vals["assets"][t])
        put_formula(ws, f"{col}8", f"={col}7", vals["liab"][t])
        put_formula(ws, f"{col}9", f"={a}18", vals["share"][t])
        put_formula(ws, f"{col}11", f"={col}9+{col}10", vals["eq"][t])
        put_formula(ws, f"{col}12", f"={col}8+{col}11", vals["le"][t])
        put_formula(ws, f"{col}13", f"={col}6-{col}12", vals["balance"][t])
    ws["A15"] = "说明"
    ws["B15"] = "资产=负债+所有者权益；现金与权益按公式滚动；平衡检查行各年应为 0。"

    # ---------------- CF ----------------
    ws = wb.create_sheet("CF")
    setup(ws, f"CF 现金流量表｜{name}（{ticker}）｜单位：万元（间接法）")
    cf_rows = [
        (4, "净利润", "万元"),
        (5, "加：折旧摊销", "万元"),
        (6, "营运资金变动", "万元"),
        (7, "经营活动产生的现金流量净额", "万元"),
        (8, "资本开支（capex）", "万元"),
        (9, "投资活动产生的现金流量净额", "万元"),
        (10, "借款净额", "万元"),
        (11, "分配股利", "万元"),
        (12, "筹资活动产生的现金流量净额", "万元"),
        (13, "现金及现金等价物净增加额", "万元"),
        (14, "期初现金", "万元"),
        (15, "期末现金", "万元"),
    ]
    for row, label, unit in cf_rows:
        ws[f"A{row}"] = label
        ws[f"B{row}"] = unit
    for t, col in enumerate("CDE"):
        nxt = "CDE"[t - 1] if t > 0 else "C"
        a = f"Assumptions!{col}"
        put_formula(ws, f"{col}4", f"=PL!{col}11", vals["net"][t])
        ws[f"{col}5"] = 0.0
        ws[f"{col}6"] = 0.0
        put_formula(ws, f"{col}7", f"={col}4+{col}5+{col}6", vals["ocf"][t])
        ws[f"{col}8"] = 0.0
        put_formula(ws, f"{col}9", f"=-{col}8", vals["icf"][t])
        ws[f"{col}10"] = 0.0
        put_formula(ws, f"{col}11", f"=PL!{col}12*{a}13", vals["div"][t])
        put_formula(ws, f"{col}12", f"={col}10-{col}11", vals["fcf"][t])
        put_formula(ws, f"{col}13", f"={col}7+{col}9+{col}12", vals["net_cash"][t])
        if t == 0:
            put_formula(ws, f"{col}14", f"={a}16", vals["begin_cash"][t])
        else:
            put_formula(ws, f"{col}14", f"={nxt}15", vals["begin_cash"][t])
        put_formula(ws, f"{col}15", f"={col}14+{col}13", vals["cash_end"][t])
    ws["A17"] = "说明"
    ws["B17"] = "间接法；经营现金流=净利+折旧摊销+营运资金变动；现金净增加额=经营+投资+筹资；期末现金与 BS 货币资金一致。"

    # ---------------- Checks ----------------
    ws = wb.create_sheet("Checks")
    ws["A1"] = f"Checks 勾稽页｜{name}（{ticker}）｜三条勾稽差额须为 0"
    ws["A1"].font = title_font
    for col, text in zip("ABCDE", ["勾稽项", "说明", "2025A", "2026E", "2027E"]):
        ws[f"{col}3"] = text
        ws[f"{col}3"].font = head_font
        ws[f"{col}3"].fill = head_fill
    ws.column_dimensions["A"].width = 46
    ws.column_dimensions["B"].width = 16
    ws["A4"] = "① 资产总计-（负债合计+所有者权益合计）"
    ws["B4"] = "应为 0"
    ws["A5"] = "② 期末现金-BS 货币资金"
    ws["B5"] = "应为 0"
    ws["A6"] = "③ 未分配利润变动-（归母净利-分红）"
    ws["B6"] = "基期不适用"
    ws["C6"] = 0.0
    for t, col in enumerate("CDE"):
        put_formula(ws, f"{col}4", f"=BS!{col}13", vals["balance"][t])
        put_formula(ws, f"{col}5", f"=CF!{col}15-BS!{col}4", vals["chk2"][t])
    put_formula(ws, "D6", "=(BS!D10-BS!C10)-(PL!D12-CF!D11)", vals["chk3"][1])
    put_formula(ws, "E6", "=(BS!E10-BS!D10)-(PL!E12-CF!E11)", vals["chk3"][2])
    ws["A8"] = "硬编码单元格清单"
    ws["B8"] = "Assumptions!C4:C20 与 D8:E15（基期实际值与假设输入）；PL/BS/CF 中折旧摊销、营运资金变动、capex、借款净额按 0 假设"
    ws["A9"] = "未解决口径问题"
    ws["B9"] = "期初资产负债权益为建模假设（证据未披露）；利息按期初余额计息以避免循环引用；未计所得税、营运资金与资本开支，需研究员复核"
    ws["A10"] = "基期实际值来源"
    ws["B10"] = "销量、平均售价、单位变动成本、固定成本取自已准入证据；其余为假设"

    wb.calculation.fullCalcOnLoad = True
    wb.save(str(wb_path))
    _inject_cached_values(wb_path, cached)
    return cached


def _inject_cached_values(path: Path, cached: dict[str, dict[str, float]]) -> None:
    """openpyxl 不写公式缓存值：把 Python 复算值注入 <v>，供 openpyxl data_only 与 skill verify 回读。"""
    tmp = path.with_name(path.stem + ".tmp.xlsx")
    ns = {
        "m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
        "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    }
    with zipfile.ZipFile(path, "r") as zin:
        wb_root = ET.fromstring(zin.read("xl/workbook.xml"))
        rels_root = ET.fromstring(zin.read("xl/_rels/workbook.xml.rels"))
        rel_map = {rel.get("Id"): rel.get("Target", "") for rel in rels_root}
        sheet_files: dict[str, str] = {}
        for sh in wb_root.findall("m:sheets/m:sheet", ns):
            target = rel_map.get(sh.get(f"{{{ns['r']}}}id"), "").lstrip("/")
            if target and not target.startswith("xl/"):
                target = "xl/" + target
            sheet_files[target] = sh.get("name")
        # openpyxl 写公式时会附带空的 <v></v>，替换为空缓存值或直接插入 <v>
        cell_re = re.compile(
            r'(<c r="([A-Z]+[0-9]+)"[^>]*>)(<f[^>]*>.*?</f>)(?:<v[^>]*>.*?</v>|<v/>)?(</c>)'
        )

        def make_repl(vals: dict[str, float]):
            def repl(match: re.Match[str]) -> str:
                coord = match.group(2)
                if coord not in vals:
                    return match.group(0)
                num = float(vals[coord])
                text = str(int(num)) if num.is_integer() else repr(num)
                return f"{match.group(1)}{match.group(3)}<v>{text}</v></c>"

            return repl

        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                name = sheet_files.get(item.filename)
                if name and cached.get(name):
                    xml = data.decode("utf-8")
                    xml = cell_re.sub(make_repl(cached[name]), xml)
                    data = xml.encode("utf-8")
                zout.writestr(item, data)
    tmp.replace(path)


_BASE_KEYS = ("operating_revenue", "operating_cost", "net_profit", "net_profit_attributable",
              "total_assets", "total_liabilities", "total_equity", "monetary_funds", "ocf", "icf", "financing_cf")


def annual_base(snapshot):
    from .report_data import financial_periods
    for period, row in reversed(financial_periods(snapshot).items()):
        if period.endswith("12-31") and set(_BASE_KEYS) <= row.keys():
            if (row["total_assets"].value != row["total_liabilities"].value + row["total_equity"].value
                    or row["operating_revenue"].value <= 0):
                return None
            return int(period[:4]), row


def _annual_workbook(base, path):
    """历史合并报表与下一年静态留存情景。实际现金流与资金存量分别列示。"""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    year, row = base
    wb = Workbook()
    wb.remove(wb.active)
    cache = {}
    for name in ("Assumptions", "PL", "BS", "CF", "Checks"):
        ws = wb.create_sheet(name)
        cache[name] = {}
        ws["A1"] = "单位为亿元。A 为历史，E 为静态假设，非盈利预测。"
        ws.append([])
        ws.append(["项目", "口径", "单位", f"{year}A", f"{year+1}E", "历史证据编号"])
        ws.freeze_panes = "D4"
        for col, width in zip("ABCDEF", [47, 20, 12, 19, 19, 43]):
            ws.column_dimensions[col].width = width
            ws[col+"3"].font = Font(bold=True, color="175384")

    a = wb["Assumptions"]
    vals = {}
    for i, key in enumerate(_BASE_KEYS, 4):
        v = row[key]
        vals[i] = float(v.value / 100000000)
        a.append([v.label or key, "合并", "亿元", vals[i], None, v.source_evidence_id])
    a["A16"], a["E16"] = "情景收入增速", 0
    a["A17"], a["E17"] = "情景归母分红率", 0
    a["A19"] = "假设收入与成本、净利润同比例变化，已含利息影响，不独立预测利息。"
    a["A20"] = "情景假设净利润全部收现、无投资与新增融资，仅支付设定分红，非货币资产与负债不变。"
    a["A21"] = "历史现金流仅列三项净额。期末资金为资产负债表货币资金口径，并非现金等价物余额。"
    a["A22"] = "未分配利润以相对基期的变动列示，基期零为差额起点，不代表账面余额。"
    def put(sheet, index, label, actual, av, scenario, sv):
        ws = wb[sheet]
        ws[f"A{index}"] = label
        for col, expr, val in [("D", actual, av), ("E", scenario, sv)]:
            if expr is None:
                continue
            coord = f"{col}{index}"
            ws[coord] = "=" + expr
            ws[coord].number_format = "#,##0.0000"
            cache[sheet][coord] = val

    for i, label in enumerate(["营业收入", "营业成本", "净利润", "归母净利润"], 4):
        put("PL", i, label, f"Assumptions!D{i}", vals[i], f"D{i}*(1+Assumptions!E16)", vals[i])
    net, parent, cash = vals[6], vals[7], vals[11]
    put("PL", 8, "毛利", "D4-D5", vals[4]-vals[5], "E4-E5", vals[4]-vals[5])
    put("CF", 4, "经营活动现金流量净额", "Assumptions!D12", vals[12], "PL!E6", net)
    put("CF", 5, "投资活动现金流量净额", "Assumptions!D13", vals[13], "0", 0)
    put("CF", 6, "筹资活动现金流量净额", "Assumptions!D14", vals[14], "-E7", 0)
    put("CF", 7, "分红（情景）", None, None, "MAX(0,PL!E7)*Assumptions!E17", 0)
    put("CF", 8, "三项现金流合计（不含汇率）", "SUM(D4:D6)", sum(vals[i] for i in (12,13,14)), "SUM(E4:E6)", net)
    put("CF", 9, "期初现金（货币资金口径）", None, None, "D10", cash)
    put("CF", 10, "期末现金（货币资金口径）", "Assumptions!D11", cash, "E9+E8", cash+net)
    put("BS", 4, "货币资金", "Assumptions!D11", cash, "CF!E10", cash+net)
    put("BS", 5, "其他资产", "D6-D4", vals[8]-cash, "D5", vals[8]-cash)
    put("BS", 6, "资产总计", "Assumptions!D8", vals[8], "E4+E5", vals[8]+net)
    put("BS", 7, "负债合计", "Assumptions!D9", vals[9], "D7", vals[9])
    put("BS", 8, "未分配利润相对基期变动", "0", 0, "D8+PL!E7-CF!E7", parent)
    put("BS", 9, "所有者权益合计", "Assumptions!D10", vals[10], "D9+E8-D8+PL!E6-PL!E7", vals[10]+net)
    put("Checks", 4, "资产平衡差额", "BS!D6-BS!D7-BS!D9", 0, "BS!E6-BS!E7-BS!E9", 0)
    put("Checks", 5, "资金差额", "BS!D4-CF!D10", 0, "BS!E4-CF!E10", 0)
    put("Checks", 6, "归母留存差额", None, None, "BS!E8-BS!D8-PL!E7+CF!E7", 0)
    wb.save(path)
    _inject_cached_values(path, cache)


def build_and_verify_model(snapshot: Snapshot, out_dir: str | Path) -> dict[str, Any]:
    """构建三表模型并调用 skill verify；成功返回可写入 registry 的 model 块。"""
    inputs = extract_inputs(snapshot)
    base = annual_base(snapshot) if inputs is None else None
    if inputs is None and base is None:
        return {
            "status": "skipped",
            "reason": "缺少构建三表模型所需的基础变量（需平衡的年度合并三表或完整量价成本变量），不伪造模型",
        }
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stem = f"{snapshot.subject.market}_{snapshot.subject.ticker}_{snapshot.case_id}_{snapshot.version_id}_三表模型"
    wb_path = out / f"{stem}.xlsx"
    block_path = out / f"{stem}_model_block.yaml"
    if base:
        _annual_workbook(base, wb_path)
    else:
        _build_workbook(snapshot, inputs, wb_path)

    script = skill24_root() / "scripts" / "shortcut_model.py"
    if not script.exists():
        return {"status": "failed", "workbook": str(wb_path), "reason": f"未找到 {script}"}
    cmd = [
        sys.executable,
        str(script),
        "verify",
        "--workbook", str(wb_path),
        "--out", str(block_path),
        "--tool", "manual",
        "--form", "addin",
        "--reviewer", "研究工作台自动建模（manual，待研究员复核）",
    ]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(script.parent),
            capture_output=True,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
    except Exception as exc:
        return {"status": "failed", "workbook": str(wb_path), "reason": f"verify 调用失败：{type(exc).__name__}: {exc}"}
    stdout_tail = (proc.stdout or "")[-1500:]
    if proc.returncode != 0 or not block_path.exists():
        return {
            "status": "failed",
            "workbook": str(wb_path),
            "reason": "shortcut_model.py verify 未通过（勾稽或公式合规复核失败）",
            "stdout_tail": stdout_tail,
            "stderr_tail": (proc.stderr or "")[-800:],
        }
    import yaml

    block = yaml.safe_load(block_path.read_text(encoding="utf-8"))
    model = block.get("model") if isinstance(block, dict) else None
    if not isinstance(model, dict):
        return {"status": "failed", "workbook": str(wb_path), "reason": "verify 输出缺少 model 块", "stdout_tail": stdout_tail}
    return {
        "status": "verified",
        "model": model,
        "workbook": str(wb_path),
        "model_block_file": str(block_path),
        "verify_stdout_tail": stdout_tail,
    }
