#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""shortcut_model.py —— 三表联动建模的 Shortcut 调用封装（skills2.0 v2.4）

Shortcut（Fundamental Research Labs）是 Excel 原生的 AI 表格代理，本脚本把它变成
研报流水线里**可重复调用、可事后复核**的一步，而不是"让模型随口报三个表"。

四种调用形态（本脚本支持前三种，第四种只做说明）：
  1) CLI（推荐，脚本化）       : npm install -g shortcutxl → shortcut -p "…"
  2) Office 加载项（人工把关）  : Excel「开始」→「加载项」→ Shortcut AI 任务窗格
  3) 桌面/网页版               : shortcut app / 网页上传工作簿
  4) Platform API（无人值守）   : shortcut api run "…" --input data.xlsx

四个子命令：
  check   探测本机是否具备调用条件（node / shortcut / Excel）
  plan    生成建模 prompt（含硬性约束）与待执行的命令行，不真正调用
  run     调用 CLI 生成/更新三表模型工作簿，落 manifest 与运行日志
  verify  回读工作簿：三表是否齐备、勾稽是否成立、模型是否"公式驱动"，
          并输出可直接粘进 registry.yaml 的 model 块

设计原则（与 ch0 一致）：
  · 模型只是**中间产物**，不是证据；披露值只能来自公告，模型输出一律 E 类；
  · 模型必须"可核"：路径、版本、session、prompt、复核人都留痕（B28）；
  · 复核不信任模型自述，只认工作簿里的单元格与勾稽结果。

用法示例：
  python shortcut_model.py check
  python shortcut_model.py plan  --name 拓维信息 --ticker 002261.SZ \
      --years 2026,2027,2028 --workbook models/002261_三表模型.xlsx
  python shortcut_model.py run   --guide models/002261_prompt.md \
      --workbook models/002261_三表模型.xlsx --allow-runtime
  python shortcut_model.py verify --workbook models/002261_三表模型.xlsx \
      --out models/002261_model_block.yaml
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

# --------------------------------------------------------------------------
# 一、建模 prompt 模板（这是"调用"的实质：把建模口径写死给代理）
# --------------------------------------------------------------------------

PROMPT_TEMPLATE = """你是卖方研究部的财务建模助理。请在当前 Excel 中为 {name}（{ticker}）搭建
{years} 年的**三表联动模型**，并按下列硬性要求执行。凡与下列要求冲突的，以本要求为准。

【一、工作簿结构（必须 5 个工作表，名称照抄）】
1. `Assumptions` 假设页：唯一允许硬编码输入的地方（分业务收入、毛利率、费用率、
   capex、折旧年限、税率、有息负债与利率、分红率、股本）。
2. `PL` 利润表：营业收入（分业务）→ 营业成本 → 毛利 → 期间费用 → 营业利润 →
   利润总额 → 所得税 → 净利润 → 归母净利 → EPS。
3. `BS` 资产负债表：流动资产 / 非流动资产 / 资产总计；流动负债 / 非流动负债 /
   负债合计 / 所有者权益合计 / 负债和所有者权益总计。**必须有一行 `平衡检查`**，
   取值 = 资产总计 − 负债和所有者权益总计，各年必须为 0。
4. `CF` 现金流量表：间接法。净利润 → 加回折旧摊销 → 营运资金变动 → 经营活动净额；
   投资活动（含 capex）；筹资活动（借款、还款、分红）；现金净增加额；
   期初现金 → 期末现金。**期末现金必须等于 BS 的货币资金。**
5. `Checks` 勾稽页：把下列三条各给一行、各年显示差额，必须全为 0：
   ① 平衡检查；② 期末现金 − BS 货币资金；③ 未分配利润变动 − (归母净利 − 分红)。

【二、公式纪律（最重要，不接受"先给数再补公式"）】
1. 除 `Assumptions` 页与历史实际值外，**所有单元格必须是公式**（引用假设页或上一年度），
   不得粘贴数值。允许保留的历史实际值仅限我提供的数据。
2. 年报/中报数字**只能来自我提供的输入表**，不得凭记忆或推测填写任何历史值；
   缺哪项就留空并在 `Assumptions` 页注明"待补"，不要编。
3. 利息必须双向计息：有息负债按平均余额×利率计利息费用，
   货币资金按平均余额×利率计利息收入，**不得把利息并入"其他"一笔带过**。
4. 不得出现循环引用；若必须有（如利息与现金互挂），开启迭代计算并把迭代次数写进 `Checks`。
5. 单位统一为**亿元**（保留 2 位小数），EPS 单位元；股本用最新总股本并注明口径。

【三、输出与留痕】
1. 工作簿保存到：`{workbook}`（若已存在则在其基础上修改，不要新建副本）。
2. 每个工作表首行写明表名、公司、单位、数据来源口径。
3. 完成后在 `Checks` 页列出：修改过的区域、仍为硬编码的单元格清单、未解决的口径问题。

【四、本报告的分部与驱动（按 registry 填写，缺则留空并提问）】
{segments}

【五、禁止事项】
- 不要改动我已填入的历史实际值；
- 不要为了"让表平"而调整历史值或使用平衡项塞数；
- 不要在未说明的情况下改变单位、期间口径或股本。
"""


