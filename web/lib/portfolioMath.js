// 仓位与账户模拟的本地精确计算：十进制字符串 → BigInt 定点数 / 有理数，
// 避免浮点误差影响尾部权重、盈亏分布与贡献分解校验。

export const TAIL_PCTS = [5, 10, 20, 30];
export const MIN_WINDOWS = 500;

export function parseDecimal(text) {
  const m = /^([+-]?)(\d+)(?:\.(\d+))?$/.exec(String(text ?? "").trim());
  if (!m) return null;
  const frac = m[3] || "";
  const digits = BigInt(m[2] + frac);
  return { int: (m[1] === "-" ? -1n : 1n) * digits, scale: frac.length };
}

export function parseYuanInt(text, { allowZero = false } = {}) {
  const raw = String(text ?? "").trim();
  if (!/^\d+$/.test(raw)) return null;
  const n = Number(raw);
  if (!Number.isSafeInteger(n)) return null;
  if (!allowZero && n <= 0) return null;
  return n;
}

export function canonicalSymbol(raw) {
  const s = String(raw ?? "").trim().toUpperCase();
  if (/^(SH|SZ|BJ)\d{6}$/.test(s)) return s.slice(2);
  const demoAliases = { DEMO: "DEMO01", "DEMO:甲": "DEMO01", "DEMO:乙": "DEMO02" };
  return demoAliases[s] || s;
}

export function isValidSymbol(raw) {
  const s = canonicalSymbol(raw);
  if (s === "DEMO" || s === "DEMO01" || s === "DEMO02") return true;
  if (!/^\d{6}$/.test(s)) return false;
  return "01345689".includes(s[0]);
}

export function isDemoSymbol(raw) {
  const s = canonicalSymbol(raw);
  return s === "DEMO" || s === "DEMO01" || s === "DEMO02";
}

// ---------------------------------------------------------------- 有理数

export function rat(num, den = 1n) {
  let n = BigInt(num);
  let d = BigInt(den);
  if (d === 0n) throw new Error("division by zero");
  if (d < 0n) {
    n = -n;
    d = -d;
  }
  return { num: n, den: d };
}

export function ratAdd(a, b) {
  return rat(a.num * b.den + b.num * a.den, a.den * b.den);
}

export function ratSub(a, b) {
  return rat(a.num * b.den - b.num * a.den, a.den * b.den);
}

export function ratCmp(a, b) {
  const diff = a.num * b.den - b.num * a.den;
  return diff > 0n ? 1 : diff < 0n ? -1 : 0;
}

export function ratSign(a) {
  return a.num > 0n ? 1 : a.num < 0n ? -1 : 0;
}

function divHalfUp(numerator, denominator) {
  const negative = numerator < 0n !== denominator < 0n;
  const a = numerator < 0n ? -numerator : numerator;
  const b = denominator < 0n ? -denominator : denominator;
  let q = a / b;
  const r = a % b;
  if (r * 2n >= b) q += 1n;
  return negative ? -q : q;
}

export function ratToCents(r) {
  return divHalfUp(r.num * 100n, r.den);
}

// ---------------------------------------------------------------- 格式化

export function formatCents(cents, signed = false) {
  const c = BigInt(cents);
  const negative = c < 0n;
  const v = negative ? -c : c;
  const intPart = (v / 100n).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  const frac = (v % 100n).toString().padStart(2, "0");
  const sign = negative ? "-" : signed ? "+" : "";
  return `${sign}${intPart}.${frac}`;
}

export function formatYuanInt(yuanInt, signed = false) {
  return formatCents(BigInt(yuanInt) * 100n, signed);
}

export function formatMoneyRat(r, { signed = false } = {}) {
  const cents = ratToCents(r);
  const negative = cents < 0n;
  const body = formatCents(negative ? -cents : cents);
  if (negative) return `-¥${body}`;
  if (signed && cents > 0n) return `+¥${body}`;
  return `¥${body}`;
}

export function formatSignedYuanRat(r) {
  const cents = ratToCents(r);
  const negative = cents < 0n;
  return `${negative ? "-" : ""}¥${formatCents(negative ? -cents : cents)}`;
}

