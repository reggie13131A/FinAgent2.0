# -*- coding: utf-8 -*-
"""生成用于 shortcut_model.py verify 自检的样例三表模型（公式驱动、可勾稽）。"""
import sys
from pathlib import Path
import openpyxl
from openpyxl.styles import Font

out = Path(sys.argv[1] if len(sys.argv) > 1 else "_test/三表模型_测试.xlsx")
out.parent.mkdir(parents=True, exist_ok=True)
BREAK = "--break" in sys.argv

wb = openpyxl.Workbook()
YB = 4  # 年份表头行

# ---------- Assumptions ----------
a = wb.active
a.title = "Assumptions"
a["A1"] = "假设页 | 示例公司 | 单位：亿元"; a["A1"].font = Font(bold=True)
a.cell(YB, 1, "项目"); a.cell(YB, 2, "2025A"); a.cell(YB, 3, "2026E"); a.cell(YB, 4, "2027E")
rows = [
    ("营业收入", 10.0, 11.0, 12.1),
    ("净利率", 0.10, 0.10, 0.10),
    ("capex占收入", 0.0, 0.0, 0.0),
    ("期初货币资金", 8.0, None, None),
    ("负债合计", 2.0, 2.0, 2.0),
    ("股本", 3.0, 3.0, 3.0),
    ("分红率", 0.0, 0.0, 0.0),
]
for i, r in enumerate(rows, start=YB + 1):
    for j, v in enumerate(r, start=1):
        if v is not None:
            a.cell(i, j, v)

# ---------- PL ----------
pl = wb.create_sheet("PL")
pl["A1"] = "利润表 | 示例公司 | 单位：亿元"; pl["A1"].font = Font(bold=True)
pl.cell(YB, 1, "项目")
for k, y in enumerate(["2025A", "2026E", "2027E"]):
    pl.cell(YB, 3 + k, y)
for k in range(3):
    c = 3 + k
    ac = 2 + k  # assumptions 列
    pl.cell(5, c, f"=Assumptions!{chr(64+ac)}{YB+1}")                     # 营业收入
    pl.cell(6, c, f"=C5*Assumptions!{chr(64+ac)}{YB+2}" if k == 0 else
                  f"={chr(64+c)}5*Assumptions!{chr(64+ac)}{YB+2}")        # 归母净利润
pl.cell(5, 1, "营业收入"); pl.cell(6, 1, "归母净利润")

# ---------- BS ----------
bs = wb.create_sheet("BS")
bs["A1"] = "资产负债表 | 示例公司 | 单位：亿元"; bs["A1"].font = Font(bold=True)
bs.cell(YB, 1, "项目")
for k, y in enumerate(["2025A", "2026E", "2027E"]):
    bs.cell(YB, 3 + k, y)
bs.cell(5, 1, "货币资金"); bs.cell(6, 1, "其他资产")
bs.cell(7, 1, "资产总计"); bs.cell(8, 1, "负债合计")
bs.cell(9, 1, "股本"); bs.cell(10, 1, "未分配利润")
bs.cell(11, 1, "所有者权益合计"); bs.cell(12, 1, "负债和所有者权益总计")
bs.cell(13, 1, "平衡检查")
for k in range(3):
    c = 3 + k
    ac = 2 + k
    col = chr(64 + c)
    if k == 0:
        bs.cell(6, c, "=Assumptions!E8")                                  # 其他资产（占位后覆盖）
        bs.cell(7, c, "=Assumptions!E8")
        bs.cell(5, c, f"=CF!{col}14")                                     # 现金 = 当年 CF 期末现金
        bs.cell(10, c, f"=8+PL!{col}6")                                   # RE = 期初 8 + 当年净利
    else:
        bs.cell(5, c, f"=CF!{col}14")
        bs.cell(6, c, "=B6")
        bs.cell(10, c, f"={chr(64+c-1)}10+PL!{col}6-CF!{col}13")          # RE 滚动
    bs.cell(7, c, f"={col}5+{col}6")
    bs.cell(8, c, f"=Assumptions!{chr(64+ac)}{YB+5}")
    bs.cell(9, c, f"=Assumptions!{chr(64+ac)}{YB+6}")
    bs.cell(11, c, f"={col}9+{col}10")
    bs.cell(12, c, f"={col}8+{col}11")
    bs.cell(13, c, f"={col}7-{col}12")
bs.cell(6, 3, 5.0)  # 其他资产固定 5（假设页外常量，测试公式占比仍达标）
bs.cell(6, 4, "=C6"); bs.cell(6, 5, "=D6")

# ---------- CF ----------
cf = wb.create_sheet("CF")
cf["A1"] = "现金流量表 | 示例公司 | 单位：亿元"; cf["A1"].font = Font(bold=True)
cf.cell(YB, 1, "项目")
for k, y in enumerate(["2025A", "2026E", "2027E"]):
    cf.cell(YB, 3 + k, y)
cf.cell(5, 1, "净利润"); cf.cell(6, 1, "经营活动产生的现金流量净额")
cf.cell(7, 1, "投资活动产生的现金流量净额"); cf.cell(8, 1, "筹资活动产生的现金流量净额")
cf.cell(9, 1, "现金及现金等价物净增加额"); cf.cell(13, 1, "分配股利、利润或偿付利息支付的现金")
cf.cell(14, 1, "期末现金及现金等价物"); cf.cell(15, 1, "期初现金及现金等价物")
for k in range(3):
    c = 3 + k
    col = chr(64 + c)
    cf.cell(5, c, f"=PL!{col}6")
    cf.cell(6, c, f"={col}5")
    cf.cell(7, c, "=-0")
    cf.cell(8, c, "=0")
    cf.cell(9, c, f"={col}6+{col}7+{col}8")
    cf.cell(13, c, f"=PL!{col}6*Assumptions!{chr(64+2+k)}{YB+7}")
    cf.cell(15, c, "=8" if k == 0 else f"={chr(64+c-1)}14")
    cf.cell(14, c, f"={col}15+{col}9")

# ---------- Checks ----------
ck = wb.create_sheet("Checks")
ck["A1"] = "勾稽校验 | 示例公司"; ck["A1"].font = Font(bold=True)
ck.cell(3, 1, "① 资产负债平衡（应为 0）"); ck.cell(3, 3, "=BS!C13"); ck.cell(3, 4, "=BS!D13"); ck.cell(3, 5, "=BS!E13")
ck.cell(4, 1, "② 期末现金 − BS 货币资金"); ck.cell(4, 3, "=CF!C14-BS!C5"); ck.cell(4, 4, "=CF!D14-BS!D5"); ck.cell(4, 5, "=CF!E14-BS!E5")
ck.cell(5, 1, "③ Δ未分配利润 − (归母净利 − 分红)")
for k, c in enumerate([3, 4, 5]):
    if k == 0:
        ck.cell(5, c, "=BS!C10-8-PL!C6+CF!C13")
    else:
        ck.cell(5, c, f"=BS!{chr(64+c)}10-BS!{chr(64+c-1)}10-PL!{chr(64+c)}6+CF!{chr(64+c)}13")

if BREAK:
    bs.cell(8, 4, 3.0)   # 负债合计被写死 3 → 不平

wb.save(out)
print(f"written: {out}")
