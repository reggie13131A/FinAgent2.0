"use client";

import { useEffect, useRef, useState } from "react";
import { api } from "../lib/api";
import { readPortfolioDraft, writePortfolioDraft } from "../lib/portfolioDraft";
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

  const mergedShares = new Map();
  const order = [];
  holdings.forEach((row, i) => {
    const codeRaw = String(row.code ?? "").trim();
    const sharesRaw = String(row.shares ?? "").trim();
    if (!codeRaw && !sharesRaw) return;
    if (!codeRaw) {
      errors.rows[row.id] = `第 ${i + 1} 行请填写证券代码`;
      return;
    }
    if (!sharesRaw) {
      errors.rows[row.id] = `第 ${i + 1} 行请填写持有多少股`;
      return;
    }
    if (!isValidSymbol(codeRaw)) {
      errors.rows[row.id] = `第 ${i + 1} 行证券代码格式不对（例如 600176 或 510300）`;
      return;
    }
    const shares = parseYuanInt(sharesRaw, { allowZero: false });
    if (shares === null) {
      errors.rows[row.id] = `第 ${i + 1} 行持有股数要填大于 0 的整数（股）`;
      return;
    }
    if (shares > 1000000000) {
      errors.rows[row.id] = "持股数量过大";
      return;
    }
    const key = canonicalSymbol(codeRaw);
    if (!mergedShares.has(key)) {
      mergedShares.set(key, 0);
      order.push(key);
    }
    const next = mergedShares.get(key) + shares;
    if (next > 1000000000) {
      errors.rows[row.id] = "持股数量过大";
      return;
    }
    mergedShares.set(key, next);
  });

  const candKey = canonicalSymbol(candidateSymbol);
  const symbols = [...order];
  if (!mergedShares.has(candKey)) {
    mergedShares.set(candKey, 0);
    symbols.push(candKey);
  }
  const candidateIndex = symbols.indexOf(candKey);
  let hasError = Boolean(errors.cash) || Object.keys(errors.rows).length > 0 || Boolean(errors.general);
  if (!hasError && cash === 0 && order.length === 0) {
    errors.general = "请至少填写买入前可用现金，或一项现有持仓";
    hasError = true;
  }
  return { errors, hasError, cash, mergedShares, symbols, candidateIndex };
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
  const [holdings, setHoldings] = useState([{ id: 1, code: "", shares: "" }]);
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
  const activeFirstRef = useRef(true);
  const [hydrated, setHydrated] = useState(false);

  // 切页或刷新后恢复上次填写的账户参数与持仓
  useEffect(() => {
    const a = readPortfolioDraft().account;
    if (a && typeof a === "object") {
      if (typeof a.cashText === "string") setCashText(a.cashText);
      if (Array.isArray(a.holdings)) {
        const rows = a.holdings
          .filter((r) => r && typeof r === "object")
          .map((r, idx) => ({
            id: idx + 1,
            code: String(r.code ?? ""),
            shares: String(r.shares ?? ""),
          }));
        if (rows.length > 0) {
          setHoldings(rows);
          nextIdRef.current = rows.length + 1;
        }
      }
      if ([5, 20, 60].includes(a.horizon)) setHorizon(a.horizon);
      if (Number.isSafeInteger(a.investRaw) && a.investRaw >= 0) setInvestRaw(a.investRaw);
      if (LOSS_CHOICES.some((c) => c.value === a.lossMode)) setLossMode(a.lossMode);
      if (typeof a.customLoss === "string") setCustomLoss(a.customLoss);
      if (["compare", "overlap", "plans"].includes(a.subTab)) {
        setSubTab(a.subTab);
        if (a.subTab === "plans") setPlansMounted(true);
      }
    }
    setHydrated(true);
  }, []);

  useEffect(() => {
    if (!hydrated) return;
    writePortfolioDraft({
      account: { cashText, holdings, horizon, investRaw, lossMode, customLoss, subTab },
    });
  }, [hydrated, cashText, holdings, horizon, investRaw, lossMode, customLoss, subTab]);

  const validation = validateAccount(cashText, holdings, symbol);
  const cashNum = validation.cash;
  const invest = cashNum === null ? 0 : Math.min(Math.max(0, investRaw), cashNum);
  const candKey = canonicalSymbol(symbol);
  const existingCandidateShares = validation.mergedShares.get(candKey) || 0;
  const displayErrors = touched ? validation.errors : { rows: {}, cash: null, general: null };
  const cutoffLabel = String(asOf || "").slice(0, 10);

  // 用行情返回的截至日收盘价，把「持有多少股」折算成市值（元，四舍五入到元）
  const priceByKey = {};
  if (result) {
    for (const s of result.symbols || []) {
      const k = canonicalSymbol(s);
      const raw = result.lastClose?.[s] ?? result.lastClose?.[k];
      if (raw !== undefined && Number.isFinite(Number(raw)) && Number(raw) > 0) {
        priceByKey[k] = String(raw);
      }
    }
  }
  let valuesByKey = null;
  let totalAssets = null;
  if (!validation.hasError && cashNum !== null) {
    const vals = new Map();
    let sum = cashNum;
    let missing = false;
    for (const k of validation.symbols) {
      const shares = validation.mergedShares.get(k) || 0;
      if (shares === 0) {
        vals.set(k, 0n);
        continue;
      }
      const price = priceByKey[k];
      if (price === undefined) {
        missing = true;
        break;
      }
      const yuan = Math.round(shares * Number(price));
      vals.set(k, BigInt(yuan));
      sum += yuan;
    }
    if (!missing && Number.isSafeInteger(sum)) {
      valuesByKey = vals;
      totalAssets = sum;
    }
  }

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
    if (!active) return;
    // 首次挂载或恢复草稿时保留已填内容，只在后续切回本模式时重置亏损线
    if (activeFirstRef.current) {
      activeFirstRef.current = false;
      return;
    }
    setLossMode("10");
    setCustomLoss("");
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
    setHoldings((prev) => [...prev, { id, code: "", shares: "" }]);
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
  const inputsReady =
    hasRun && touched && !validation.hasError && Boolean(valuesByKey);
  const overlapDiscKey = validation.hasError
    ? null
    : `${validation.symbols.join(",")}|${asOf}|disclosures`;
  const overlapValuesPre = valuesByKey
    ? validation.symbols.map((k) => valuesByKey.get(k) ?? 0n)
    : [];
  const resultKeys = result ? result.symbols.map((s) => canonicalSymbol(s)) : [];
  const resultCandIndex = resultKeys.indexOf(candKey);
  const resultValuesPre = resultKeys.map((k) => (valuesByKey && valuesByKey.get(k)) || 0n);
  const ready =
    Boolean(result) &&
    result.key === currentKey &&
    !validation.hasError &&
    !lossError &&
    touched &&
    Boolean(valuesByKey);

  let analysis = null;
  if (result && ready && dRat && totalAssets !== null) {
    const keys = result.symbols.map((s) => canonicalSymbol(s));
    const candidateIndex = keys.indexOf(candKey);
    const cash = cashNum;
    if (candidateIndex < 0) {
      analysis = { error: "行情结果里找不到本次买入的标的" };
    } else {
      try {
        const valuesPre = keys.map((k) => valuesByKey.get(k) ?? 0n);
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
          填入现有现金和持仓，看买入后整个账户的风险变化。行情截至 <strong>{cutoffLabel}</strong>。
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
              {lossMode === "custom" ? (
                dRat ? (
                  <span className="pf-hint">固定亏损线 {formatMoneyRat(dRat)}</span>
                ) : null
              ) : totalAssets !== null && totalAssets > 0 && dRat ? (
                <span className="pf-hint">
                  按账户总资产 ¥{formatYuanInt(totalAssets)} 的 {lossMode}% = {formatMoneyRat(dRat)}
                </span>
              ) : (
                <span className="pf-hint">开始对比后按账户总资产计算</span>
              )}
            </div>
          </div>

          <div style={{ marginTop: 14 }}>
            <div className="row between" style={{ marginBottom: 6 }}>
              <div>
                <strong style={{ fontSize: 13 }}>现有持仓（A 股或场内 ETF）</strong>
                <div className="muted small" style={{ marginTop: 2 }}>
                  填持有多少股，市值按截止日收盘价自动折算；可留空。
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
                    <th style={{ width: "24%" }}>证券代码</th>
                    <th style={{ width: "16%" }}>持有多少股</th>
                    <th>名称</th>
                    <th
                      style={{ width: "24%" }}
                      title="按截至日收盘价折算；截止日为历史日期时使用前复权价，可能与当时实际市价有偏差"
                    >
                      市值（元）
                    </th>
                    <th style={{ width: 70 }}>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {holdings.length === 0 && (
                    <tr>
                      <td colSpan={5} className="muted small">
                        还没有填写持仓，纯现金也可直接对比。
                      </td>
                    </tr>
                  )}
                  {holdings.map((row) => {
                    const key = canonicalSymbol(row.code);
                    const nm = key
                      ? result?.names?.[key] || (key === candKey ? name : "")
                      : "";
                    const rowErr = displayErrors.rows[row.id];
                    const rowShares = parseYuanInt(String(row.shares ?? "").trim(), { allowZero: false });
                    const price = key ? priceByKey[key] : undefined;
                    const rowValue =
                      rowShares !== null && price !== undefined
                        ? Math.round(rowShares * Number(price))
                        : null;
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
                            placeholder="例如 1000"
                            value={row.shares}
                            onChange={(e) => updateRow(row.id, "shares", e.target.value)}
                            aria-label="持有多少股"
                          />
                        </td>
                        <td className="small">
                          {nm || <span className="muted">填写代码后自动带出</span>}
                          {key === candKey && (
                            <div className="pf-note">本次买入的候选股票</div>
                          )}
                        </td>
                        <td className="small">
                          {rowValue !== null ? (
                            <>
                              <strong>¥{formatYuanInt(rowValue)}</strong>
                              <div className="muted small">
                                ¥{price} × {rowShares} 股
                              </div>
                            </>
                          ) : rowShares !== null && price === undefined ? (
                            <span className="muted">开始对比后按收盘价折算</span>
                          ) : (
                            <span className="muted">—</span>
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
            {existingCandidateShares > 0 && (
              <div className="pf-merge-note" data-testid="merge-note">
                你已持有 {name}（{candKey}）：{existingCandidateShares} 股
                {invest > 0
                  ? `，本次加仓 ¥${formatYuanInt(invest)}，合并到同一只股票一起算。`
                  : "，本次未加仓。"}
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
          填好上面的内容，点「开始对比」看买入前后的账户变化。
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
                    if (existingCandidateShares > 0 && invest > 0) {
                      note = `（已有 ${existingCandidateShares} 股，本次加 ¥${formatYuanInt(invest)}）`;
                    } else if (existingCandidateShares > 0) {
                      note = `（已持有 ${existingCandidateShares} 股，本次未加仓）`;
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

            <h3 style={{ marginTop: 22 }}>买入前后，你最关心的三个数</h3>
            <p className="muted small" style={{ margin: "0 0 10px" }}>
              把现在的账户放进过去 {result.rows.length} 段「持有 {result.horizonDays ?? horizon} 个交易日」的历史行情里，比较买入前后的结果。
            </p>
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
                  <td>
                    账户亏损达到亏损线的历史频率
                    <div className="muted small">
                      {lossMode === "custom"
                        ? `亏损线 = 你填的固定金额 ${formatMoneyRat(dRat)}`
                        : `亏损线 = 账户总资产 ¥${formatYuanInt(totalAssets)} × ${lossMode}% = ${formatMoneyRat(dRat)}`}
                      ；统计 {result.rows.length} 段持有期里，期末亏损触及这条线的占比
                    </div>
                  </td>
                  <td>{formatPercentRat(analysis.preFreq.ratio)}</td>
                  <td>{formatPercentRat(analysis.postFreq.ratio)}</td>
                  <td>{freqChange(ratSub(analysis.postFreq.ratio, analysis.preFreq.ratio))}</td>
                </tr>
                <tr>
                  <td>
                    最差 5% 时段，账户平均亏多少
                    <div className="muted small">把全部持有期按账户亏损从大到小排，取最差的 5% 算平均</div>
                  </td>
                  <td>{formatMoneyRat(analysis.preEs)}</td>
                  <td>{formatMoneyRat(analysis.postEs)}</td>
                  <td>{lossChange(analysis.deltaEs)}</td>
                </tr>
                <tr>
                  <td>
                    历史样本中亏得最惨的一次
                    <div className="muted small">全部持有期里，账户期末亏损金额最大的那一次</div>
                  </td>
                  <td>{formatMoneyRat(analysis.preDist.maxLoss)}</td>
                  <td>{formatMoneyRat(analysis.postDist.maxLoss)}</td>
                  <td>{lossChange(ratSub(analysis.postDist.maxLoss, analysis.preDist.maxLoss))}</td>
                </tr>
              </tbody>
            </table>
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
                    把整个账户当成一个投资组合：先挑出账户整体亏损最严重的 5% 时段，再看每只持仓在这批时段里平均亏了多少。当前是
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
                      注：逐项四舍五入到分后相加，与合计相差 ¥
                      {formatMoneyRat(rat(roundingDiff < 0n ? -roundingDiff : roundingDiff, 100n)).replace("¥", "")}
                      ；计算使用未舍入原值。
                    </p>
                  )}
                  <div className="pf-attrib-explain">
                    <div className="pf-attrib-explain-title">这些数是怎么算出来的？</div>
                    <ul>
                      <li>
                        <strong>最差 5% 时段：</strong>
                        在 {result.rows.length} 段「持有 {result.horizonDays ?? horizon} 个交易日」的历史窗口里，按整个账户（持仓 +
                        现金）的期末盈亏排序，取亏损最严重的前 5%。
                      </li>
                      <li>
                        <strong>每行金额：</strong>
                        该持仓的市值 × 它在这批时段里的平均涨跌幅；各行相加就是「合计」，等于整个账户在最差 5% 时段的平均亏损（当前{" "}
                        {esText(scenarioEs)}）。
                      </li>
                      <li>
                        <strong>现金与抵消：</strong>
                        现金不涨跌，所以是 ¥0；某只持仓在这批时段里反而上涨，会显示为「平均抵消损失」。
                      </li>
                      <li>
                        <strong>买入前后：</strong>
                        买入会改变账户整体的盈亏排序，进入最差 5% 的时段可能不同，可切换上面的按钮分别查看。
                      </li>
                    </ul>
                  </div>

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
                      正数表示亏损，负数表示盈利；每行是一对起止日期。
                    </p>
                  </details>
                </>
              );
            })()}
          </div>

          <div className="card">
            <ul className="pf-tips" style={{ margin: 0 }}>
              <li>只按持有期结束时的盈亏统计，中途跌多深不算在内；历史样本里没出现过的情况不代表将来不会发生。</li>
              <li>暂按持有期中不换仓、现金收益为零、不计交易费用处理；只使用你录入的资产，不构成买卖建议。金额只在当前浏览器会话使用，不上传。</li>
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