# --------------------------------------------------------------------------
# 二、通用小工具
# --------------------------------------------------------------------------

def _now() -> str:
    return _dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _which(name: str):
    return shutil.which(name)


def _run(cmd, cwd=None, timeout=None):
    """执行外部命令，返回 (rc, out)。不经过 shell，避免 Windows 引号问题。"""
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                           timeout=timeout, encoding="utf-8", errors="replace")
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except FileNotFoundError:
        return 127, f"未找到可执行文件：{cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, f"超时（{timeout}s）：{' '.join(cmd[:3])} …"


def _norm(s) -> str:
    if s is None:
        return ""
    return re.sub(r"[\s\u3000（）()【】\[\]、,，:：%％]", "", str(s))


# --------------------------------------------------------------------------
# 三、check：调用条件探测
# --------------------------------------------------------------------------

def cmd_check(args) -> int:
    print("=" * 70)
    print("Shortcut 调用条件探测")
    print("=" * 70)
    ok = True

    node = _which("node")
    if node:
        rc, out = _run([node, "--version"], timeout=30)
        ver = out.strip().splitlines()[0] if out.strip() else "?"
        print(f"[✓] node          {ver}  ({node})")
        m = re.match(r"v(\d+)\.(\d+)", ver)
        if m and (int(m.group(1)), int(m.group(2))) < (22, 12):
            print("    ! ShortcutXL 要求 Node ≥ 22.12，请升级")
            ok = False
    else:
        print("[×] node          未安装（winget install OpenJS.NodeJS.LTS --source winget）")
        ok = False

    sc = _which("shortcut")
    if sc:
        rc, out = _run([sc, "--version"], timeout=90)
        ver = (out.strip().splitlines() or ["?"])[0]
        print(f"[✓] shortcut      {ver}  ({sc})")
    else:
        print("[×] shortcut      未安装（npm install -g shortcutxl）")
        ok = False

    try:
        import openpyxl  # noqa: F401
        print("[✓] openpyxl      可用（verify 回读工作簿）")
    except Exception:
        print("[×] openpyxl      缺失（pip install openpyxl），verify 无法执行")
        ok = False

    if os.name == "nt":
        print(f"[i] Excel 原生控制  {'可尝试（CLI 会接管桌面 Excel）' if sc else '需先装 CLI'}")
    else:
        print("[i] Excel 原生控制  仅 Windows CLI 支持；macOS 用加载项/桌面版")

    print("-" * 70)
    if ok:
        print("结论：可走 CLI 路径 → `python shortcut_model.py run …`")
    else:
        print("结论：CLI 不可用 → 退到加载项路径：Excel「开始」→「加载项」→ Shortcut AI，")
        print("      再把手册 §3.2 的 prompt 整段贴进任务窗格；产出物同样受 B28 约束。")
    return 0 if ok else 2


