"use client";

import { useEffect, useRef, useState } from "react";
import { api } from "../lib/api";
import {
  budgetState,
  canonicalSymbol,
  errorExtraText,
  esText,
  evaluateSingle,
  formatCents,
  formatMoneyRat,
  formatPercentRat,
  formatYuanInt,
  frequencyAtLeast,
  positionLimit,
  prepareReturns,
  rat,
  ratCmp,
  parseYuanInt,
} from "../lib/portfolioMath";
import AccountPortfolio from "./AccountPortfolio";
import PortfolioHistogram from "./PortfolioHistogram";

const HORIZON_LABEL = {
  5: "约一周（5 个交易日）",
  20: "约一个月（20 个交易日）",
  60: "约三个月（60 个交易日）",
};
const FIXED_SCENARIOS = [
  { pct: 20, label: "涨 20%" },
  { pct: 10, label: "涨 10%" },
  { pct: -10, label: "跌 10%" },
  { pct: -20, label: "跌 20%" },
  { pct: -30, label: "跌 30%" },
];
const LOSS_CHOICES = [
  { value: "5", label: "5%" },
  { value: "10", label: "10%" },
  { value: "20", label: "20%" },
  { value: "30", label: "30%" },
  { value: "custom", label: "输入金额" },
];
const TAIL_CHOICES = [
  { value: 30, label: "最差 30%" },
  { value: 20, label: "最差 20%" },
  { value: 10, label: "最差 10%" },
  { value: 5, label: "最差 5%" },
];
const STATUS_META = {
  within: { label: "预算内", cls: "ok" },
  reached: { label: "达到预算", cls: "warn" },
  over: { label: "超出预算", cls: "bad" },
};
const BINDING_LABEL = {
  risk_budget: "受亏损预算限制",
  cash: "受闲置现金限制",
};
const SOURCE_LABEL = {
  fixture: "演示行情（模拟数据，不是真实价格）",
  tencent: "腾讯财经公开行情（已按分红送股调整）",
};
const ERROR_TITLE = {
  INVALID_INPUT: "请检查一下填写的内容",
  INSUFFICIENT_HISTORY: "历史数据不够，暂时算不了",
  INVALID_RISK: "暂时算不出参考上限",
  DATA_UNAVAILABLE: "行情暂时拿不到",
  REQUEST_FAILED: "网络好像出了点问题",
};
const RETRYABLE = new Set(["DATA_UNAVAILABLE", "REQUEST_FAILED"]);

function validateSingleInputs(cashText, budgetText) {
  const errs = {};
  const cash = parseYuanInt(cashText, { allowZero: false });
  if (cash === null) errs.cash = "请填一个大于 0 的整数金额（元）";
  const budget = parseYuanInt(budgetText, { allowZero: true });
  if (budget === null) errs.budget = "请填一个整数金额（元）";
  else if (cash !== null && budget > cash) errs.budget = "亏损预算不能超过闲置现金";
  return { errs, cash, budget };
}