export function formatPercentRat(r, digits = 2) {
  const factor = 10n ** BigInt(digits);
  const scaled = divHalfUp(r.num * 100n * factor, r.den);
  const negative = scaled < 0n;
  const v = negative ? -scaled : scaled;
  const intPart = v / factor;
  const fracRaw = (v % factor).toString().padStart(digits, "0");
  const frac = digits > 0 ? `.${fracRaw}` : "";
  return `${negative ? "-" : ""}${intPart}${frac}%`;
}

export function formatPercentPoints(r) {
  const scaled = divHalfUp(r.num * 10000n, r.den);
  const negative = scaled < 0n;
  const v = negative ? -scaled : scaled;
  const intPart = v / 100n;
  const frac = (v % 100n).toString().padStart(2, "0").replace(/0+$/, "");
  return `${negative ? "-" : ""}${intPart}${frac ? `.${frac}` : ""}`;
}

// ------------------------------------------------------------ 收益矩阵

export function prepareReturns(payload) {
  const symbols = Array.isArray(payload?.symbols) ? payload.symbols : [];
  const rows = Array.isArray(payload?.rows) ? payload.rows : [];
  const m = symbols.length;
  if (rows.length < MIN_WINDOWS) throw new Error("INSUFFICIENT_HISTORY");
  const parsedRows = rows.map((row) => {
    if (!Array.isArray(row.returns) || row.returns.length !== m) {
      throw new Error("收益矩阵维度不一致");
    }
    return row.returns.map((text) => {
      const d = parseDecimal(text);
      if (!d) throw new Error("收益格式错误");
      return d;
    });
  });
  let S = 0;
  for (const row of parsedRows) {
    for (const d of row) if (d.scale > S) S = d.scale;
  }
  const scaleUnit = 10n ** BigInt(S);
  const rInt = parsedRows.map((row) =>
    row.map((d) => (d.scale === S ? d.int : d.int * 10n ** BigInt(S - d.scale)))
  );
  return {
    symbols,
    rows,
    S,
    scaleUnit,
    rInt,
    source: payload.source,
    adjustment: payload.adjustment,
    effectiveAsOf: payload.effective_as_of,
    droppedCount: payload.dropped_count || 0,
    missingBySymbol: payload.missing_by_symbol || {},
    names: payload.names || {},
    lastClose: payload.last_close || {},
    horizonDays: payload.horizon_days,
  };
}

// 逐列损失：D_{k,i} = -R_{k,i} * v_i；返回列与逐行账户合计（单位 10^-S 元）
export function lossColumns(prepared, values) {
  const m = prepared.symbols.length;
  if (values.length !== m) throw new Error("持仓数量与收益列数不一致");
  const amounts = values.map((x) => BigInt(x));
  const cols = amounts.map((amount, i) =>
    prepared.rInt.map((row) => -row[i] * amount)
  );
  const total = prepared.rInt.map((_, k) => {
    let sum = 0n;
    for (let i = 0; i < m; i += 1) sum += cols[i][k];
    return sum;
  });
  return { cols, total };
}

// 精确离散尾部：返回权重分子（公分母 weightDen）与 ES 分子
export function tailSummary(losses, pct) {
  const n = losses.length;
  if (n < MIN_WINDOWS || !TAIL_PCTS.includes(pct)) {
    throw new Error("invalid sample or tail percentage");
  }
  const sorted = [...losses].sort((a, b) => (b > a ? 1 : b < a ? -1 : 0));
  const idx = Math.floor((n * pct) / 100);
  const q = sorted[idx];
  let g = 0;
  let e = 0;
  for (const v of losses) {
    if (v > q) g += 1;
    else if (v === q) e += 1;
  }
  const H = BigInt(n) * BigInt(pct);
  const weightDen = H * BigInt(e);
  const shareNum = H - 100n * BigInt(g);
  const highNum = 100n * BigInt(e);
  const weights = new Array(n);
  let esNum = 0n;
  let weightSum = 0n;
  for (let k = 0; k < n; k += 1) {
    const v = losses[k];
    const wn = v > q ? highNum : v === q ? shareNum : 0n;
    weights[k] = wn;
    weightSum += wn;
    esNum += wn * v;
  }
  if (weightSum !== weightDen) throw new Error("尾部权重校验失败");
  return { pct, n, q, g, e, shareNum, weights, weightDen, esNum };
}