# --------------------------------------------------------------------------
# 四、plan：生成 prompt 与命令行
# --------------------------------------------------------------------------

def cmd_plan(args) -> int:
    years = [y.strip() for y in args.years.split(",") if y.strip()]
    span = f"{years[0]}E—{years[-1]}E" if years else "预测期"

    seg_lines = []
    for i, seg in enumerate(args.segment or [], 1):
        seg_lines.append(f"{i}. {seg}")
    segments = "\n".join(seg_lines) if seg_lines else "（registry 未提供分部，按合并口径建模并在正文说明）"

    prompt = PROMPT_TEMPLATE.format(
        name=args.name, ticker=args.ticker, years="/".join(years) or "预测期",
        workbook=args.workbook, segments=segments,
    )

    out_dir = Path(args.out or (Path(args.workbook).parent)).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M")
    guide = out_dir / f"{args.ticker.split('.')[0] or 'model'}_prompt_{stamp}.md"
    guide.write_text(prompt, encoding="utf-8")

    print(f"[plan] 预测期：{span}")
    print(f"[plan] prompt 已写出：{guide}（{len(prompt)} 字）")
    print("[plan] 待执行命令（run 子命令会自动拼装并执行）：")
    print(f"       python shortcut_model.py run --guide \"{guide}\" "
          f"--workbook \"{args.workbook}\"" + (" --allow-runtime" if args.allow_runtime else ""))
    print("[plan] 加载项路径：把上面 prompt 整段贴进 Excel 侧边栏 Shortcut 任务窗格，"
          "工作簿另存为同一路径。")
    return 0


# --------------------------------------------------------------------------
# 五、run：调用 CLI
# --------------------------------------------------------------------------

def cmd_run(args) -> int:
    if not _which("shortcut"):
        print("[×] 未检测到 shortcut 命令。先 `npm install -g shortcutxl`（Node ≥ 22.12），")
        print("    或改走加载项路径（见手册 §3.2）。本次不生成任何模型文件。")
        return 2

    guide = Path(args.guide)
    if not guide.exists():
        print(f"[×] 找不到 prompt 文件：{guide}（先跑 plan）")
        return 2
    prompt = guide.read_text(encoding="utf-8")
    if args.workbook:
        prompt += f"\n\n【保存路径】工作簿保存到：{args.workbook}（已存在则原地修改）"

    cmd = ["shortcut"]
    if args.session:
        cmd += ["--session", args.session]
    # -p / --print = 非交互；表格读写需显式放行
    cmd += ["--skip-spreadsheet-permissions"]
    if args.allow_runtime:
        cmd += ["--skip-runtime-permissions"]
    cmd += ["-p", prompt]

    started = _now()
    print(f"[run] {started} 调用 ShortcutXL（非交互模式）…")
    print(f"[run] prompt {len(prompt)} 字；工作簿 {args.workbook or '(由代理决定)'}")
    rc, out = _run(cmd, cwd=str(guide.parent), timeout=args.timeout)

    log = Path(args.log or (guide.parent / f"{guide.stem}_run.log"))
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(f"# cmd: {cmd[:4]} …\n# rc={rc}\n# started={started}\n# ended={_now()}\n\n{out}",
                   encoding="utf-8")
    print(f"[run] rc={rc}；日志：{log}")
    if rc not in (0,):
        print("[run] 非零退出。常见原因：未登录（shortcut login）、权限未放行、")
        print("      Excel 被占用、prompt 超出上下文。先看日志末尾 20 行。")
        print("\n".join(out.strip().splitlines()[-20:]))
        return rc

    # session 提取：CLI 通常回显 session id，供后续迭代续接
    m = re.search(r"session[:\s]+([0-9a-zA-Z\-]{6,})", out, re.I)
    session = args.session or (m.group(1) if m else "")
    block = _model_block(args.workbook, session, guide, status="built")
    out_yaml = Path(args.manifest or (guide.parent / f"{guide.stem}_manifest.yaml"))
    out_yaml.write_text(block, encoding="utf-8")
    print(f"[run] manifest 已写出：{out_yaml}（粘进 registry.yaml 的 model 段）")
    print("[run] 下一步：`python shortcut_model.py verify --workbook …` 回读复核，"
          "未跑 verify 的模型不得进报告（B28）。")
    return 0


