"""按引文核对数值、单位和时间。上下文只提供表头、报告期和公告日期。"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP, localcontext

NUMBER = re.compile(r"(?<!\d)[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")
MONEY = re.compile(r"\s*(亿元|万元|千元|元)(?![/每])")
SCALE = {"元": 1, "千元": 1000, "万元": 10000, "亿元": 100000000}
HEADER = re.compile(r"单位\s*[:：]\s*(?:人民币)?\s*(亿元|万元|千元|元|股|万股|美元|港元|%|吨)")
REPORT = re.compile(r"(20\d\d)年(年度|半年度|第一季度|第三季度|一季度|三季度)报告")
ISO = re.compile(r"(?<!\d)(20\d\d)[-/](\d{1,2})[-/](\d{1,2})(?!\d)")
DATE = re.compile(r"(?:(20\d\d)年)?(\d{1,2})月(?:(\d{1,2})日)?")
# 不将非金额数字（日期、股数、比例、页码等）按金额换算。
ROW = re.compile(r"扣非归母净利润|扣非净利润|归属于上市公司股东的净利润|归母净利润|营业总收入|营业收入|营业成本|利润总额|"
                 r"管理费用|研发费用|销售费用|财务费用|短期借款|长期借款|应付债券|应收账款|应收款项融资|"
                 r"存货|在建工程|固定资产|货币资金|流动负债合计|其他流动负债|一年内到期的非流动负债|"
                 r"经营活动(?:产生的)?现金流(?:量)?净额|投资活动(?:产生的)?现金流(?:量)?净额|筹资活动(?:产生的)?现金流(?:量)?净额")


def clean(text):
    text = text.translate(str.maketrans("％－−", "%--"))
    return re.sub(r"(?<=\d)，(?=\d{3}(?:[.，]|[^\d]|$))", ",", text)


def field(text):
    text = re.sub(r"\s+", "", text).replace("归属于上市公司股东的扣除非经常性损益的净利润", "扣非归母净利润")
    text = re.sub("扣除非经常性损益后的?归母净利润", "扣非归母净利润", text).replace("归属于母公司股东的净利润", "归母净利润")
    names = ROW.findall(text)
    if not names:
        return ""
    return names[-1].replace("归属于上市公司股东的", "归母").replace("扣非净利润", "扣非归母净利润").replace("产生的", "").replace("流量净额", "流净额")


def number(m):
    return Decimal(m[0].replace(",", ""))


@dataclass(frozen=True)
class Amount:
    yuan: Decimal
    name: str
    line: str
    column: int = 0
    period: str = ""


def amounts(quote, prefix):
    header = list(HEADER.finditer(prefix))
    unit = header[-1][1] if header else None
    last = ""
    quote = re.sub(r"(?<=\d)\s*\n\s*(?=(?:亿|万|千)?元)", "", quote)
    balance = bool(re.search(r"项目\s*20\d\d年\d+月\d+日20\d\d年12月31日", re.sub(r"\s+", "", prefix + quote)))
    quarterly_table = "本报告期" in quote and "年初至报告期末" in quote
    for line in quote.splitlines():
        inline = re.search(r"[（(](亿元|万元|元)[）)]", line)
        match = HEADER.search(line)
        if match:
            unit = match[1]
        column = 0
        for m in NUMBER.finditer(line):
            tail = line[m.end():]
            explicit = MONEY.match(tail)
            # 只对具有财务表数值形式的单元格继承表头单位。
            if explicit:
                scale = explicit[1]
            elif inline and m.start() > inline.end():
                scale = inline[1]
            elif (unit in SCALE and ("," in m[0] or abs(number(m)) >= 10000)
                  and not re.match(r"\s*[%股日年月万亿吨米元倍/]", tail)):
                scale = unit
            else:
                continue
            before = line[:m.start()]
            if re.search(r"(?:美元|港元|欧元|美|港|欧)$", before):
                continue
            name = field(before) or (field(last + before) if before.strip() else "")
            if "扣除非" in last and "经常性损益" in before:
                name = "扣非归母净利润"
            column += 1
            period = ("期初" if column == 2 else "期末") if balance else ""
            if quarterly_table:
                # 三季报首表通常同时列出本季和年初至今，现金流的本季列可能为“不适用”。
                period = "累计" if column > 1 or "不适用" in before else "单季"
            yield Amount(number(m) * SCALE[scale], name, line, column, period)
        last = line


def dates(quote, title):
    compact = re.sub(r"\s+", "", quote)
    calendar = [(int(y), int(m), int(d)) for y,m,d in ISO.findall(quote)]
    calendar.extend((int(y or 0), int(m), int(d or 0)) for y,m,d in DATE.findall(compact))
    report = REPORT.search(re.sub(r"\s+", "", title))
    if report:
        year, kind = report.groups()
        month, day = {"年度":(12,31), "半年度":(6,30), "一季度":(3,31), "三季度":(9,30)}[kind.removeprefix("第")]
        calendar.append((int(year),month,day))
    return calendar


def check_dates(text, calendar, disclosures, event_dates):
    missing = []
    def check(m):
        y, month, day = (int(t or 0) for t in m.groups())
        nearby = text[max(0,m.start()-8):m.start()] + text[m.end():m.end()+8]
        if re.match(r"[^，。；]{1,14}公告", text[m.end():]):
            nearby += "公告"
        event = re.search("实施|成交|交易|完成回购", nearby) and not re.match("公告|披露|发布",text[m.end():])
        if not day and "至" in nearby and re.search("公告|披露|发布|推进",text[m.end():m.end()+8]):
            nearby += "公告"
        disclosure = re.search("公告|披露|发布|研报", nearby) and not event
        pool = event_dates if event else calendar + (disclosures if disclosure else [])
        if not any((not y or y == yy) and month == mm and (not day or day == dd) for yy,mm,dd in pool):
            missing.append(m[0])
        return " "
    return DATE.sub(check, text), missing


def money_matches(value, unit, context, candidates):
    name = field(re.split(r"[。；，、]", context)[-1])
    prior = re.search(r"期初(?:余额)?(?:为|约)?$", context)
    markers = re.findall("单季|前三季度|年初至报告期末|累计", context.split("。")[-1])
    period = ("单季" if markers[-1] == "单季" else "累计") if markers else ""
    for item in candidates:
        if item.period in ("累计","单季") and period and item.period != period:
            continue
        if name and item.name and name != item.name:
            continue
        # 变动表中只有第一列能证明期初余额。
        if prior and item.name and (item.period == "期末" or (item.column > 1 and item.period != "期初")):
            continue
        with localcontext() as ctx:
            ctx.prec = max(50, len(item.yuan.as_tuple().digits) + abs(value.as_tuple().exponent) + 2)
            converted = item.yuan / SCALE[unit]
            if converted < 0 and re.search(r"损失(?:合计|约|为)*$",context) and "损失" in item.line:
                converted = -converted
            if converted.quantize(value, rounding=ROUND_HALF_UP) == value:
                return True
    return False


def check_numbers(text, pairs):
    raw, rates, per_share = set(), set(), set()
    calendar, disclosures, candidates, event_dates = [], [], [], []
    for ev, src in pairs:
        quote = clean(ev.quote)
        title = src.title if src else ""
        prefix = ""
        if src and ev.locator.span and src.text_body:
            pos = ev.locator.span[0]
            prefix = src.text_body[max(0,pos-2400):pos]
        report = REPORT.search(re.sub(r"\s+", "", title))
        if report:
            year = int(report[1])
            if report[2] == "年度" and ("上年同期" in quote or re.search(
                rf"{year}年度?{year-1}年度?", re.sub(r"\s+", "", prefix + quote)
            )):
                raw.add(Decimal(year - 1))
            if "三季度" in report[2]:
                text = re.sub(rf"{year}年1[-—至]9月", f"{year}年前三季度", text)
        if src and src.disclosed_at and src.doc_type in ("announcement","research_report"):
            d = src.disclosed_at
            disclosures.append((d.year,d.month,d.day))
        calendar.extend(dates(quote, title))
        # 公告目录中的日期仅代表披露时间，不能单凭它确认交易日。
        if not re.search(r"^\s*\d{4}-\d\d-\d\d\s*(公告|研报)[：:]", quote):
            event_dates.extend(dates(quote, ""))
        if not re.search(r"币种\s*[:：]\s*(?:美元|港元|欧元)",quote):
            candidates.extend(amounts(quote, prefix))
        if re.search(r"损失(?:合计|约|为)*[\d,]+", text) and "损失" in quote:
            for line in quote.splitlines():
                if line.startswith("合计 -") and "减值损失" in quote and "单位：元" in quote:
                    m = NUMBER.search(line)
                    if m:
                        candidates.append(Amount(number(m), "", "损失" + line))
        raw.update(number(m) for m in NUMBER.finditer(quote))
        quarterly = "本报告期" in prefix + quote and "年初至报告期末" in prefix + quote
        for line in quote.splitlines():
            # 股数区间里的连接号不代表负值。
            for upper in re.findall(r"万股(?:[(（]含[)）])?\s*[-－]\s*(\d+(?:\.\d+)?)\s*万股", line):
                raw.add(Decimal(upper))
            if "持股比例(%)" in quote:
                rate = re.search(r"(\d+(?:\.\d+)?)\s*(?:设立|收购)\s*$", line)
                if rate:
                    rates.add(Decimal(rate[1]))
            if (re.search(r"基本每股收益\s*稀释每股收益", quote)
                    and "归属于公司普通股股东的净利润" in line):
                cells = list(NUMBER.finditer(line))
                if len(cells) == 3:
                    per_share.add(("基本", number(cells[1]), ""))
                    per_share.add(("稀释", number(cells[2]), ""))
            eps = re.search(r"(基本|稀释)?每股收益\s*[（(]元[/／]股[）)]", line)
            if eps:
                kind = eps[1] or ""
                cells = list(NUMBER.finditer(line[eps.end():]))
                if cells:
                    per_share.add((kind, number(cells[0]), "单季" if quarterly else ""))
                if quarterly and len(cells) >= 4:
                    per_share.add((kind, number(cells[2]), "累计"))
        # 百分数要求明确符号或同表的比例列，不用金额、股数等裸数替代。
        rate_table = re.search(r"[（(]\s*%\s*[）)]|百分比|比例\s*%", prefix[-600:] + quote)
        for m in NUMBER.finditer(quote):
            tail = quote[m.end():].lstrip()
            if tail.startswith(("%", "个百分点")) or (
                rate_table and not MONEY.match(tail) and not re.match(r"[年月日股吨米万亿]", tail)
                and "." in m[0] and abs(number(m)) < 10000
            ):
                rates.add(number(m))
    # 仅在整组样本已逐年复算通过时，允许 EPS 端点省略“/股”。
    if "每股收益" in text and verified_forecast_ranges(text, "\n".join(ev.quote for ev, _ in pairs)):
        text = re.sub(
            r"每股收益[^，；。]{0,24}?\d+\.\d+(?:元(?:/股)?)?至\d+\.\d+元(?:/股)?",
            lambda span: re.sub("元(?!/股)", "元/股", span[0]), text, count=1,
        )
    text, missing = check_dates(clean(text), calendar, disclosures, event_dates)
    years = {y for y,_,_ in calendar}
    for m in NUMBER.finditer(text):
        v = number(m)
        tail, before = text[m.end():], text[:m.start()]
        unit = MONEY.match(tail)
        if unit:
            if unit[1] == "元" and re.search(r"每股收益(?:为|约)?$", before):
                markers = re.findall("单季|前三季度|年初至报告期末|累计", before.split("。")[-1])
                scope = ("单季" if markers[-1] == "单季" else "累计") if markers else ""
                wanted = re.search(r"(基本|稀释)?每股收益(?:为|约)?$", before)[1]
                if any(v == val and (not wanted or wanted == kind) and
                       (not scope or not col or scope == col) for kind,val,col in per_share):
                    continue
            if v > 0 and re.search(r"净流出(?:约|为)?$",before):
                v = -v
            if not money_matches(v, unit[1], before, candidates):
                missing.append(m[0] + unit[1])
        elif tail.startswith("年") and v in years:
            continue
        elif tail.lstrip().startswith(("%", "个百分点")):
            if v not in rates and not (re.search(r"(降|下降|减少)$",before) and -v in rates):
                missing.append(m[0] + "%")
        elif v not in raw:
            missing.append(m[0])
    return list(dict.fromkeys(missing))


def period_issues(text, pairs):
    issues = []
    if re.search("主要为|主要系|主要因为",text):
        for clause in re.split("[；。]", text):
            if not re.search("主要为|主要系|主要因为",clause):
                continue
            months = re.findall(r"(\d{1,2})月末", clause)
            if months:
                reason = re.split("主要为|主要系|主要因为",clause)[-1][:6]
                for ev,src in pairs:
                    if src and reason in re.sub(r"\s+","",ev.quote):
                        report = REPORT.search(src.title)
                        if report and int(months[-1]) != {"年度":12, "半年度":6, "一季度":3, "三季度":9}[report[2].removeprefix("第")]:
                            issues.append("变动归因与报告期不一致")
    return issues


def verified_forecast_ranges(text, quote):
    """只认可年份、样本、量纲和端点明确的简单全样本区间。"""
    reports = [line for line in quote.splitlines() if "研报：" in line]
    if len(reports) < 2 or re.search(r"剔除|集中|分布|季报后|中位|平均", text):
        return False
    dates_used = set(re.findall(r"(20\d{2})年(?:每股收益|EPS|预测)", text))
    if len(dates_used) != 1:
        return False
    year = dates_used.pop()
    for label, kind, suffix, unit in [
        (r"每股收益|EPS", "收益", r"元(?:/股)?", "元/股"),
        ("市盈率", "市盈率", "倍", "倍"),
    ]:
        if not re.search(label, text):
            continue
        pair = re.search(rf"(?:{label})[^，；。]{{0,24}}?(\d+\.\d+)(?:{suffix})?至(\d+\.\d+){suffix}", text)
        if not pair:
            return False
        values = [re.search(rf"{year}E\s*{kind}\s*(\d+(?:\.\d+)?)\s*{unit}", line) for line in reports]
        if not all(values):
            return False
        sample = [Decimal(v[1]) for v in values]
        if (min(sample), max(sample)) != (Decimal(pair[1]), Decimal(pair[2])):
            return False
    return "每股收益" in text or "EPS" in text


def scope_issues(text, quote):
    """金额一致仍不足以证明归因、审批、列报范围或预测样本。"""
    issues = []
    flat = re.sub(r"\s+", "",quote)
    if "含一年内到期部分" in flat and re.search(r"长期借款|应付债券",text) and "一年内到期" not in text:
        issues.append("需注明债务包含一年内到期部分")
    if "大量转固" in text and "转固" not in flat:
        issues.append("余额变动不能证明转固规模")
    if "董事会审议" in text and not re.search("董事会.{0,20}审议",flat):
        issues.append("标题不能单独证明董事会审议")
    if re.search("仅有题录|只有题录",text) and "仅公告题录" not in flat:
        issues.append("需核实正文可用情况")
    if re.search("加速转固|转固加速",text) and not re.search("加速转固|转固加速",flat):
        issues.append("余额变动不能证明转固速度")
    for reason in re.findall(r"公司解释为([^。；]+?)所致",text):
        if any(part not in flat for part in re.split("[和及、]", reason) if len(part) >= 3):
            issues.append("归因需补引公司说明")
    if "仅有题录" in text and "公告：" in flat and re.search("紧缺|承压|供不应求",text):
        issues.append("公告题录不证明供需判断")
    # 项目简称若包含原文没有的地点，不凭产线规模认定项目身份。
    for place in re.findall(r"(?:^|[、，；])([\u4e00-\u9fff]{2,4})年产\d", text):
        if place.removesuffix("新建") not in flat:
            issues.append("项目限定词缺少原文：" + place)
    if "研报：" in flat and re.search("预测区间|预测集中|预测分布|剔除.{0,10}最高|每股收益.{0,18}至",text):
        if not verified_forecast_ranges(text, quote):
            issues.append("多机构预测范围须按样本、年份及发布日期复算")
    if "归因于" in text and "研报：" in flat and "仅题录" in flat and "归因于" not in flat:
        issues.append("机构归因需补引研报正文")
    return issues
