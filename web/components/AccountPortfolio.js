"use client";

import { useEffect, useRef, useState } from "react";
import { api } from "../lib/api";
import PortfolioOverlap from "./PortfolioOverlap";
import PlanCompare from "./PlanCompare";
import {
  canonicalSymbol,
  contributions,
  errorExtraText,
  esText,
  evaluateAccount,
  formatMoneyRat,
  formatPercentPoints,
  formatPercentRat,
  formatSignedYuanRat,
  formatYuanInt,
  frequencyAtLeast,
  isValidSymbol,
  parseYuanInt,
  prepareReturns,
  rat,
  ratSign,
  ratSub,
  ratToCents,
  worstWindows,
} from "../lib/portfolioMath";

const LOSS_CHOICES = [
  { value: "5", label: "5%" },
  { value: "10", label: "10%" },
  { value: "20", label: "20%" },
  { value: "30", label: "30%" },
  { value: "custom", label: "输入金额" },
];
const SOURCE_LABEL = {
  fixture: "演示行情（模拟数据，不是真实价格）",
  tencent: "腾讯财经公开行情（已按分红送股调整）",
};
const ERROR_TITLE = {
  INVALID_INPUT: "请检查一下填写的内容",
  INSUFFICIENT_HISTORY: "历史数据不够，暂时算不了",
  INVALID_RISK: "暂时算不出结果",
  DATA_UNAVAILABLE: "行情暂时拿不到",
  REQUEST_FAILED: "网络好像出了点问题",
};
const RETRYABLE = new Set(["DATA_UNAVAILABLE", "REQUEST_FAILED"]);

function validateAccount(cashText, holdings, candidateSymbol) {
  const errors = { rows: {}, cash: null, general: null };
  const cash = parseYuanInt(cashText, { allowZero: true });
  if (cash === null) errors.cash = "请填一个不小于 0 的整数金额（元）";

  const merged = new Map();
  const order = [];
  holdings.forEach((row, i) => {
    const codeRaw = String(row.code ?? "").trim();
    const valRaw = String(row.value ?? "").trim();
    if (!codeRaw && !valRaw) return;
    if (!codeRaw) {
      errors.rows[row.id] = `第 ${i + 1} 行请填写证券代码`;
      return;
    }
    if (!valRaw) {
      errors.rows[row.id] = `第 ${i + 1} 行请填写当前市值（元）`;
      return;
    }
    if (!isValidSymbol(codeRaw)) {
      errors.rows[row.id] = `第 ${i + 1} 行证券代码格式不对（例如 600176 或 510300）`;
      return;
    }
    const value = parseYuanInt(valRaw, { allowZero: false });
    if (value === null) {
      errors.rows[row.id] = `第 ${i + 1} 行当前市值要填大于 0 的整数（元）`;
      return;
    }
    const key = canonicalSymbol(codeRaw);
    if (!merged.has(key)) {
      merged.set(key, 0);
      order.push(key);
    }
    const next = merged.get(key) + value;
    if (!Number.isSafeInteger(next)) {
      errors.rows[row.id] = "市值金额过大";
      return;
    }
    merged.set(key, next);
  });

  const candKey = canonicalSymbol(candidateSymbol);
  const symbols = [...order];
  if (!merged.has(candKey)) {
    merged.set(candKey, 0);
    symbols.push(candKey);
  }
  const candidateIndex = symbols.indexOf(candKey);
  let totalAssets = null;
  if (cash !== null) {
    totalAssets = cash + symbols.reduce((acc, key) => acc + (merged.get(key) || 0), 0);
    if (!Number.isSafeInteger(totalAssets)) {
      errors.general = "账户总额过大，请检查金额";
      totalAssets = null;
    }
  }
  let hasError = Boolean(errors.cash) || Object.keys(errors.rows).length > 0 || Boolean(errors.general);
  if (!hasError && totalAssets !== null && totalAssets <= 0) {
    errors.general = "账户总额要大于 0：请填写买入前可用现金，或至少填写一项现有持仓";
    hasError = true;
  }
  return { errors, hasError, cash, merged, symbols, candidateIndex, totalAssets };
}

function freqChange(diffRatio) {
  const s = ratSign(diffRatio);
  if (s === 0) return "不变";
  const abs = s > 0 ? diffRatio : rat(-diffRatio.num, diffRatio.den);
  return `${s > 0 ? "增加" : "减少"} ${formatPercentPoints(abs)} 个百分点`;
}

function lossChange(delta) {
  const s = ratSign(delta);
  if (s === 0) return "不变";
  const abs = rat(s > 0 ? delta.num : -delta.num, delta.den);
  return `${s > 0 ? "多亏" : "少亏"} ${formatMoneyRat(abs)}`;
}