def _model_block(workbook: str, session: str, guide: Path, status: str) -> str:
    """生成可粘进 registry.yaml 的 model 块。"""
    return (
        "model:\n"
        "  tool: \"shortcut\"            # shortcut | manual\n"
        "  form: \"cli\"                 # cli | addin | app | api\n"
        f"  workbook: \"{workbook}\"\n"
        f"  session: \"{session}\"\n"
        f"  prompt_ref: \"{guide.as_posix()}\"\n"
        f"  built_at: \"{_now()}\"\n"
        "  sheets: [\"Assumptions\", \"PL\", \"BS\", \"CF\", \"Checks\"]\n"
        "  f9: {bs_balance: false, cash_to_bs: false, equity_roll: false}\n"
        "  review: {formula_driven: false, interest_on_debt_and_cash: false,\n"
        "           reviewer: \"\", reviewed_at: \"\", note: \"\"}\n"
        f"  status: \"{status}\"         # built | verified\n"
    )


# --------------------------------------------------------------------------
# 六、verify：回读工作簿做勾稽复核
# --------------------------------------------------------------------------

SHEET_KEYS = {
    "PL": ["PL", "利润", "损益", "P&L", "INCOME"],
    "BS": ["BS", "资产负债", "BALANCE"],
    "CF": ["CF", "现金流", "CASHFLOW"],
    "ASS": ["ASSUMP", "假设", "INPUT"],
    "CHK": ["CHECK", "勾稽", "校验"],
}

# 行关键词：(正则, 说明)
ROW_KEYS = {
    "assets":      r"资产总计|资产合计",
    "liab":        r"负债合计|负债总计",
    "equity":      r"所有者权益合计|股东权益合计|权益合计",
    "liab_eq":     r"负债和?所有者权益总计|负债及所有者权益总计|负债和股东权益总计",
    "balance_chk": r"平衡检查|资产负债平衡|平衡校验",
    "ocf":         r"经营活动产生的现金流量净额|经营活动现金流量净额|经营活动净现金流",
    "icf":         r"投资活动产生的现金流量净额|投资活动现金流量净额",
    "fcf":         r"筹资活动产生的现金流量净额|筹资活动现金流量净额",
    "net_cash":    r"现金及现金等价物净增加额|现金净增加额",
    "cash_begin":  r"期初现金|期初现金及现金等价物",
    "cash_end":    r"期末现金|期末现金及现金等价物",
    "cash_bs":     r"货币资金",
    "re":          r"未分配利润",
    "np_parent":   r"归母净利润|归属于母公司.*净利润|归属于母公司股东的净利润",
    "dividend":    r"分配股利|利润分配|分红|股利支付",
    "int_exp":     r"利息费用|利息支出|财务费用",
    "int_inc":     r"利息收入",
}


def _find_sheet(wb, kind):
    keys = SHEET_KEYS[kind]
    for ws in wb.worksheets:
        n = _norm(ws.title).upper()
        if any(k.upper() in n for k in keys):
            return ws
    return None