export function esRat(prepared, tail) {
  return rat(tail.esNum, tail.weightDen * prepared.scaleUnit);
}

export function varRat(prepared, tail) {
  return rat(tail.q, prepared.scaleUnit);
}

export function scaledRat(prepared, scaledInt) {
  return rat(scaledInt, prepared.scaleUnit);
}

export function distribution(prepared, losses) {
  const n = losses.length;
  if (n === 0) throw new Error("empty sample");
  let profit = 0;
  let flat = 0;
  let loss = 0;
  let sumLoss = 0n;
  let maxLoss = 0n;
  for (const v of losses) {
    if (v > 0n) {
      loss += 1;
      sumLoss += v;
      if (v > maxLoss) maxLoss = v;
    } else if (v === 0n) {
      flat += 1;
    } else {
      profit += 1;
    }
  }
  return {
    n,
    profitCount: profit,
    flatCount: flat,
    lossCount: loss,
    profitRatio: rat(profit, n),
    flatRatio: rat(flat, n),
    lossRatio: rat(loss, n),
    avgLoss: loss > 0 ? rat(sumLoss, BigInt(loss) * prepared.scaleUnit) : null,
    maxLoss: rat(maxLoss, prepared.scaleUnit),
  };
}

export function frequencyAtLeast(prepared, losses, dRat) {
  const unit = prepared.scaleUnit;
  const threshold = dRat.num * unit;
  let count = 0;
  for (const v of losses) {
    if (v * dRat.den >= threshold) count += 1;
  }
  return { count, total: losses.length, ratio: rat(count, losses.length) };
}

export function histogram(prepared, losses, binCount = 20) {
  const n = losses.length;
  const pnl = losses.map((v) => -v);
  let min = pnl[0];
  let max = pnl[0];
  for (const v of pnl) {
    if (v < min) min = v;
    if (v > max) max = v;
  }
  const unit = prepared.scaleUnit;
  const span = max - min;
  if (span === 0n) {
    return {
      min,
      max,
      single: true,
      bins: [{ lo: rat(min, unit), hi: rat(max, unit), count: n, ratio: rat(n, n), index: 0 }],
    };
  }
  const B = BigInt(binCount);
  const counts = new Array(binCount).fill(0);
  for (const v of pnl) {
    let idx = Number(((v - min) * B) / span);
    if (idx >= binCount) idx = binCount - 1;
    if (idx < 0) idx = 0;
    counts[idx] += 1;
  }
  const total = counts.reduce((a, b) => a + b, 0);
  if (total !== n) throw new Error("直方图次数合计不等于样本数");
  const bins = counts.map((count, i) => ({
    lo: rat(min * B + span * BigInt(i), B * unit),
    hi: rat(min * B + span * BigInt(i + 1), B * unit),
    count,
    ratio: rat(count, n),
    index: i,
  }));
  return { min, max, single: false, bins };
}

// -------------------------------------------------------------- 单股计算

export function evaluateSingle(prepared, symbolIndex, investYuan) {
  const unitLosses = prepared.rInt.map((row) => -row[symbolIndex]);
  const unitTail = tailSummary(unitLosses, 5);
  const unitEs = esRat(prepared, unitTail);
  const x = BigInt(investYuan);
  const losses = unitLosses.map((v) => v * x);
  const dist = distribution(prepared, losses);
  const tails = {};
  for (const pct of TAIL_PCTS) {
    tails[pct] = esRat(prepared, tailSummary(losses, pct));
  }
  return {
    unitEs,
    losses,
    dist,
    tails,
    histogram: histogram(prepared, losses),
  };
}