export default function PortfolioPanel({ symbol, name, asOf, versionId, researchRisk }) {
  const [mode, setMode] = useState("single");
  const [notice, setNotice] = useState("");
  const [accountMounted, setAccountMounted] = useState(false);
  const [accountSeed, setAccountSeed] = useState(null);
  const singleSnapRef = useRef({});

  function switchMode(next) {
    if (next === mode) return;
    if (next === "account") {
      if (!accountMounted) {
        const snap = singleSnapRef.current || {};
        setAccountSeed({
          cashText: snap.cashText ?? "",
          invest: snap.invest ?? 0,
          horizon: snap.horizon ?? 20,
        });
        setAccountMounted(true);
        setNotice(
          "已切换到账户对比：现金改名为「买入前可用现金」；亏损线改为按账户总资产计算（分母已从「本次投入金额」变为「账户总资产」），比例重置为 10%。单股页的亏损预算不会带到这一页。"
        );
      } else {
        setNotice(
          "已切换到账户对比：亏损线按账户总资产计算（分母为账户总资产），比例重置为 10%。"
        );
      }
    } else {
      setNotice(
        "已切回单股试算：亏损线按本次投入金额计算（分母为本次投入金额），比例重置为 20%。单股页的输入已恢复。"
      );
    }
    setMode(next);
  }

  return (
    <div>
      <div className="pf-mode-tabs" role="tablist" aria-label="模拟模式">
        <button
          type="button"
          role="tab"
          aria-selected={mode === "single"}
          className={`pf-mode-tab ${mode === "single" ? "active" : ""}`}
          onClick={() => switchMode("single")}
        >
          单股试算
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mode === "account"}
          className={`pf-mode-tab ${mode === "account" ? "active" : ""}`}
          onClick={() => switchMode("account")}
        >
          加入已有持仓
        </button>
        <span className="muted small">
          先单独看这笔钱会怎样，再加进你的账户看看整体风险变化。这里只模拟，不下单。
        </span>
      </div>
      {notice && (
        <div className="alert info" data-testid="mode-notice">
          {notice}
        </div>
      )}
      <div style={{ display: mode === "single" ? "block" : "none" }}>
        <SingleStockView
          symbol={symbol}
          name={name}
          asOf={asOf}
          versionId={versionId}
          researchRisk={researchRisk}
          active={mode === "single"}
          snapshotRef={singleSnapRef}
        />
      </div>
      {accountMounted && (
        <div style={{ display: mode === "account" ? "block" : "none" }}>
          <AccountPortfolio
            symbol={symbol}
            name={name}
            asOf={asOf}
            versionId={versionId}
            active={mode === "account"}
            seed={accountSeed}
          />
        </div>
      )}
      <div className="pf-const-note" data-testid="constant-note">
        我们把今天的持仓放进过去一段段行情，比较每段结束时的盈亏。相邻时段可能重叠。历史次数不能保证将来发生的概率。
      </div>
    </div>
  );
}