def _year_cols(ws, max_scan=15):
    """表头行里的年份 → {year: col}。扫描前 max_scan 行。"""
    out = {}
    for r in range(1, min(ws.max_row, max_scan) + 1):
        for c in range(1, min(ws.max_column, 30) + 1):
            v = ws.cell(r, c).value
            if isinstance(v, (int, float)) and 2000 <= v <= 2100:
                out.setdefault(int(v), c)
            elif isinstance(v, str):
                m = re.search(r"(20\d{2})\s*[AAE]?", v)
                if m:
                    out.setdefault(int(m.group(1)), c)
        if len(out) >= 2:
            return out, r
    return out, 1


def _find_row(ws, pattern, max_row=400, cols=(1, 2, 3)):
    rx = re.compile(pattern)
    for r in range(1, min(ws.max_row, max_row) + 1):
        for c in cols:
            v = ws.cell(r, c).value
            if isinstance(v, str) and rx.search(_norm(v)):
                return r
    return None


def _cell(ws, row, col):
    if row is None:
        return None
    v = ws.cell(row, col).value
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str) and v.startswith("="):
        return None  # 无缓存值（未在 Excel 中重算保存）
    return None


def _formula_stats(ws, skip_cols=3, skip_rows=3):
    f = n = 0
    for r in range(skip_rows + 1, ws.max_row + 1):
        for c in range(skip_cols + 1, ws.max_column + 1):
            cell = ws.cell(r, c)
            if cell.data_type == "f":
                f += 1
            elif isinstance(cell.value, (int, float)):
                n += 1
    tot = f + n
    return f, n, (f / tot if tot else 0.0)