export function positionLimit(cashYuan, budgetYuan, unitEs) {
  if (unitEs.num <= 0n) {
    return {
      disabled: true,
      reason:
        unitEs.num < 0n
          ? "过去这段历史里，最差 5% 的时段平均仍盈利，按亏损预算算不出参考上限。"
          : "过去这段历史里，最差 5% 的时段平均没有亏损，参考上限暂时无法给出。",
      limitYuan: null,
      binding: null,
    };
  }
  const cash = BigInt(cashYuan);
  const budget = BigInt(budgetYuan);
  const cap = (budget * unitEs.den) / unitEs.num;
  const limit = cap < cash ? cap : cash;
  const cashBinding = budget * unitEs.den >= cash * unitEs.num;
  return {
    disabled: false,
    limitYuan: Number(limit),
    binding: cashBinding ? "cash" : "risk_budget",
  };
}

// -------------------------------------------------------------- 账户计算

export function evaluateAccount(prepared, { valuesPre, candidateIndex, investYuan }) {
  const amountsPre = valuesPre.map((x) => BigInt(x));
  const amountsPost = amountsPre.map((v, i) =>
    i === candidateIndex ? v + BigInt(investYuan) : v
  );
  const pre = lossColumns(prepared, amountsPre);
  const post = lossColumns(prepared, amountsPost);
  const preTail = tailSummary(pre.total, 5);
  const postTail = tailSummary(post.total, 5);
  const preEs = esRat(prepared, preTail);
  const postEs = esRat(prepared, postTail);
  return {
    amountsPre,
    amountsPost,
    pre,
    post,
    preTail,
    postTail,
    preEs,
    postEs,
    deltaEs: ratSub(postEs, preEs),
    preDist: distribution(prepared, pre.total),
    postDist: distribution(prepared, post.total),
  };
}

export function contributions(prepared, lossCols, tail) {
  const { cols } = lossCols;
  const den = tail.weightDen * prepared.scaleUnit;
  const cesNum = cols.map((col) => {
    let sum = 0n;
    for (let k = 0; k < col.length; k += 1) {
      if (tail.weights[k] !== 0n) sum += tail.weights[k] * col[k];
    }
    return sum;
  });
  let sumCes = 0n;
  for (const x of cesNum) sumCes += x;
  if (sumCes !== tail.esNum) throw new Error("贡献合计与 ES 不一致");
  let weightSum = 0n;
  for (const w of tail.weights) weightSum += w;
  if (weightSum !== tail.weightDen) throw new Error("尾部权重合计不为 1");
  return { ces: cesNum.map((n) => rat(n, den)), cesNum, den };
}

export function worstWindows(prepared, lossCols, tail, limit = 60) {
  const { cols, total } = lossCols;
  const weights = tail.weights;
  const rows = [];
  for (let k = 0; k < total.length; k += 1) {
    if (weights[k] <= 0n) continue;
    rows.push(k);
  }
  rows.sort((a, b) => {
    if (total[b] !== total[a]) return total[b] > total[a] ? 1 : -1;
    return a - b;
  });
  const totalCount = rows.length;
  const picked = rows.slice(0, limit).map((k) => ({
    index: k,
    start: prepared.rows[k].start,
    end: prepared.rows[k].end,
    totalLoss: scaledRat(prepared, total[k]),
    assetLosses: cols.map((col) => scaledRat(prepared, col[k])),
  }));
  return { totalCount, rows: picked };
}

export function budgetState(yuanInt, budgetYuan, limitYuan, esRatValue) {
  const esCents = ratToCents(esRatValue);
  const budgetCents = BigInt(budgetYuan) * 100n;
  const diffCents = esCents - budgetCents;
  const exactEqual =
    BigInt(yuanInt) * esRatValue.num === BigInt(budgetYuan) * esRatValue.den;
  let state = "within";
  if (limitYuan !== null && yuanInt > limitYuan) state = "over";
  else if (limitYuan !== null && yuanInt === limitYuan && exactEqual) state = "reached";
  return { state, esCents, diffCents };
}

export function esText(r) {
  const sign = ratSign(r);
  if (sign > 0) return `平均亏 ${formatMoneyRat(r)}`;
  if (sign < 0) return `平均仍盈利 ${formatMoneyRat(rat(-r.num, r.den))}`;
  return "平均不亏不赚（¥0.00）";
}

