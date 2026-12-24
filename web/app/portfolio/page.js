"use client";

import { useEffect, useState } from "react";
import PortfolioPanel from "../../components/PortfolioPanel";
import { canonicalSymbol, isValidSymbol } from "../../lib/portfolioMath";
import { readPortfolioDraft, writePortfolioDraft } from "../../lib/portfolioDraft";

function toInputDate(value) {
  const date = value ? new Date(value) : new Date();
  const valid = Number.isNaN(date.getTime()) ? new Date() : date;
  const local = new Date(valid.getTime() - valid.getTimezoneOffset() * 60000);
  return local.toISOString().slice(0, 16);
}

export default function PortfolioPage() {
  const [symbol, setSymbol] = useState("600176");
  const [name, setName] = useState("中国巨石");
  const [asOf, setAsOf] = useState("");
  const [selected, setSelected] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const picker = readPortfolioDraft().picker || {};
    const nextSymbol = params.get("symbol") || picker.symbol || "600176";
    const nextName = params.get("name") || picker.name || "中国巨石";
    const nextAsOf = toInputDate(params.get("asOf") || picker.asOf);
    setSymbol(nextSymbol);
    setName(nextName);
    setAsOf(nextAsOf);
    writePortfolioDraft({ picker: { symbol: nextSymbol, name: nextName, asOf: nextAsOf } });
    if (!isValidSymbol(nextSymbol)) {
      setError("链接中的证券代码无效，请重新输入。");
      setSelected(null);
      return;
    }
    const parsed = new Date(nextAsOf);
    setSelected({
      symbol: canonicalSymbol(nextSymbol),
      name: nextName,
      asOf: parsed.toISOString(),
      versionId: params.get("versionId") || null,
    });
  }, []);

  function applySubject(event) {
    event.preventDefault();
    setError("");
    if (!isValidSymbol(symbol)) {
      setError("股票请输入 6 位 A 股代码（如 600176）。");
      return;
    }
    const parsed = new Date(asOf);
    if (Number.isNaN(parsed.getTime())) {
      setError("请选择有效的模拟截止时间。");
      return;
    }
    const next = {
      symbol: canonicalSymbol(symbol),
      name: name.trim() || symbol.trim(),
      asOf: parsed.toISOString(),
      versionId: null,
    };
    setSelected(next);
    writePortfolioDraft({ picker: { symbol: next.symbol, name: next.name, asOf: asOf } });
    const query = new URLSearchParams({ symbol: next.symbol, name: next.name, asOf: next.asOf });
    window.history.replaceState(null, "", `/portfolio?${query.toString()}`);
  }

  return (
    <div className="portfolio-page">
      <section className="main-card portfolio-intro">
        <div className="eyebrow">PORTFOLIO DESIGN · 仓位方案</div>
        <h1>这笔钱，投多少更合适？</h1>
        <p>观察波动是否超出自己的承受范围。</p>
      </section>

      <form className="card portfolio-picker" onSubmit={applySubject}>
        <label className="field">
          股票代码
          <input type="text" data-testid="portfolio-symbol" value={symbol} onChange={(event) => setSymbol(event.target.value)} placeholder="例如 600176" />
        </label>
        <label className="field">
          公司名称
          <input type="text" value={name} onChange={(event) => setName(event.target.value)} placeholder="用于页面展示" />
        </label>
        <label className="field">
          模拟截止时间
          <input type="datetime-local" value={asOf} onChange={(event) => setAsOf(event.target.value)} required />
        </label>
        <div className="portfolio-picker-actions">
          <button className="btn primary" type="submit">应用标的</button>
          <span className="muted small">真实标的使用公开前复权日线。</span>
        </div>
      </form>
      {error && <div className="alert error" role="alert">{error}</div>}
      {selected ? (
        <PortfolioPanel
          key={`${selected.symbol}|${selected.asOf}`}
          symbol={selected.symbol}
          name={selected.name}
          asOf={selected.asOf}
          versionId={selected.versionId}
        />
      ) : (
        <div className="card muted">正在准备仓位模拟工具…</div>
      )}
    </div>
  );
}