def cmd_verify(args) -> int:
    try:
        import openpyxl
    except Exception:
        print("[×] 需要 openpyxl：pip install openpyxl")
        return 2

    path = Path(args.workbook)
    if not path.exists():
        print(f"[×] 工作簿不存在：{path}")
        return 2

    wbf = openpyxl.load_workbook(path, data_only=False)   # 看公式
    wbv = openpyxl.load_workbook(path, data_only=True)    # 看缓存值
    problems, warns, notes = [], [], []

    sheets = {k: _find_sheet(wbf, k) for k in ("PL", "BS", "CF")}
    for k, ws in sheets.items():
        if ws is None:
            problems.append(f"缺 {k} 工作表（{SHEET_KEYS[k][0]}）")
    if any(v is None for v in sheets.values()):
        _report(problems, warns, notes, None, path)
        return 1

    # ---- 6.1 三表勾稽（F9 三条）
    # 数值一律从 data_only 副本读（缓存值），公式占比从公式副本读，两者不可混用
    sheets_v = {k: _find_sheet(wbv, k) for k in ("PL", "BS", "CF")}
    if any(v is None for v in sheets_v.values()):
        problems.append("值副本缺表（工作簿可能未保存缓存值）")
        _report(problems, warns, notes, None, path)
        return 1
    pl, bs, cf = sheets_v["PL"], sheets_v["BS"], sheets_v["CF"]
    bs_years, _ = _year_cols(bs)
    pl_years, _ = _year_cols(pl)
    cf_years, _ = _year_cols(cf)
    years = sorted(set(bs_years) & set(pl_years)) or sorted(bs_years)

    f9 = {"bs_balance": True, "cash_to_bs": True, "equity_roll": True}
    ev = {"bs_balance": 0, "cash_to_bs": 0, "equity_roll": 0}   # 实际评估到的年度数
    if not years:
        warns.append("未在表头识别到年份列，勾稽改为逐列近似校验（请人工确认表结构）")
        years = sorted(set(bs_years) | set(pl_years) | set(cf_years))

    r_assets = _find_row(bs, ROW_KEYS["assets"])
    r_liab = _find_row(bs, ROW_KEYS["liab"])
    r_eq = _find_row(bs, ROW_KEYS["equity"])
    r_le = _find_row(bs, ROW_KEYS["liab_eq"])
    r_chk = _find_row(bs, ROW_KEYS["balance_chk"])
    r_cash_bs = _find_row(bs, ROW_KEYS["cash_bs"])
    r_re = _find_row(bs, ROW_KEYS["re"])

    r_ocf = _find_row(cf, ROW_KEYS["ocf"])
    r_icf = _find_row(cf, ROW_KEYS["icf"])
    r_fcf = _find_row(cf, ROW_KEYS["fcf"])
    r_net = _find_row(cf, ROW_KEYS["net_cash"])
    r_cb = _find_row(cf, ROW_KEYS["cash_begin"])
    r_ce = _find_row(cf, ROW_KEYS["cash_end"])

    r_np = _find_row(pl, ROW_KEYS["np_parent"]) or _find_row(pl, r"净利润")
    r_div = _find_row(cf, ROW_KEYS["dividend"]) or _find_row(pl, ROW_KEYS["dividend"])

    tol = args.tol
    # ① 资产 = 负债 + 权益
    for y in years:
        c = bs_years.get(y)
        if not c:
            continue
        a = _cell(bs, r_assets, c)
        rhs = None
        if r_liab and r_eq:
            l, e = _cell(bs, r_liab, c), _cell(bs, r_eq, c)
            rhs = None if (l is None or e is None) else l + e
        if rhs is None and r_le:
            rhs = _cell(bs, r_le, c)
        if a is None or rhs is None:
            notes.append(f"{y} 资产负债平衡：未取到数值（公式无缓存值，请用 Excel 打开重算保存）")
            continue
        ev["bs_balance"] += 1
        if abs(a - rhs) > tol:
            f9["bs_balance"] = False
            problems.append(f"{y} 资产负债表不平：资产 {a:.2f} ≠ 负债+权益 {rhs:.2f}（差 {a - rhs:+.2f}）")
        elif r_chk:
            chk = _cell(bs, r_chk, c)
            if chk is not None and abs(chk) > tol:
                f9["bs_balance"] = False
                problems.append(f"{y} 平衡检查行非零：{chk:+.2f}")

    # ② 期末现金 = BS 货币资金
    for y in years:
        cc, bc = cf_years.get(y), bs_years.get(y)
        if not (cc and bc):
            continue
        ce = _cell(cf, r_ce, cc)
        cb = _cell(bs, r_cash_bs, bc)
        if ce is None or cb is None:
            notes.append(f"{y} 现金一致性：未取到数值")
            continue
        ev["cash_to_bs"] += 1
        if abs(ce - cb) > tol:
            f9["cash_to_bs"] = False
            problems.append(f"{y} 现金流量表期末现金 {ce:.2f} ≠ 资产负债表货币资金 {cb:.2f}")

    # ③ 未分配利润滚动 = 归母净利 − 分红
    seq_years = sorted(bs_years)
    for i in range(1, len(seq_years)):
        y, yp = seq_years[i], seq_years[i - 1]
        c, cp = bs_years[y], bs_years[yp]
        re_c, re_p = _cell(bs, r_re, c), _cell(bs, r_re, cp)
        np_c = _cell(pl, r_np, pl_years.get(y, 0)) if r_np else None
        dv_c = _cell(cf, r_div, cf_years.get(y, 0)) if r_div else None
        if None in (re_c, re_p, np_c):
            notes.append(f"{y} 权益滚动：未取到未分配利润/归母净利（缺行或未重算）")
            continue
        ev["equity_roll"] += 1
        exp = np_c - (dv_c or 0.0)
        if abs((re_c - re_p) - exp) > tol:
            f9["equity_roll"] = False
            problems.append(f"{y} 未分配利润变动 {re_c - re_p:+.2f} ≠ 归母净利 − 分红 {exp:+.2f}")

    # ④ 现金流量表内部加总
    for y in years:
        c = cf_years.get(y)
        if not c or not all((r_ocf, r_icf, r_fcf, r_net)):
            continue
        parts = [_cell(cf, r_ocf, c), _cell(cf, r_icf, c), _cell(cf, r_fcf, c)]
        net = _cell(cf, r_net, c)
        if net is None or any(p is None for p in parts):
            continue
        if abs(sum(parts) - net) > tol:
            problems.append(f"{y} 现金流量表加总不平：经营+投资+筹资 {sum(parts):.2f} ≠ 净增加额 {net:.2f}")

    # ---- 6.1b 「未评估」不得算通过：勾稽必须真算过，不能默认 True
    labels = {"bs_balance": "① 资产负债平衡", "cash_to_bs": "② 期末现金=BS 货币资金",
              "equity_roll": "③ 未分配利润滚动"}
    # 各条理论上应评估到的年度数（滚动项按"年对"计，n 年 → n−1 对）
    expect = {
        "bs_balance": len(bs_years),
        "cash_to_bs": len(set(cf_years) & set(bs_years)),
        "equity_roll": max(len(sorted(bs_years)) - 1, 0),
    }
    for k, lab in labels.items():
        if ev[k] == 0:
            f9[k] = False
            problems.append(f"{lab}：无任何年度可评估（工作簿缺缓存值或缺行）。"
                            f"用 Excel 打开并保存一次再跑 verify；本次不得视为已勾稽")
        elif ev[k] < expect[k]:
            warns.append(f"{lab}：仅 {ev[k]}/{expect[k]} 个年度完成勾稽，其余缺数/缺行，须人工补核")

    # ---- 6.2 公式驱动（反对"粘贴数值"）
    ratios = {}
    for k in ("PL", "BS", "CF"):
        f, n, ratio = _formula_stats(sheets[k])
        ratios[k] = ratio
        if f == 0:
            problems.append(f"{k} 工作表零公式（{n} 个数值）——模型是粘贴的数，不是模型")
        elif ratio < args.min_formula:
            warns.append(f"{k} 公式占比 {ratio:.0%} < {args.min_formula:.0%}，硬编码偏多，须逐项确认")

    # ---- 6.3 双向计息（Wall Street Prep 指出的通病）
    has_exp = _find_row(sheets["PL"], ROW_KEYS["int_exp"]) or _find_row(cf, ROW_KEYS["int_exp"])
    has_inc = _find_row(sheets["PL"], ROW_KEYS["int_inc"]) or _find_row(cf, ROW_KEYS["int_inc"])
    interest_ok = bool(has_exp and has_inc)
    if not interest_ok:
        warns.append("未见『利息收入』行：货币资金未计息（或并入财务费用），须在正文说明口径")

    # ---- 6.4 假设页与勾稽页
    if _find_sheet(wbf, "ASS") is None:
        warns.append("缺 Assumptions 假设页：驱动假设散落在表内，复核成本高")
    if _find_sheet(wbf, "CHK") is None:
        warns.append("缺 Checks 勾稽页：勾稽结果未在表内留痕")

    block = _build_verified_block(path, f9, ratios, interest_ok, args)
    _report(problems, warns, notes, block, path)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(block, encoding="utf-8")
        print(f"\n[v2registry] model 块已写出：{args.out}（粘进 registry.yaml 的 model 段）")

    return 0 if not problems else 1