export function errorExtraText(payload) {
  if (!payload || typeof payload !== "object") return "";
  if (payload.rows_available === undefined) return "";
  const parts = [`实际可用 ${payload.rows_available} 段，最低需要 ${payload.min_required} 段`];
  if (payload.dropped_count) parts.push(`剔除缺价窗口 ${payload.dropped_count} 段`);
  return parts.join("；");
}

// ------------------------------------------------------ V0.4 基金穿透与方案

export function isFundSymbol(code, disclosures) {
  const key = canonicalSymbol(code);
  if (
    disclosures &&
    disclosures.funds &&
    Object.prototype.hasOwnProperty.call(disclosures.funds, key)
  ) {
    return true;
  }
  if (key === "DEMO02") return true;
  return /^\d{6}$/.test(key) && (key[0] === "5" || key[0] === "1");
}

export function isStockSymbol(code) {
  const key = canonicalSymbol(code);
  if (key === "DEMO" || key === "DEMO01") return true;
  return /^\d{6}$/.test(key) && "034689".includes(key[0]);
}

export function buildPlansForAccount({ valuesPre, candidateIndex, cashYuan, investYuan }) {
  const x = Number(investYuan);
  const amounts = [...new Set([0, Math.floor(x / 2), x])].sort((a, b) => a - b);
  const baseTotal =
    BigInt(cashYuan) +
    valuesPre.reduce((acc, v) => acc + BigInt(v), 0n);
  return amounts.map((s) => {
    const values = valuesPre.map((v, i) =>
      i === candidateIndex ? BigInt(v) + BigInt(s) : BigInt(v)
    );
    return {
      amountYuan: s,
      values,
      cashYuan: cashYuan - s,
      totalYuan: Number(baseTotal),
    };
  });
}