export default function AccountPortfolio({ symbol, name, asOf, versionId, active, seed }) {
  const seedCash = parseYuanInt(seed?.cashText, { allowZero: true });
  const seedInvest = Number.isSafeInteger(seed?.invest) ? seed.invest : 0;
  const [cashText, setCashText] = useState(() => seed?.cashText ?? "");
  const [holdings, setHoldings] = useState([{ id: 1, code: "", value: "" }]);
  const nextIdRef = useRef(2);
  const [horizon, setHorizon] = useState(() => seed?.horizon ?? 20);
  const [investRaw, setInvestRaw] = useState(() =>
    seedCash !== null ? Math.min(Math.max(0, seedInvest), seedCash) : 0
  );
  const [lossMode, setLossMode] = useState("10");
  const [customLoss, setCustomLoss] = useState("");
  const [touched, setTouched] = useState(false);
  const [result, setResult] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [hasRun, setHasRun] = useState(false);
  const [view, setView] = useState("post");
  const [subTab, setSubTab] = useState("compare");
  const [plansMounted, setPlansMounted] = useState(false);
  const [disc, setDisc] = useState({ status: "idle", data: null, error: null, key: null });
  const seqRef = useRef(0);
  const lastKeyRef = useRef(null);
  const cacheRef = useRef(new Map());
  const discSeqRef = useRef(0);
  const discLastKeyRef = useRef(null);
  const discCacheRef = useRef(new Map());
  const firstRenderRef = useRef(true);

  const validation = validateAccount(cashText, holdings, symbol);
  const cashNum = validation.cash;
  const invest = cashNum === null ? 0 : Math.min(Math.max(0, investRaw), cashNum);
  const totalAssets = validation.totalAssets;
  const candKey = canonicalSymbol(symbol);
  const existingCandidate = validation.merged.get(candKey) || 0;
  const displayErrors = touched ? validation.errors : { rows: {}, cash: null, general: null };
  const cutoffLabel = String(asOf || "").slice(0, 10);

  useEffect(() => {
    if (firstRenderRef.current) {
      firstRenderRef.current = false;
      return;
    }
    seqRef.current += 1;
    lastKeyRef.current = null;
    cacheRef.current.clear();
    discSeqRef.current += 1;
    discLastKeyRef.current = null;
    discCacheRef.current.clear();
    setResult(null);
    setError(null);
    setBusy(false);
    setHasRun(false);
    setView("post");
    setSubTab("compare");
    setPlansMounted(false);
    setDisc({ status: "idle", data: null, error: null, key: null });
    setTouched(false);
  }, [symbol, asOf]);

  useEffect(() => {
    if (active) {
      setLossMode("10");
      setCustomLoss("");
    }
  }, [active]);

  let dRat = null;
  let lossError = null;
  if (lossMode === "custom") {
    const custom = parseYuanInt(customLoss, { allowZero: false });
    if (custom === null) lossError = "请填一个大于 0 的整数金额（元）";
    else dRat = rat(BigInt(custom), 1n);
  } else if (totalAssets !== null && totalAssets > 0) {
    dRat = rat(BigInt(totalAssets) * BigInt(Number(lossMode)), 100n);
  }

  async function loadReturns({ force = false } = {}) {
    const v = validateAccount(cashText, holdings, symbol);
    if (v.hasError) return;
    const key = `${v.symbols.join(",")}|${asOf}|${horizon}`;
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
        body: { symbols: v.symbols, as_of: asOf, horizon_days: horizon },
      });
      if (seq !== seqRef.current) return;
      const prepared = prepareReturns(payload);
      prepared.key = key;
      cacheRef.current.set(key, prepared);
      setResult(prepared);
      setHasRun(true);
      setView("post");
    } catch (err) {
      if (seq !== seqRef.current) return;
      const p = err.payload || {};
      setResult(null);
      setHasRun(true);
      setError({
        code: p.code || "REQUEST_FAILED",
        message: p.message || err.message,
        status: err.status,
        extra: p,
      });
    } finally {
      if (seq === seqRef.current) setBusy(false);
    }
  }

  async function loadDisclosures({ force = false } = {}) {
    const v = validateAccount(cashText, holdings, symbol);
    if (v.hasError) return;
    const key = `${v.symbols.join(",")}|${asOf}|disclosures`;
    discLastKeyRef.current = key;
    const seq = ++discSeqRef.current;
    const cached = !force ? discCacheRef.current.get(key) : null;
    if (cached) {
      setDisc({ status: "ok", data: cached, error: null, key });
      return;
    }
    setDisc((prev) => ({
      ...prev,
      status: "loading",
      error: null,
      key,
      data: prev.key === key ? prev.data : null,
    }));
    try {
      const payload = await api("/api/portfolio/disclosures", {
        method: "POST",
        body: { etf_codes: v.symbols, as_of: asOf },
      });
      if (seq !== discSeqRef.current) return;
      discCacheRef.current.set(key, payload);
      setDisc({ status: "ok", data: payload, error: null, key });
    } catch (err) {
      if (seq !== discSeqRef.current) return;
      const p = err.payload || {};
      setDisc({
        status: "error",
        data: null,
        error: { code: p.code || "REQUEST_FAILED", message: p.message || err.message },
        key,
      });
    }
  }

  // 代码集合、截止日或持有期变化时重新取数；只改金额不触发网络请求
  useEffect(() => {
    if (!active || !hasRun) return;
    const v = validateAccount(cashText, holdings, symbol);
    if (v.hasError) return;
    const key = `${v.symbols.join(",")}|${asOf}|${horizon}`;
    if (lastKeyRef.current !== key) loadReturns();
    const discKey = `${v.symbols.join(",")}|${asOf}|disclosures`;
    if (discLastKeyRef.current !== discKey) loadDisclosures();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, hasRun, cashText, holdings, horizon, symbol, asOf]);

  function runCompare(e) {
    if (e) e.preventDefault();
    setTouched(true);
    const v = validateAccount(cashText, holdings, symbol);
    if (v.hasError) return;
    setHasRun(true);
    setSubTab("compare");
    loadReturns();
    loadDisclosures();
  }

  function switchTab(next) {
    setSubTab(next);
    if (next === "plans") setPlansMounted(true);
  }

  function retry() {
    const v = validateAccount(cashText, holdings, symbol);
    if (v.hasError) return;
    loadReturns({ force: true });
  }

  function addRow() {
    const id = nextIdRef.current;
    nextIdRef.current += 1;
    setHoldings((prev) => [...prev, { id, code: "", value: "" }]);
  }

  function updateRow(id, field, value) {
    setHoldings((prev) =>
      prev.map((row) => (row.id === id ? { ...row, [field]: value } : row))
    );
  }

  function removeRow(id) {
    setHoldings((prev) => prev.filter((row) => row.id !== id));
  }

  const currentKey = validation.hasError
    ? null
    : `${validation.symbols.join(",")}|${asOf}|${horizon}`;
  const inputsReady = hasRun && touched && !validation.hasError;
  const overlapDiscKey = validation.hasError
    ? null
    : `${validation.symbols.join(",")}|${asOf}|disclosures`;
  const overlapValuesPre = validation.hasError
    ? []
    : validation.symbols.map((k) => BigInt(validation.merged.get(k) || 0));
  const resultKeys = result ? result.symbols.map((s) => canonicalSymbol(s)) : [];
  const resultCandIndex = resultKeys.indexOf(candKey);
  const resultValuesPre = resultKeys.map((k) => BigInt(validation.merged.get(k) || 0));
  const ready =
    Boolean(result) &&
    result.key === currentKey &&
    !validation.hasError &&
    !lossError &&
    touched;

  let analysis = null;
  if (result && ready && dRat && totalAssets !== null) {
    const keys = result.symbols.map((s) => canonicalSymbol(s));
    const candidateIndex = keys.indexOf(candKey);
    const cash = cashNum;
    if (candidateIndex < 0) {
      analysis = { error: "行情结果里找不到本次买入的标的" };
    } else {
      try {
        const valuesPre = keys.map((k) => BigInt(validation.merged.get(k) || 0));
        let sumPre = BigInt(cash);
        for (const v of valuesPre) sumPre += v;
        let sumPost = BigInt(cash - invest);
        for (let i = 0; i < valuesPre.length; i += 1) {
          sumPost += i === candidateIndex ? valuesPre[i] + BigInt(invest) : valuesPre[i];
        }
        if (sumPre !== sumPost || sumPre !== BigInt(totalAssets)) {
          throw new Error("账户总额在买入前后不一致");
        }
        const ev = evaluateAccount(result, {
          valuesPre,
          candidateIndex,
          investYuan: invest,
        });
        const preFreq = frequencyAtLeast(result, ev.pre.total, dRat);
        const postFreq = frequencyAtLeast(result, ev.post.total, dRat);
        const preContrib = contributions(result, ev.pre, ev.preTail);
        const postContrib = contributions(result, ev.post, ev.postTail);
        const preWindows = worstWindows(result, ev.pre, ev.preTail);
        const postWindows = worstWindows(result, ev.post, ev.postTail);
        analysis = {
          keys,
          candidateIndex,
          ...ev,
          preFreq,
          postFreq,
          preContrib,
          postContrib,
          preWindows,
          postWindows,
        };
      } catch (err) {
        analysis = { error: err.message };
      }
    }
  }

  function displayName(key) {
    const nm = result?.names?.[key];
    if (nm) return nm;
    if (key === candKey) return name;
    return key;
  }

  const missingEntries = result
    ? Object.entries(result.missingBySymbol || {}).filter(([, count]) => count > 0)
    : [];

  return (
    <div>
      <div className="card">
        <div className="card-title">
          <h2>账户对比 · 买入 {name}</h2>
          <span className="pill neutral mono">{symbol}</span>
        </div>
        <p className="muted small" style={{ marginTop: 0 }}>
          把已有的股票、基金和现金放进来，看看买入这只股票后，整个账户会多承担多少风险。用截至{" "}
          <strong>{cutoffLabel}</strong> 的行情计算。
          <strong>暂按持有期间不换仓、现金收益为零、不计交易费用处理；只使用你录入的资产，不推断其他账户或负债。</strong>
        </p>

        <form onSubmit={runCompare}>
          <div className="pf-grid">
            <label className="field">
              买入前可用现金（元）
              <input
                type="text"
                inputMode="numeric"
                autoComplete="off"
                placeholder="例如 40000，可为 0"
                value={cashText}
                onChange={(e) => setCashText(e.target.value)}
              />
              <span className="pf-hint">不含股票和基金市值，只填随手可用的现金；没有现金可以填 0</span>
              {displayErrors.cash && <span className="pf-field-error">{displayErrors.cash}</span>}
            </label>
            <label className="field">
              打算拿多久？
              <select
                value={horizon}
                onChange={(e) => setHorizon(Number(e.target.value))}
              >
                <option value={5}>约一周（5 个交易日）</option>
                <option value={20}>约一个月（20 个交易日）</option>
                <option value={60}>约三个月（60 个交易日）</option>
              </select>
              <span className="pf-hint">买入前后沿用同一个持有期</span>
            </label>
            <div className="field">
              账户亏损线（买入前后用同一个）
              <div className="pf-choice-row" style={{ marginTop: 2 }}>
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
                <div style={{ marginTop: 4 }}>
                  <input
                    type="text"
                    inputMode="numeric"
                    autoComplete="off"
                    placeholder="你在意的亏损金额（元），例如 10000"
                    value={customLoss}
                    onChange={(e) => setCustomLoss(e.target.value)}
                  />
                  {lossError && <span className="pf-field-error">{lossError}</span>}
                </div>
              ) : null}
              <span className="pf-hint">
                {lossMode === "custom" && dRat
                  ? `两列使用同一个固定金额 ${formatMoneyRat(dRat)}，不再按总资产比例变化。`
                  : totalAssets !== null && totalAssets > 0 && dRat
                    ? `两列使用同一个分母：账户总资产 ¥${formatYuanInt(totalAssets)}。${lossMode}% 就是 ${formatMoneyRat(dRat)}。`
                    : "填好现金或持仓后，这里会显示亏损线金额。"}
              </span>
            </div>
          </div>

          <div style={{ marginTop: 14 }}>
            <div className="row between" style={{ marginBottom: 6 }}>
              <div>
                <strong style={{ fontSize: 13 }}>现有持仓（A 股或场内 ETF）</strong>
                <div className="muted small" style={{ marginTop: 2 }}>
                  每行填证券代码和当前市值，名称会自动带出；同一代码有多行时会自动合并。不填持仓也可以，直接用纯现金作买入前的对照。
                </div>
              </div>
              <button type="button" className="btn small" onClick={addRow}>
                添加一行
              </button>
            </div>
            <div className="pf-table-scroll">
              <table className="data pf-holdings" data-testid="holdings-table">
                <thead>
                  <tr>
                    <th style={{ width: "28%" }}>证券代码</th>
                    <th style={{ width: "24%" }}>当前市值（元）</th>
                    <th>名称</th>
                    <th style={{ width: 70 }}>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {holdings.length === 0 && (
                    <tr>
                      <td colSpan={4} className="muted small">
                        还没有填写现有持仓（纯现金也可以直接开始对比）。
                      </td>
                    </tr>
                  )}
                  {holdings.map((row) => {
                    const key = canonicalSymbol(row.code);
                    const nm = key
                      ? result?.names?.[key] || (key === candKey ? name : "")
                      : "";
                    const rowErr = displayErrors.rows[row.id];
                    return (
                      <tr key={row.id}>
                        <td>
                          <input
                            type="text"
                            autoComplete="off"
                            placeholder="例如 600176 / 510300"
                            value={row.code}
                            onChange={(e) => updateRow(row.id, "code", e.target.value)}
                            aria-label="证券代码"
                          />
                          {rowErr && <div className="pf-field-error">{rowErr}</div>}
                        </td>
                        <td>
                          <input
                            type="text"
                            inputMode="numeric"
                            autoComplete="off"
                            placeholder="例如 60000"
                            value={row.value}
                            onChange={(e) => updateRow(row.id, "value", e.target.value)}
                            aria-label="当前市值（元）"
                          />
                        </td>
                        <td className="small">
                          {nm || <span className="muted">填写代码后自动带出</span>}
                          {key === candKey && (
                            <div className="pf-note">本次买入的候选股票</div>
                          )}
                        </td>
                        <td>
                          <button
                            type="button"
                            className="btn small ghost"
                            onClick={() => removeRow(row.id)}
                          >
                            删除
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            {existingCandidate > 0 && (
              <div className="pf-merge-note" data-testid="merge-note">
                你已持有 {name}（{candKey}）：已有 ¥{formatYuanInt(existingCandidate)}
                {invest > 0 ? `，本次加 ¥${formatYuanInt(invest)}` : "，本次未加仓"}
                {invest > 0
                  ? `，合并为 ¥${formatYuanInt(existingCandidate + invest)}，在计算里只占一行。`
                  : "，在计算里只占一行。"}
              </div>
            )}
            {displayErrors.general && (
              <div className="pf-field-error" style={{ marginTop: 8 }}>
                {displayErrors.general}
              </div>
            )}
          </div>

          <div className="form-actions" style={{ marginTop: 14 }}>
            <button type="submit" className="btn primary" disabled={busy}>
              {busy ? "正在算…" : "开始对比"}
            </button>
            <span className="muted small">
              单股页的亏损预算不会带到这一页；组合模式不计算最优买入金额。金额只在本次会话使用，不保存，也不能在这里下单。
            </span>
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
          填好买入前可用现金、持有期和账户亏损线，需要的话再加上现有持仓，点「开始对比」就能看到买入前后的账户变化。
        </div>
      )}

      {busy && !result && <div className="card muted">正在读取行情并整理共同历史窗口…</div>}

      {inputsReady && (
        <>
          <div className="pf-subtabs" role="tablist" aria-label="组合结果视图">
            <button
              type="button"
              role="tab"
              aria-selected={subTab === "compare"}
              className={`pf-subtab ${subTab === "compare" ? "active" : ""}`}
              onClick={() => switchTab("compare")}
            >
              风险对比
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={subTab === "overlap"}
              className={`pf-subtab ${subTab === "overlap" ? "active" : ""}`}
              onClick={() => switchTab("overlap")}
              data-testid="subtab-overlap"
            >
              持仓重叠
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={subTab === "plans"}
              className={`pf-subtab ${subTab === "plans" ? "active" : ""}`}
              onClick={() => switchTab("plans")}
              data-testid="subtab-plans"
            >
              方案比较
            </button>
            <span className="muted small">
              改金额、拖滑块、改预算或风险偏好只在本机重算；只有改证券代码、截止日或持有期才重新取数。
            </span>
          </div>

          <div className="card" data-testid="account-slider-card">
            <div className="card-title">
              <h2>假设从现金里拿出多少钱买入 {name}？</h2>
              <span className="pill neutral">
                买入前现金 ¥{formatYuanInt(cashNum)} → 买入后现金 ¥{formatYuanInt(cashNum - invest)}
              </span>
            </div>
            <div className="row between" style={{ marginBottom: 4 }}>
              <div>
                <div className="pf-big">¥{formatYuanInt(invest)}</div>
                <div className="muted small">
                  {cashNum === 0
                    ? "没有可用现金，只展示现状"
                    : invest === 0
                      ? "尚未买入：左右两列完全一致"
                      : `占买入前现金的 ${formatPercentRat(rat(BigInt(invest), BigInt(cashNum)))}`}
                </div>
              </div>
              <div className="row">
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
            <div className="pf-slider-wrap" style={{ paddingTop: 10 }}>
              <input
                type="range"
                min={0}
                max={cashNum}
                step={1}
                value={invest}
                onChange={(e) => setInvestRaw(Number(e.target.value))}
                disabled={cashNum === 0}
                aria-label="买入金额"
              />
              <div className="row between muted small">
                <span>¥0.00</span>
                <span>¥{formatYuanInt(cashNum)}（全部可用现金）</span>
              </div>
            </div>
            <p className="muted small" style={{ marginBottom: 0 }}>
              买入金额从现金里扣，范围从 0 到可用现金；拖到 0 时买入前后两列完全一致，拖到上限时现金同步减少。
              这里也是「持仓重叠」和「方案比较」共用的计划金额：买一半指这个金额的一半（向下取整到元）。
              拖动滑块只在本机重算，不会重新查行情或披露。
            </p>
          </div>

          <div style={{ display: subTab === "compare" ? "block" : "none" }} data-testid="pane-compare">
      {ready && analysis?.error && (
        <div className="alert error" role="alert">
          <strong>计算校验没有通过，先不展示结果</strong>
          <div style={{ marginTop: 4 }}>{analysis.error}</div>
        </div>
      )}

      {ready && analysis && !analysis.error && (
        <>
          {result.source === "fixture" && (
            <div className="alert warn" data-testid="fixture-warning">
              现在展示的是模拟数据：价格是模拟生成的，不是真实行情，只用来体验功能。
            </div>
          )}
          {cashNum === 0 && (
            <div className="alert info" data-testid="no-cash-note">
              买入前可用现金为 0，本次无法追加买入，下面只展示账户现状。
            </div>
          )}
          {(result.droppedCount > 0 || missingEntries.length > 0) && (
            <div className="alert warn" data-testid="common-window-note">
              共同有效的历史窗口有 {result.rows.length} 段；因部分标的缺价，共剔除 {result.droppedCount} 段窗口
              {missingEntries.length > 0
                ? `（${missingEntries.map(([k, c]) => `${displayName(canonicalSymbol(k))} ${c} 次`).join("、")}）`
                : ""}
              。
            </div>
          )}

          <div className="card" data-testid="account-compare-card">
            <div className="card-title">
              <h2>买入前后，账户会怎样？</h2>
              <span className="pill neutral">
                截至 {result.effectiveAsOf} · {SOURCE_LABEL[result.source] || result.source}
              </span>
            </div>

            <div className="grid-2">
              <div>
                <h3>账户里有什么</h3>
                <table className="data" data-testid="asset-table">
                  <thead>
                    <tr>
                      <th>账户里有什么</th>
                      <th>买入前</th>
                      <th>买入后</th>
                    </tr>
                  </thead>
                  <tbody>
                    {result.symbols.map((s, i) => {
                      const key = analysis.keys[i];
                      const preVal = analysis.amountsPre[i];
                      const postVal = analysis.amountsPost[i];
                      const isCand = i === analysis.candidateIndex;
                      let note = "";
                      if (isCand) {
                        if (existingCandidate > 0 && invest > 0) {
                          note = `（已有 ¥${formatYuanInt(existingCandidate)}，本次加 ¥${formatYuanInt(invest)}）`;
                        } else if (existingCandidate > 0) {
                          note = `（已持有 ¥${formatYuanInt(existingCandidate)}，本次未加仓）`;
                        } else if (invest > 0) {
                          note = "（本次买入）";
                        } else {
                          note = "（本次未买入）";
                        }
                      }
                      return (
                        <tr key={s}>
                          <td>
                            {displayName(key)} <span className="mono muted small">{key}</span>
                            {note && <div className="muted small">{note}</div>}
                          </td>
                          <td>¥{formatYuanInt(preVal)}</td>
                          <td>¥{formatYuanInt(postVal)}</td>
                        </tr>
                      );
                    })}
                    <tr>
                      <td>现金</td>
                      <td>¥{formatYuanInt(cashNum)}</td>
                      <td>¥{formatYuanInt(cashNum - invest)}</td>
                    </tr>
                    <tr>
                      <th>总资产</th>
                      <th>¥{formatYuanInt(totalAssets)}</th>
                      <th>¥{formatYuanInt(totalAssets)}</th>
                    </tr>
                  </tbody>
                </table>
              </div>

              <div>
                <h3>买入前后，你最关心的三个数</h3>
                <table className="data" data-testid="compare-table">
                  <thead>
                    <tr>
                      <th>你关心的问题</th>
                      <th>买入前</th>
                      <th>买入后</th>
                      <th>变化</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr>
                      <td>账户亏损至少 {formatMoneyRat(dRat)} 的历史频率</td>
                      <td>{formatPercentRat(analysis.preFreq.ratio)}</td>
                      <td>{formatPercentRat(analysis.postFreq.ratio)}</td>
                      <td>{freqChange(ratSub(analysis.postFreq.ratio, analysis.preFreq.ratio))}</td>
                    </tr>
                    <tr>
                      <td>最差 5% 的时段平均亏多少</td>
                      <td>{formatMoneyRat(analysis.preEs)}</td>
                      <td>{formatMoneyRat(analysis.postEs)}</td>
                      <td>{lossChange(analysis.deltaEs)}</td>
                    </tr>
                    <tr>
                      <td>样本中最大的一笔期末亏损</td>
                      <td>{formatMoneyRat(analysis.preDist.maxLoss)}</td>
                      <td>{formatMoneyRat(analysis.postDist.maxLoss)}</td>
                      <td>{lossChange(ratSub(analysis.postDist.maxLoss, analysis.preDist.maxLoss))}</td>
                    </tr>
                  </tbody>
                </table>
                <p className="muted small" style={{ marginTop: 8, marginBottom: 0 }}>
                  频率的「变化」用百分点表示（例如从 2% 到 5% 是增加 3 个百分点）。
                  买入前后使用同一批历史行情窗口；一次最糟的经历和一批糟糕经历的平均结果，可以朝不同方向变化。
                </p>
              </div>
            </div>
          </div>

          <div className="card" data-testid="attribution-card">
            <div className="card-title">
              <h2>哪些持仓在账户最难的时候亏得最多？</h2>
              <div className="pf-choice-row">
                <button
                  type="button"
                  className={`pf-choice ${view === "post" ? "active" : ""}`}
                  onClick={() => setView("post")}
                >
                  买入后
                </button>
                <button
                  type="button"
                  className={`pf-choice ${view === "pre" ? "active" : ""}`}
                  onClick={() => setView("pre")}
                >
                  买入前
                </button>
              </div>
            </div>
            {(() => {
              const isPost = view === "post";
              const scenarioValues = isPost ? analysis.amountsPost : analysis.amountsPre;
              const scenarioEs = isPost ? analysis.postEs : analysis.preEs;
              const contrib = isPost ? analysis.postContrib : analysis.preContrib;
              const scenarioWindows = isPost ? analysis.postWindows : analysis.preWindows;
              const scenarioCash = isPost ? cashNum - invest : cashNum;
              const shownIndexes = result.symbols
                .map((_, i) => i)
                .filter((i) => scenarioValues[i] > 0n);
              let displayedCentsSum = 0n;
              for (const i of shownIndexes) displayedCentsSum += ratToCents(contrib.ces[i]);
              const totalCents = ratToCents(scenarioEs);
              const roundingDiff = displayedCentsSum - totalCents;

              return (
                <>
                  <p className="muted small" style={{ marginTop: 0 }}>
                    使用账户表现最差的 5% 时段，逐项看每只资产平均亏了多少。当前显示：
                    <strong>{isPost ? "买入后" : "买入前"}</strong>的账户。
                  </p>
                  <div className="pf-table-scroll">
                    <table className="data" data-testid="attribution-table">
                      <thead>
                        <tr>
                          <th>{isPost ? "买入后持仓" : "买入前持仓"}</th>
                          <th>占总资产</th>
                          <th>在账户最差 5% 时段平均造成的损失</th>
                        </tr>
                      </thead>
                      <tbody>
                        {shownIndexes.map((i) => {
                          const r = contrib.ces[i];
                          const s = ratSign(r);
                          return (
                            <tr key={result.symbols[i]}>
                              <td>
                                {displayName(analysis.keys[i])}{" "}
                                <span className="mono muted small">{analysis.keys[i]}</span>
                              </td>
                              <td>
                                {formatPercentRat(
                                  rat(scenarioValues[i], BigInt(totalAssets))
                                )}
                              </td>
                              <td className={s > 0 ? "pf-loss" : s < 0 ? "pf-profit" : ""}>
                                {s > 0
                                  ? formatMoneyRat(r)
                                  : s < 0
                                    ? `平均抵消损失 ${formatMoneyRat(rat(-r.num, r.den))}`
                                    : "¥0.00"}
                              </td>
                            </tr>
                          );
                        })}
                        <tr>
                          <td>现金</td>
                          <td>
                            {formatPercentRat(rat(BigInt(scenarioCash), BigInt(totalAssets)))}
                          </td>
                          <td>¥0.00</td>
                        </tr>
                        <tr>
                          <th>合计</th>
                          <th>100.00%</th>
                          <th>{esText(scenarioEs)}</th>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                  {roundingDiff !== 0n && (
                    <p className="muted small" style={{ marginTop: 6, marginBottom: 0 }}>
                      注：各项四舍五入到分后相加与合计相差 ¥
                      {formatMoneyRat(rat(roundingDiff < 0n ? -roundingDiff : roundingDiff, 100n)).replace("¥", "")}
                      ，计算与校验使用未舍入原值。
                    </p>
                  )}
                  <p className="muted small" style={{ marginTop: 8 }}>
                    这里展示的是各持仓对账户亏损的贡献，合计等于账户在最差 5% 时段的平均结果；
                    有资产在这些时段赚钱时，会显示「平均抵消损失」。买入后新增风险和某只持仓的贡献要分开算：
                    买入会改变哪些日子进入最差一批，所以两个数可能不同。这里暂不推断行业、底层重仓股或因子敞口。
                  </p>

                  <details className="pf-details" data-testid="worst-windows">
                    <summary>
                      展开最差 5% 的时段明细（共 {scenarioWindows.totalCount} 段
                      {scenarioWindows.totalCount > scenarioWindows.rows.length
                        ? `，这里显示最差的前 ${scenarioWindows.rows.length} 段`
                        : ""}
                      ；可逐项复算）
                    </summary>
                    <div className="pf-table-scroll" style={{ marginTop: 8 }}>
                      <table className="data pf-window-table">
                        <thead>
                          <tr>
                            <th>起始日</th>
                            <th>结束日</th>
                            {shownIndexes.map((i) => (
                              <th key={i}>{displayName(analysis.keys[i])}</th>
                            ))}
                            <th>账户合计</th>
                          </tr>
                        </thead>
                        <tbody>
                          {scenarioWindows.rows.map((w) => (
                            <tr key={w.index}>
                              <td className="mono">{w.start}</td>
                              <td className="mono">{w.end}</td>
                              {shownIndexes.map((i) => {
                                const r = w.assetLosses[i];
                                const s = ratSign(r);
                                return (
                                  <td
                                    key={i}
                                    className={s > 0 ? "pf-loss" : s < 0 ? "pf-profit" : ""}
                                  >
                                    {formatSignedYuanRat(r)}
                                  </td>
                                );
                              })}
                              <td
                                className={
                                  ratSign(w.totalLoss) > 0
                                    ? "pf-loss"
                                    : ratSign(w.totalLoss) < 0
                                      ? "pf-profit"
                                      : ""
                                }
                              >
                                {formatSignedYuanRat(w.totalLoss)}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                    <p className="muted small" style={{ marginBottom: 0 }}>
                      表内正数表示亏损、负数表示盈利；每行对应同一对起止日期的历史窗口。买入前后的最差时段可能不同，切换上面的「买入前 / 买入后」可以分别查看。
                    </p>
                  </details>
                </>
              );
            })()}
          </div>

          <div className="card">
            <p className="muted small" style={{ margin: "0 0 10px" }}>
              本页按持有期结束时的盈亏统计：如果第 8 天亏了 25%，第 20 天只亏了 3%，按亏 3% 统计；
              持有期间一度跌多深，留给以后单独做。历史样本里一次都没发生过的事件显示为「0 / N，历史样本中未观察到」，不代表将来不会发生。
            </p>
            <ul className="pf-tips" style={{ marginTop: 0, marginBottom: 0 }}>
              <li>暂按持有期间不换仓、现金收益为零、不计交易费用处理，也不构成买卖建议。</li>
              <li>只使用你录入的资产，不推断其他账户或负债；金额只在本次会话使用，不保存。</li>
              <li>历史表现不代表未来，最差 5% 的平均亏损也不能保证你最多只亏这么多。</li>
            </ul>
          </div>
        </>
      )}
          </div>

          <div
            style={{ display: subTab === "overlap" ? "block" : "none" }}
            data-testid="pane-overlap"
          >
            <PortfolioOverlap
              symbols={validation.symbols}
              valuesPre={overlapValuesPre}
              candidateIndex={validation.candidateIndex}
              candidateSymbol={candKey}
              candidateName={name}
              cashYuan={cashNum}
              investYuan={invest}
              totalYuan={totalAssets}
              names={result?.names}
              disclosures={disc.key === overlapDiscKey ? disc.data : null}
              disclosureStatus={disc.key === overlapDiscKey ? disc.status : "loading"}
              disclosureError={disc.key === overlapDiscKey ? disc.error : null}
              disclosureKey={overlapDiscKey}
              onRetry={() => loadDisclosures({ force: true })}
            />
          </div>

          <div
            style={{ display: subTab === "plans" ? "block" : "none" }}
            data-testid="pane-plans"
          >
            {plansMounted && ready && analysis && !analysis.error && resultCandIndex >= 0 ? (
              <PlanCompare
                prepared={result}
                valuesPre={resultValuesPre}
                candidateIndex={resultCandIndex}
                cashYuan={cashNum}
                investYuan={invest}
                totalYuan={totalAssets}
                horizonDays={result.horizonDays ?? horizon}
              />
            ) : (
              <div className="card muted" data-testid="plans-unavailable">
                {ready && analysis && !analysis.error
                  ? "方案比较暂时不可用：行情结果里找不到本次买入的标的。"
                  : "历史行情不足或还没加载完成，暂时无法比较方案；「持仓重叠」仍可查看。如果刚才的行情请求失败，请先按上面的提示重试或调整持有期。"}
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}