def _build_verified_block(path: Path, f9, ratios, interest_ok, args) -> str:
    return (
        "model:\n"
        f"  tool: \"{args.tool}\"\n"
        f"  form: \"{args.form}\"\n"
        f"  workbook: \"{path.as_posix()}\"\n"
        f"  session: \"{args.session or ''}\"\n"
        f"  verified_at: \"{_now()}\"\n"
        "  sheets: [\"Assumptions\", \"PL\", \"BS\", \"CF\", \"Checks\"]\n"
        f"  f9: {{bs_balance: {str(f9['bs_balance']).lower()}, "
        f"cash_to_bs: {str(f9['cash_to_bs']).lower()}, "
        f"equity_roll: {str(f9['equity_roll']).lower()}}}\n"
        "  review:\n"
        f"    formula_driven: {str(all(v >= args.min_formula for v in ratios.values())).lower()}\n"
        f"    formula_ratio: {{PL: {ratios.get('PL', 0):.2f}, BS: {ratios.get('BS', 0):.2f}, "
        f"CF: {ratios.get('CF', 0):.2f}}}\n"
        f"    interest_on_debt_and_cash: {str(interest_ok).lower()}\n"
        f"    reviewer: \"{args.reviewer}\"\n"
        f"  status: \"verified\"\n"
    )