// 一层基金穿透：金额单位统一为 10^-unitScale 元，保证精确可校验
export function lookThrough({ plan, symbols, disclosures, fallbackNames = {} }) {
  const fundsData = disclosures?.funds || {};
  const industryRaw = disclosures?.industry_map || {};
  const industryMap = {};
  for (const [k, v] of Object.entries(industryRaw)) {
    if (typeof v === "string" && v.trim()) industryMap[canonicalSymbol(k)] = v.trim();
  }

  const keys = symbols.map((s) => canonicalSymbol(s));
  let Sw = 0;
  for (const entry of Object.values(fundsData)) {
    if (!entry || entry.status !== "ok" || !Array.isArray(entry.items)) continue;
    for (const item of entry.items) {
      const parsed = parseDecimal(item?.weight);
      if (parsed && parsed.scale > Sw) Sw = parsed.scale;
    }
  }
  const unit = 10n ** BigInt(Sw);
  const unitDen = unit;
  const toYuan = (units) => rat(units, unitDen);

  const totalUnits = BigInt(plan.totalYuan) * unit;
  const cashUnits = BigInt(plan.cashYuan) * unit;

  const direct = new Map();
  const indirect = new Map();
  const fundDetails = [];
  const warnings = [];
  let totalFundUnits = 0n;
  let identifiedFundUnits = 0n;
  let unknownFundUnits = 0n;
  let unknownDisclosureUnits = 0n;
  let unknownOtherUnits = 0n;

  for (let i = 0; i < keys.length; i += 1) {
    const key = keys[i];
    const valueYuan = BigInt(plan.values[i] ?? 0);
    if (valueYuan === 0n) continue;
    const entry = fundsData[key];
    const fundLike = isFundSymbol(key, disclosures);
    if (fundLike) {
      const valueUnits = valueYuan * unit;
      totalFundUnits += valueUnits;
      if (!entry || entry.status !== "ok") {
        const reason = entry?.reason || "没有可用的基金披露";
        unknownFundUnits += valueUnits;
        unknownDisclosureUnits += valueUnits;
        fundDetails.push({
          fund: key,
          fundName: entry?.fund_name || fallbackNames[key] || key,
          fundValueUnits: valueUnits,
          status: "unknown",
          reason,
          contributions: [],
        });
        warnings.push(`${key} 间接持仓未知：${reason}`);
        continue;
      }
      const rawItems = Array.isArray(entry.items) ? entry.items : [];
      let sumWeights = 0n;
      let recognizedWeights = 0n;
      const parsedContrib = [];
      let valid = true;
      for (const item of rawItems) {
        const w = parseDecimal(item?.weight);
        if (!w || w.int < 0n) {
          valid = false;
          break;
        }
        const wScaled = w.int * 10n ** BigInt(Sw - w.scale);
        sumWeights += wScaled;
        const itemKey = canonicalSymbol(item?.symbol);
        if (isStockSymbol(itemKey)) {
          recognizedWeights += wScaled;
          parsedContrib.push({ key: itemKey, name: item?.name || fallbackNames[itemKey] || itemKey, weightStr: item?.weight });
        }
      }
      if (!valid || sumWeights > unit || recognizedWeights <= 0n) {
        const reason = "披露权重异常或没有可识别的股票明细";
        unknownFundUnits += valueUnits;
        unknownDisclosureUnits += valueUnits;
        fundDetails.push({
          fund: key,
          fundName: entry.fund_name || fallbackNames[key] || key,
          fundValueUnits: valueUnits,
          status: "unknown",
          reason,
          contributions: [],
        });
        warnings.push(`${key} 间接持仓未知：${reason}`);
        continue;
      }
      identifiedFundUnits += valueYuan * recognizedWeights;
      const contributions = [];
      for (const pc of parsedContrib) {
        const wParsed = parseDecimal(pc.weightStr);
        const wScaled = wParsed.int * 10n ** BigInt(Sw - wParsed.scale);
        const amountUnits = valueYuan * wScaled;
        indirect.set(pc.key, (indirect.get(pc.key) || 0n) + amountUnits);
        contributions.push({
          symbol: pc.key,
          name: pc.name,
          weight: rat(wParsed.int, 10n ** BigInt(wParsed.scale)),
          amountUnits,
        });
      }
      const recognizedUnits = valueYuan * recognizedWeights;
      const remainder = valueUnits - recognizedUnits;
      unknownFundUnits += remainder;
      fundDetails.push({
        fund: key,
        fundName: entry.fund_name || fallbackNames[key] || key,
        fundValueUnits: valueUnits,
        status: "ok",
        reportEnd: entry.report_end,
        publishedAt: entry.published_at,
        availableAt: entry.available_at,
        availabilityAssumption: entry.availability_assumption,
        source: entry.source,
        weightBasis: entry.weight_basis,
        identifiedWeight: entry.identified_weight,
        contributions,
        unrecognizedUnits: remainder,
        reason: null,
      });
    } else if (isStockSymbol(key)) {
      direct.set(key, (direct.get(key) || 0n) + valueYuan * unit);
    } else {
      unknownOtherUnits += valueYuan * unit;
      warnings.push(`${key} 无法识别为股票或基金，金额计入未识别`);
    }
  }

  const stockKeys = [...new Set([...direct.keys(), ...indirect.keys()])].sort();
  const byStock = {};
  const byIndustryMap = new Map();
  let industryUnknownUnits = 0n;
  let knownUnits = 0n;
  for (const key of stockKeys) {
    const directUnits = direct.get(key) || 0n;
    const indirectUnits = indirect.get(key) || 0n;
    const totalStockUnits = directUnits + indirectUnits;
    knownUnits += totalStockUnits;
    const industry = industryMap[key] || null;
    if (industry) {
      byIndustryMap.set(industry, (byIndustryMap.get(industry) || 0n) + totalStockUnits);
    } else {
      industryUnknownUnits += totalStockUnits;
    }
    byStock[key] = {
      symbol: key,
      name: fallbackNames[key] || key,
      directUnits,
      indirectUnits,
      totalUnits: totalStockUnits,
      weight: rat(totalStockUnits, totalUnits),
      industry,
    };
  }

  const unknownTotalUnits = unknownFundUnits + unknownOtherUnits;
  if (knownUnits + unknownTotalUnits + cashUnits !== totalUnits) {
    throw new Error("穿透金额合计校验失败");
  }
  const industrySum =
    [...byIndustryMap.values()].reduce((acc, v) => acc + v, 0n) + industryUnknownUnits;
  if (industrySum + unknownTotalUnits + cashUnits !== totalUnits) {
    throw new Error("行业金额合计校验失败");
  }

  const indirectDetailsByStock = {};
  for (const detail of fundDetails) {
    if (detail.status !== "ok") continue;
    for (const c of detail.contributions) {
      if (!indirectDetailsByStock[c.symbol]) indirectDetailsByStock[c.symbol] = [];
      indirectDetailsByStock[c.symbol].push({
        fund: detail.fund,
        fundName: detail.fundName,
        fundValueUnits: detail.fundValueUnits,
        weight: c.weight,
        amountUnits: c.amountUnits,
        reportEnd: detail.reportEnd,
        publishedAt: detail.publishedAt,
        availableAt: detail.availableAt,
        availabilityAssumption: detail.availabilityAssumption,
        source: detail.source,
      });
    }
  }

  return {
    amountYuan: plan.amountYuan,
    cashYuan: plan.cashYuan,
    totalYuan: plan.totalYuan,
    unitScale: Sw,
    toYuan,
    totalUnits,
    byStock,
    byIndustry: [...byIndustryMap.entries()]
      .map(([industry, units]) => ({
        industry,
        units,
        weight: rat(units, totalUnits),
      }))
      .sort((a, b) => (b.units > a.units ? 1 : b.units < a.units ? -1 : 0)),
    industryUnknownUnits,
    industryUnknownWeight: rat(industryUnknownUnits, totalUnits),
    unknownFundUnits,
    unknownFundWeight: rat(unknownFundUnits, totalUnits),
    unknownDisclosureUnits,
    unknownDisclosureWeight: rat(unknownDisclosureUnits, totalUnits),
    unknownTotalUnits,
    unknownOtherUnits,
    cashUnits,
    cashWeight: rat(cashUnits, totalUnits),
    fundCoverage: totalFundUnits > 0n ? rat(identifiedFundUnits, totalFundUnits) : null,
    stockCoverage: rat(knownUnits, totalUnits),
    fundDetails,
    indirectDetailsByStock,
    warnings,
  };
}