function SingleStockView({ symbol, name, asOf, versionId, researchRisk, active, snapshotRef }) {
  const [cashText, setCashText] = useState("");
  const [budgetText, setBudgetText] = useState("");
  const [horizon, setHorizon] = useState(20);
  const [investRaw, setInvestRaw] = useState(0);
  const [touched, setTouched] = useState(false);
  const [result, setResult] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [hasRun, setHasRun] = useState(false);
  const [tailPct, setTailPct] = useState(5);
  const [lossMode, setLossMode] = useState("20");
  const [customLoss, setCustomLoss] = useState("");
  const seqRef = useRef(0);
  const lastKeyRef = useRef(null);
  const cacheRef = useRef(new Map());
  const firstRenderRef = useRef(true);

  const validation = validateSingleInputs(cashText, budgetText);
  const displayErrors = touched ? validation.errs : {};
  const cash = validation.cash;
  const budget = validation.budget;
  const invest = cash === null ? 0 : Math.min(Math.max(0, investRaw), cash);
  const cutoffLabel = String(asOf || "").slice(0, 10);

  snapshotRef.current = { cashText, cash, invest, horizon };

  // 切换标的或研究截止日时清空旧结果与缓存
  useEffect(() => {
    if (firstRenderRef.current) {
      firstRenderRef.current = false;
      return;
    }
    seqRef.current += 1;
    lastKeyRef.current = null;
    cacheRef.current.clear();
    setResult(null);
    setError(null);
    setBusy(false);
    setHasRun(false);
    setInvestRaw(0);
    setTouched(false);
    setTailPct(5);
    setLossMode("20");
    setCustomLoss("");
  }, [symbol, asOf]);

  // 每次回到单股页，重置本模式的默认亏损比例
  useEffect(() => {
    if (active) {
      setLossMode("20");
      setCustomLoss("");
    }
  }, [active]);

  async function loadReturns(h, { force = false } = {}) {
    const key = `${canonicalSymbol(symbol)}|${asOf}|${h}|single`;
    lastKeyRef.current = key;
    const seq = ++seqRef.current;
    setError(null);
    const cached = !force ? cacheRef.current.get(key) : null;
    if (cached) {
      setResult(cached);
      setHasRun(true);
      setBusy(false);
      return;
    }
    setResult(null);
    setBusy(true);
    try {
      const payload = await api("/api/portfolio/returns", {
        method: "POST",
        body: {
          symbols: [canonicalSymbol(symbol)],
          as_of: asOf,
          horizon_days: h,
        },
      });
      if (seq !== seqRef.current) return;
      const prepared = prepareReturns(payload);
      prepared.key = key;
      cacheRef.current.set(key, prepared);
      setResult(prepared);
      setHasRun(true);
    } catch (err) {
      if (seq !== seqRef.current) return;
      const payload = err.payload || {};
      setResult(null);
      setHasRun(true);
      setError({
        code: payload.code || "REQUEST_FAILED",
        message: payload.message || err.message,
        status: err.status,
        extra: payload,
      });
    } finally {
      if (seq === seqRef.current) setBusy(false);
    }
  }

  function runSimulate(e) {
    if (e) e.preventDefault();
    setTouched(true);
    const v = validateSingleInputs(cashText, budgetText);
    if (Object.keys(v.errs).length > 0) return;
    loadReturns(horizon);
  }

  function retry() {
    const v = validateSingleInputs(cashText, budgetText);
    if (Object.keys(v.errs).length > 0) return;
    loadReturns(horizon, { force: true });
  }

  function changeHorizon(value) {
    const h = Number(value);
    setHorizon(h);
    if (hasRun) loadReturns(h);
  }

  const currentKey = `${canonicalSymbol(symbol)}|${asOf}|${horizon}|single`;
  const ready =
    Boolean(result) &&
    result.key === currentKey &&
    touched &&
    Object.keys(validation.errs).length === 0;

  let analysis = null;
  if (result && cash !== null && budget !== null) {
    const idx = result.symbols.findIndex(
      (s) => canonicalSymbol(s) === canonicalSymbol(symbol)
    );
    if (idx < 0) {
      analysis = { error: "行情结果里找不到这只股票的列" };
    } else {
      try {
        const ev = evaluateSingle(result, idx, invest);
        const limitInfo = positionLimit(cash, budget, ev.unitEs);
        const bState = budgetState(
          invest,
          budget,
          limitInfo.disabled ? null : limitInfo.limitYuan,
          ev.tails[5]
        );
        analysis = { idx, ev, limitInfo, bState };
      } catch (err) {
        analysis = { error: `校验失败：${err.message}` };
      }
    }
  }

  let dRat = null;
  let lossFieldError = null;
  if (lossMode === "custom") {
    const custom = parseYuanInt(customLoss, { allowZero: false });
    if (custom === null) lossFieldError = "请填一个大于 0 的整数金额（元）";
    else dRat = rat(BigInt(custom), 1n);
  } else if (invest > 0) {
    dRat = rat(BigInt(invest) * BigInt(Number(lossMode)), 100n);
  }

  const readyAll = ready && analysis && !analysis.error;
  const ev = readyAll ? analysis.ev : null;
  const limitInfo = readyAll ? analysis.limitInfo : null;
  const bState = readyAll ? analysis.bState : null;
  const statusMeta = bState && limitInfo && !limitInfo.disabled ? STATUS_META[bState.state] : null;

  let freq = null;
  let exceedsPrincipal = false;
  if (ev && dRat && !lossFieldError && invest > 0) {
    exceedsPrincipal = ratCmp(dRat, rat(BigInt(invest), 1n)) > 0;
    if (!exceedsPrincipal) freq = frequencyAtLeast(result, ev.losses, dRat);
  }

  let reasonText = "";
  if (limitInfo) {
    if (limitInfo.disabled) reasonText = limitInfo.reason;
    else if (limitInfo.binding === "cash") {
      reasonText = `按亏损预算本来还能投更多，但你手上的闲置现金只有 ¥${formatYuanInt(cash)}，所以上限就是全部闲置现金。`;
    } else {
      reasonText = `用你的亏损预算 ¥${formatYuanInt(budget)} ÷ 历史最差 5% 的平均亏损比例 ${formatPercentRat(ev.unitEs)}，再和闲置现金取较小值，得到 ¥${formatYuanInt(limitInfo.limitYuan)}。`;
    }
  }

  function summaryLine() {
    if (!ev || !bState || invest === 0) return "投入金额为 0，暂时不会产生盈亏。";
    const phrase = `这笔钱${esText(ev.tails[5])}`;
    const budgetLabel = `¥${formatYuanInt(budget)}`;
    if (bState.diffCents > 0n) {
      return `按历史最差 5% 的情况，${phrase}，比你的亏损预算 ${budgetLabel} 多出 ¥${formatCents(bState.diffCents)}。`;
    }
    if (bState.diffCents === 0n) {
      return `按历史最差 5% 的情况，${phrase}，刚好等于你的亏损预算 ${budgetLabel}。`;
    }
    return `按历史最差 5% 的情况，${phrase}，在你的亏损预算 ${budgetLabel} 以内，还剩 ¥${formatCents(-bState.diffCents)}。`;
  }

  const dist = ev ? ev.dist : null;
  const avgLossText = dist
    ? dist.avgLoss
      ? `亏钱的那些时候，平均亏 ${formatMoneyRat(dist.avgLoss)}。`
      : "样本内未出现亏损。"
    : "";
  const horizonNumber = result?.horizonDays ?? horizon;

  return (
    <div>
      <div className="card">
        <div className="card-title">
          <h2>单股试算 · {name}</h2>
          <span className="pill neutral mono">{symbol}</span>
        </div>
        <p className="muted small" style={{ marginTop: 0 }}>
          按你手头的闲置现金和能接受的亏损，估算一个参考投入金额，再把今天的这笔投入放进过去一段段行情里看看会怎样。
          用截至 <strong>{cutoffLabel}</strong> 的行情计算；只算现金买入，不加杠杆、不算手续费，也不会替你下单。
        </p>

        <form onSubmit={runSimulate}>
          <div className="pf-grid">
            <label className="field">
              闲置现金（元）
              <input
                type="text"
                inputMode="numeric"
                autoComplete="off"
                placeholder="例如 100000"
                value={cashText}
                onChange={(e) => setCashText(e.target.value)}
              />
              <span className="pf-hint">先扣掉生活费、应急用的钱和近期一定要花的钱</span>
              {displayErrors.cash && <span className="pf-field-error">{displayErrors.cash}</span>}
            </label>
            <label className="field">
              最差 5% 的平均损失预算（元）
              <input
                type="text"
                inputMode="numeric"
                autoComplete="off"
                placeholder="例如 3000"
                value={budgetText}
                onChange={(e) => setBudgetText(e.target.value)}
              />
              <span className="pf-hint">按历史上最倒霉的 5% 情况算平均值，不是最多只会亏这么多</span>
              <span className="pf-note">某一次实际亏损可能超过这个数</span>
              {displayErrors.budget && <span className="pf-field-error">{displayErrors.budget}</span>}
            </label>
            <label className="field">
              打算拿多久？
              <select value={horizon} onChange={(e) => changeHorizon(e.target.value)}>
                <option value={5}>约一周（5 个交易日）</option>
                <option value={20}>约一个月（20 个交易日）</option>
                <option value={60}>约三个月（60 个交易日）</option>
              </select>
              <span className="pf-hint">拿得越久，价格波动通常越大</span>
            </label>
          </div>
          <div className="form-actions">
            <button type="submit" className="btn primary" disabled={busy}>
              {busy ? "正在算…" : "帮我算一算"}
            </button>
            <span className="muted small">金额不会保存，也不能用在这里下单。</span>
          </div>
        </form>
      </div>

      {error && (
        <div className="alert error" role="alert" data-error-code={error.code}>
          <strong>{ERROR_TITLE[error.code] || "出了点小问题"}</strong>
          <div style={{ marginTop: 4 }}>{error.message}</div>
          {errorExtraText(error.extra) && (
            <div className="small" style={{ marginTop: 4 }}>
              {errorExtraText(error.extra)}
            </div>
          )}
          {error.status === 0 || RETRYABLE.has(error.code) ? (
            <button
              type="button"
              className="btn small"
              style={{ marginTop: 8 }}
              onClick={retry}
              disabled={busy}
            >
              再试一次
            </button>
          ) : null}
        </div>
      )}

      {!hasRun && !error && (
        <div className="empty">
          填好上面三项，点「帮我算一算」，就能看到参考投入上限、不同涨跌下的盈亏，以及历史上这笔钱会怎样。
        </div>
      )}

      {busy && !result && <div className="card muted">正在读取行情并整理历史窗口…</div>}

      {readyAll && analysis?.error && (
        <div className="alert error" role="alert">
          <strong>计算校验没有通过，先不展示结果</strong>
          <div style={{ marginTop: 4 }}>{analysis.error}</div>
        </div>
      )}

      {readyAll && (
        <>
          {result.source === "fixture" && (
            <div className="alert warn" data-testid="fixture-warning">
              现在展示的是模拟数据：价格是模拟生成的，不是真实行情，只用来体验功能。
            </div>
          )}

          <div className="card" data-testid="limit-card">
            <div className="card-title">
              <h2>1. 参考上限</h2>
              {limitInfo.disabled ? (
                <span className="pill warn">参考上限暂不可用</span>
              ) : (
                <span className="pill neutral">
                  {BINDING_LABEL[limitInfo.binding] || limitInfo.binding}
                </span>
              )}
            </div>
            {limitInfo.disabled ? (
              <div className="pf-hero">
                <div className="muted small">按最差 5% 的平均损失预算估算的参考投入上限</div>
                <div className="pf-big">暂时算不出</div>
                <div className="pf-hero-sub">{limitInfo.reason}</div>
              </div>
            ) : (
              <>
                <div className="pf-hero">
                  <div className="muted small">按历史走势估算，这只股票的参考投入上限</div>
                  <div className="pf-big">¥{formatYuanInt(limitInfo.limitYuan)}</div>
                  <div className="pf-hero-sub">
                    占你闲置现金的 <strong>{formatPercentRat(rat(BigInt(limitInfo.limitYuan), BigInt(cash)))}</strong>
                    （闲置现金 ¥{formatYuanInt(cash)}）
                  </div>
                </div>
                <div className="pf-reason">
                  <span className="muted small">
                    <strong>为什么是这个数？</strong>
                    {reasonText}
                  </span>
                </div>
              </>
            )}
            <p className="muted small" style={{ margin: "4px 0 0" }}>
              用的是截至 {result.effectiveAsOf} 的行情 · {SOURCE_LABEL[result.source] || result.source}
              {result.droppedCount > 0 ? ` · 因缺价跳过 ${result.droppedCount} 段窗口` : ""}。
              <strong>这只是根据历史估算的参考数字，不是买入建议，也不保证以后会怎样。</strong>
            </p>
            <details className="pf-details">
              <summary>这些数字是怎么算出来的？</summary>
              <p>
                我们把你选的持有期拆成很多次「如果在那天买入、到期卖出」的回测：用过去约 5 年（最多 1,260
                个交易日）的收盘价，在你选的期限下得到 {result.rows.length} 次持有结果（前后会有一段时间重叠）。
                把这些结果按亏损从大到小排，取亏损最大的 5%，算出它们的平均亏损比例；上面的参考上限固定按这个比例算，
                不会随下面的展示范围变化。
              </p>
              <p>
                参考上限 = 你的最差 5% 平均损失预算 ÷ 这个平均亏损比例，再和闲置现金取较小值。
                数据说明：行情使用的是已按分红送股调整过的收盘价；研究截止日当天如果还没收盘，不会使用当天数据；
                中间缺少价格的日子不会补值，跨过缺失的回测会被跳过。
              </p>
            </details>
          </div>

          <div className="card" data-testid="invest-card">
            <div className="card-title">
              <h2>2. 假设你投入多少钱？</h2>
              {statusMeta && <span className={`pill ${statusMeta.cls}`}>{statusMeta.label}</span>}
            </div>
            <div className="row between" style={{ marginBottom: 4 }}>
              <div>
                <div className="pf-big">¥{formatYuanInt(invest)}</div>
                <div className="muted small">
                  {limitInfo.disabled
                    ? "参考上限暂不可用，可以自己拖动滑块看看不同金额"
                    : invest === limitInfo.limitYuan
                      ? "正好等于参考上限"
                      : invest > limitInfo.limitYuan
                        ? `比参考上限多 ¥${formatYuanInt(invest - limitInfo.limitYuan)}`
                        : `比参考上限少 ¥${formatYuanInt(limitInfo.limitYuan - invest)}`}
                </div>
              </div>
              <div className="row">
                <button
                  type="button"
                  className="btn small"
                  onClick={() => setInvestRaw(limitInfo.limitYuan)}
                  disabled={limitInfo.disabled || invest === limitInfo.limitYuan}
                >
                  按参考上限填入
                </button>
                <button
                  type="button"
                  className="btn small ghost"
                  onClick={() => setInvestRaw(0)}
                  disabled={invest === 0}
                >
                  清空
                </button>
              </div>
            </div>
            <div className="pf-slider-wrap">
              {!limitInfo.disabled && limitInfo.limitYuan > 0 && (
                <span
                  className="pf-slider-marker"
                  style={{
                    left: `${Math.min(100, Math.max(0, (limitInfo.limitYuan / cash) * 100))}%`,
                    transform:
                      (limitInfo.limitYuan / cash) * 100 > 82
                        ? "translateX(-100%)"
                        : (limitInfo.limitYuan / cash) * 100 < 6
                          ? "translateX(0)"
                          : "translateX(-50%)",
                  }}
                >
                  参考上限 ¥{formatYuanInt(limitInfo.limitYuan)}
                </span>
              )}
              <input
                type="range"
                min={0}
                max={cash}
                step={1}
                value={invest}
                onChange={(e) => setInvestRaw(Number(e.target.value))}
                aria-label="假设投入金额"
              />
              <div className="row between muted small">
                <span>¥0.00</span>
                <span>¥{formatYuanInt(cash)}（全部闲置现金）</span>
              </div>
            </div>
            <p className="muted small" style={{ marginBottom: 0 }}>
              可以拖过参考上限，看看如果投多了会怎样。拖动滑块只在这里计算，不会重新查行情。
            </p>
          </div>

          <div className="card" data-testid="scenario-card">
            <div className="card-title">
              <h2>3. 如果股价变了，这笔钱会怎样？</h2>
              {statusMeta && <span className={`pill ${statusMeta.cls}`}>{statusMeta.label}</span>}
            </div>
            <div className="grid-2">
              <div>
                <table className="data" data-testid="scenario-table">
                  <thead>
                    <tr>
                      <th>如果股价…</th>
                      <th>这笔钱大约…</th>
                    </tr>
                  </thead>
                  <tbody>
                    {FIXED_SCENARIOS.map((s) => {
                      const amount = rat(BigInt(invest) * BigInt(Math.abs(s.pct)), 100n);
                      const zero = amount.num === 0n;
                      const text = zero
                        ? "不变 ¥0.00"
                        : `${s.pct > 0 ? "赚" : "亏"} ${formatMoneyRat(amount)}`;
                      return (
                        <tr key={s.pct}>
                          <td>{s.label}</td>
                          <td className={s.pct > 0 ? "pf-profit" : "pf-loss"}>{text}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
                <p className="muted small" style={{ marginTop: 8, marginBottom: 0 }}>
                  只是按涨跌比例估算，不代表这些情况一定会发生，也没有算手续费。
                </p>
              </div>
              <div>
                <table className="data" data-testid="budget-table">
                  <tbody>
                    <tr>
                      <th style={{ width: "64%" }}>历史上最差 5% 的情况，平均会亏</th>
                      <td className={ev.tails[5].num < 0n ? "pf-profit" : ""}>
                        {ev.tails[5].num < 0n
                          ? `平均仍盈利 ${formatMoneyRat(rat(-ev.tails[5].num, ev.tails[5].den))}`
                          : formatMoneyRat(ev.tails[5])}
                      </td>
                    </tr>
                    <tr>
                      <th>最差 5% 的平均损失预算</th>
                      <td>¥{formatYuanInt(budget)}</td>
                    </tr>
                    <tr>
                      <th>{bState.diffCents > 0n ? "超出预算" : "还剩预算"}</th>
                      <td>
                        <strong className={bState.diffCents > 0n ? "pf-loss" : "pf-profit"}>
                          ¥{formatCents(bState.diffCents > 0n ? bState.diffCents : -bState.diffCents)}
                        </strong>
                      </td>
                    </tr>
                    <tr>
                      <th>现在的位置</th>
                      <td>
                        {statusMeta ? (
                          <span className={`pill ${statusMeta.cls}`}>{statusMeta.label}</span>
                        ) : (
                          <span className="pill neutral">参考上限暂不可用</span>
                        )}
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>
            <p className="pf-summary-line" data-testid="budget-summary">
              {summaryLine()}
            </p>
          </div>

          <div className="card" data-testid="distribution-card">
            <div className="card-title">
              <h2>4. 历史上，这笔钱会怎样？</h2>
              <span className="pill neutral">投入 ¥{formatYuanInt(invest)} · 持有 {horizonNumber} 个交易日</span>
            </div>

            {invest === 0 ? (
              <div className="empty" data-testid="not-invested">
                尚未模拟投入。把上面的金额滑块拖到大于 0，就能看到历史上每次持有后的盈亏分布。
              </div>
            ) : (
              <>
                <p className="pf-summary-line" data-testid="distribution-summary">
                  {`在 ${dist.n} 段历史行情里，持有 ${horizonNumber} 个交易日后：赚钱 ${dist.profitCount} 次（${formatPercentRat(dist.profitRatio)}），持平 ${dist.flatCount} 次（${formatPercentRat(dist.flatRatio)}），亏钱 ${dist.lossCount} 次（${formatPercentRat(dist.lossRatio)}）。${avgLossText}`}
                </p>

                <PortfolioHistogram
                  hist={ev.histogram}
                  thresholdRat={dRat}
                />

                <div className="pf-q-grid">
                  <div className="pf-q" data-testid="threshold-q">
                    <div className="pf-q-label">亏到什么程度，你会在意？</div>
                    <div className="pf-choice-row">
                      {LOSS_CHOICES.map((c) => (
                        <button
                          key={c.value}
                          type="button"
                          className={`pf-choice ${lossMode === c.value ? "active" : ""}`}
                          onClick={() => setLossMode(c.value)}
                        >
                          {c.label}
                        </button>
                      ))}
                    </div>
                    {lossMode === "custom" ? (
                      <label className="field" style={{ marginTop: 8 }}>
                        你在意的亏损金额（元）
                        <input
                          type="text"
                          inputMode="numeric"
                          autoComplete="off"
                          placeholder="例如 4000"
                          value={customLoss}
                          onChange={(e) => setCustomLoss(e.target.value)}
                        />
                        {lossFieldError && <span className="pf-field-error">{lossFieldError}</span>}
                      </label>
                    ) : (
                      <div className="muted small" style={{ marginTop: 8 }}>
                        按本次投入金额 ¥{formatYuanInt(invest)} 的 {lossMode}% 计算：亏损线 ={" "}
                        <strong>{dRat ? formatMoneyRat(dRat) : "—"}</strong>。
                      </div>
                    )}
                    {lossMode === "custom" && dRat && (
                      <div className="muted small" style={{ marginTop: 8 }}>
                        你在意的亏损线是 <strong>{formatMoneyRat(dRat)}</strong>（固定金额，不随投入金额变化）。
                      </div>
                    )}
                    <div className="pf-answer" data-testid="frequency-answer">
                      {lossFieldError ? (
                        "请先填一个大于 0 的整数金额（元）。"
                      ) : exceedsPrincipal ? (
                        `这个金额超过了本次投入本金 ¥${formatYuanInt(invest)}，亏损最多不会超过本金，超出本次本金范围。`
                      ) : freq && freq.count === 0 ? (
                        `0 / ${dist.n}，历史样本中未观察到亏了至少 ${formatMoneyRat(dRat)} 的情况。`
                      ) : freq ? (
                        `在 ${dist.n} 段历史行情里，有 ${freq.count} 段在第 ${horizonNumber} 个交易日结束时亏了至少 ${formatMoneyRat(dRat)}，占 ${formatPercentRat(freq.ratio)}。`
                      ) : (
                        "—"
                      )}
                    </div>
                  </div>

                  <div className="pf-q" data-testid="tail-q">
                    <div className="pf-q-label">你想看最差的多少段行情？</div>
                    <div className="pf-choice-row">
                      {TAIL_CHOICES.map((c) => (
                        <button
                          key={c.value}
                          type="button"
                          className={`pf-choice ${tailPct === c.value ? "active" : ""}`}
                          onClick={() => setTailPct(c.value)}
                        >
                          {c.label}
                        </button>
                      ))}
                    </div>
                    <div className="pf-answer" data-testid="tail-answer">
                      如果只看表现最差的 {tailPct}% 时段，这笔钱{esText(ev.tails[tailPct])}。
                    </div>
                    <details className="pf-details" data-testid="es-details">
                      <summary>看看不同最差范围的平均亏损（ES70 / ES80 / ES90 / ES95）</summary>
                      <table className="data">
                        <thead>
                          <tr>
                            <th>展示范围</th>
                            <th>记号</th>
                            <th>这些时段平均结果</th>
                          </tr>
                        </thead>
                        <tbody>
                          {[30, 20, 10, 5].map((p) => (
                            <tr key={p}>
                              <td>最差 {p}%</td>
                              <td className="mono">ES{100 - p}</td>
                              <td>{esText(ev.tails[p])}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </details>
                  </div>
                </div>

                <p className="muted small" style={{ margin: "8px 0 0" }}>
                  本页按持有期结束时的盈亏统计：如果第 8 天亏了 25%，第 20 天只亏了 3%，按亏 3% 统计；
                  持有期间一度跌多深，留给以后单独做。历史样本里一次都没发生过的事件显示为「0 / N，历史样本中未观察到」，不代表将来不会发生。
                </p>
              </>
            )}
          </div>

          <div className="card">
            <div className="card-title">
              <h2>5. 几句提醒</h2>
            </div>
            <p style={{ marginTop: 0 }}>
              按过去 {result.rows.length} 次「{HORIZON_LABEL[horizonNumber] || `${horizonNumber} 个交易日`}
              」的历史表现回测，最差 5% 的情况里，这笔钱{esText(ev.tails[5])}
              （约为本金的 {formatPercentRat(ev.unitEs)}）。这只是历史上的平均表现，某一次实际可能亏得更多，
              也无法限制持有过程中可能出现的最深跌幅。
            </p>
            <div className="alert warn" style={{ marginBottom: 10 }}>
              最坏 5% 的平均亏损不代表最多只会亏这么多，某一次实际可能亏得更多。
              {!limitInfo.disabled && limitInfo.limitYuan === cash
                ? "参考上限已经用上全部闲钱，单押这一只股票，风险会过于集中。"
                : ""}
            </div>
            <ul className="pf-tips">
              <li>历史表现不代表未来，最坏 5% 的平均亏损也不能保证你最多只亏这么多。</li>
              <li>它同样不能保证你在持有过程中最多会跌多少，中途的波动可能更大。</li>
              <li>这里只算现金买入、不加杠杆、不算手续费，也不构成买卖建议。</li>
            </ul>
            {researchRisk && researchRisk.text && (
              <div className="quote" style={{ marginBottom: 0 }}>
                <div className="small muted" style={{ fontWeight: 700, marginBottom: 4 }}>
                  这份研报（版本 {researchRisk.versionId || versionId}）里还提到了这个风险
                </div>
                {researchRisk.text}
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}