def _report(problems, warns, notes, block, path):
    print("=" * 70)
    print(f"三表模型复核：{path.name}")
    print("=" * 70)
    if problems:
        print(f"\n[BLOCKER] {len(problems)} 项 —— 模型不可进报告（B28）\n")
        for p in problems:
            print(f"  ✗ {p}")
    if warns:
        print(f"\n[WARN] {len(warns)} 项 —— 须在交付说明中解释\n")
        for w in warns:
            print(f"  ! {w}")
    if notes:
        print(f"\n[INFO] {len(notes)} 条\n")
        for n in notes[:10]:
            print(f"  · {n}")
        if len(notes) > 10:
            print(f"  · … 另 {len(notes) - 10} 条")
    if not problems and not warns:
        print("\n[PASS] 三表勾稽三条 + 公式驱动 + 计息口径 全部通过")
    print("-" * 70)
    print("结论：" + ("模型可用（仍需人工抽样核对假设）" if not problems else "模型不可用，先修再引用"))


# --------------------------------------------------------------------------
# 七、入口
# --------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(
        description="三表联动建模的 Shortcut 调用封装（skills2.0 v2.4）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("check", help="探测 node / shortcut / openpyxl 是否就绪")
    p1.set_defaults(func=cmd_check)

    p2 = sub.add_parser("plan", help="生成建模 prompt 与待执行命令（不调用）")
    p2.add_argument("--name", required=True, help="公司简称")
    p2.add_argument("--ticker", default="", help="代码，如 002261.SZ")
    p2.add_argument("--years", default="2026,2027,2028", help="预测年份，逗号分隔")
    p2.add_argument("--workbook", required=True, help="目标工作簿路径（.xlsx）")
    p2.add_argument("--segment", action="append", help="分部驱动，如 '软件服务：项目验收×订单转化率'")
    p2.add_argument("--out", help="prompt 输出目录（默认工作簿同目录）")
    p2.add_argument("--allow-runtime", action="store_true", help="（仅影响提示的命令行）")
    p2.set_defaults(func=cmd_plan)

    p3 = sub.add_parser("run", help="调用 ShortcutXL 生成/更新三表模型")
    p3.add_argument("--guide", required=True, help="plan 生成的 prompt 文件")
    p3.add_argument("--workbook", required=True, help="目标工作簿路径")
    p3.add_argument("--session", help="续接既有会话（迭代修改时用）")
    p3.add_argument("--allow-runtime", action="store_true",
                    help="放行文件系统/命令权限（保存到任意路径时需要，须用户确认）")
    p3.add_argument("--timeout", type=int, default=1800, help="超时秒数，默认 1800")
    p3.add_argument("--log", help="运行日志路径")
    p3.add_argument("--manifest", help="manifest 输出路径")
    p3.set_defaults(func=cmd_run)

    p4 = sub.add_parser("verify", help="回读工作簿做勾稽与公式合规复核")
    p4.add_argument("--workbook", required=True)
    p4.add_argument("--out", help="输出 registry 的 model 块（.yaml）")
    p4.add_argument("--tool", default="shortcut", choices=["shortcut", "manual"])
    p4.add_argument("--form", default="cli", choices=["cli", "addin", "app", "api"])
    p4.add_argument("--session", default="")
    p4.add_argument("--reviewer", default="")
    p4.add_argument("--tol", type=float, default=0.02, help="勾稽容差（亿元），默认 0.02")
    p4.add_argument("--min-formula", type=float, default=0.6, help="公式占比下限，默认 0.6")
    p4.set_defaults(func=cmd_verify)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