// ------------------------------------------------------ V0.5 效用与方案比较

export function formatMoneyNumber(value) {
  if (!Number.isFinite(value)) return "—";
  const negative = value < 0;
  const abs = Math.abs(value);
  const cents = BigInt(Math.round((abs + Number.EPSILON) * 100));
  return `${negative ? "-" : ""}¥${formatCents(cents)}`;
}

export function ceFromWealthInts(wealthInts, totalYuan, scaleUnit, gamma) {
  const n = wealthInts.length;
  if (n === 0) return null;
  if (wealthInts.some((v) => v <= 0n)) return null;
  if (wealthInts.every((v) => v === wealthInts[0])) {
    return Number(wealthInts[0]) / Number(scaleUnit);
  }
  const W = Number(totalYuan);
  const denom = BigInt(totalYuan) * scaleUnit;
  const zs = wealthInts.map((v) => Number(v) / Number(denom));
  if (zs.some((z) => !Number.isFinite(z) || z <= 0)) return null;
  const logs = zs.map((z) => Math.log(z));
  if (gamma === 1) {
    let sum = 0;
    for (const t of logs) sum += t;
    const ce = W * Math.exp(sum / n);
    return Number.isFinite(ce) ? ce : null;
  }
  const y = logs.map((t) => (1 - gamma) * t);
  let m = -Infinity;
  for (const t of y) if (t > m) m = t;
  let sumExp = 0;
  for (const t of y) sumExp += Math.exp(t - m);
  const ce = W * Math.exp((m + Math.log(sumExp / n)) / (1 - gamma));
  return Number.isFinite(ce) ? ce : null;
}

const CE_GAMMAS = [1, 3, 6];

export function evaluatePlan(prepared, plan) {
  const totalYuan = plan.totalYuan;
  const scaleUnit = prepared.scaleUnit;
  const lossResult = lossColumns(prepared, plan.values);
  const losses = lossResult.total;
  const tail = tailSummary(losses, 5);
  const es = esRat(prepared, tail);
  const n = BigInt(losses.length);
  const WInt = BigInt(totalYuan) * scaleUnit;
  const wealthInts = losses.map((l) => WInt - l);
  let wealthSum = 0n;
  let minWealthInt = wealthInts[0];
  let maxWealthInt = wealthInts[0];
  for (const w of wealthInts) {
    wealthSum += w;
    if (w < minWealthInt) minWealthInt = w;
    if (w > maxWealthInt) maxWealthInt = w;
  }
  const meanWealth = rat(wealthSum, n * scaleUnit);
  const ceByGamma = {};
  let ceAvailable = true;
  if (wealthInts.some((w) => w <= 0n)) {
    ceAvailable = false;
    for (const g of CE_GAMMAS) ceByGamma[g] = null;
  } else {
    const minWealthNum = Number(minWealthInt) / Number(scaleUnit);
    const maxWealthNum = Number(maxWealthInt) / Number(scaleUnit);
    const meanWealthNum = Number(wealthSum) / Number(n * scaleUnit);
    for (const g of CE_GAMMAS) {
      const ce = ceFromWealthInts(wealthInts, totalYuan, scaleUnit, g);
      if (ce === null || !Number.isFinite(ce)) {
        ceAvailable = false;
        ceByGamma[g] = null;
        continue;
      }
      if (ce < minWealthNum - 0.011 || ce > maxWealthNum + 0.011) {
        throw new Error("确定性等价财富校验失败");
      }
      if (ce > meanWealthNum + 0.011) {
        throw new Error("确定性等价财富超过平均期末财富");
      }
      ceByGamma[g] = ce;
    }
  }
  return {
    amountYuan: plan.amountYuan,
    values: plan.values,
    cashYuan: plan.cashYuan,
    totalYuan,
    losses,
    tail,
    es,
    meanWealth,
    ceByGamma,
    ceAvailable,
    minWealth: rat(minWealthInt, scaleUnit),
    maxWealth: rat(maxWealthInt, scaleUnit),
  };
}

export function comparePlanEvaluations(evaluations, { budgetYuan = null, gamma = null } = {}) {
  const budgetProvided = budgetYuan !== null && budgetYuan !== undefined;
  const statusByPlan = evaluations.map((ev) => {
    if (!budgetProvided) return "unset";
    const lhs = ev.es.num;
    const rhs = BigInt(budgetYuan) * ev.es.den;
    if (lhs > rhs) return "over";
    if (lhs === rhs) return "reached";
    return "within";
  });
  const result = {
    budgetProvided,
    statusByPlan,
    feasibleIndices: [],
    leaders: [],
    reason: "ok",
  };
  if (!budgetProvided) {
    result.reason = "no_budget";
    return result;
  }
  const feasible = evaluations
    .map((_, i) => i)
    .filter((i) => statusByPlan[i] !== "over");
  result.feasibleIndices = feasible;
  if (gamma === null || gamma === undefined) {
    result.reason = "no_gamma";
    return result;
  }
  if (feasible.length === 0) {
    result.reason = "no_feasible";
    return result;
  }
  if (feasible.length === 1) {
    result.leaders = [feasible[0]];
    result.reason = "single_feasible";
    return result;
  }
  const missingCe = feasible.some((i) => evaluations[i].ceByGamma[gamma] === null || evaluations[i].ceByGamma[gamma] === undefined);
  if (missingCe) {
    result.reason = "incomplete_ce";
    return result;
  }
  let maxCe = -Infinity;
  for (const i of feasible) {
    const ce = evaluations[i].ceByGamma[gamma];
    if (ce > maxCe) maxCe = ce;
  }
  result.leaders = feasible.filter((i) => maxCe - evaluations[i].ceByGamma[gamma] < 0.01);
  result.reason = "highest_ce";
  return result;
}
