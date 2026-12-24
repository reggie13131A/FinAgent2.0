"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "../../lib/api";
import { directionDisplay } from "../../lib/direction.mjs";
import "./quant.css";

function todayInput() {
  const now = new Date();
  const local = new Date(now.getTime() + 8 * 3600000);
  return local.toISOString().slice(0, 10);
}

function pct(value, digits = 1) {
  return typeof value === "number" && Number.isFinite(value) ? `${(value * 100).toFixed(digits)}%` : "—";
}

const STATUS_TEXT = {
  ok: { label: "可用", tone: "ok" },
  stale: { label: "已滞后", tone: "warn" },
  no_data: { label: "无数据", tone: "warn" },
};

function seriesPath(points, key, width, height, min, max) {
  const span = max - min || 1;
  return points
    .map((point, index) => {
      const x = (index / Math.max(points.length - 1, 1)) * width;
      const y = height - ((point[key] - min) / span) * height;
      return `${index === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
}

function QuantChart({ points, valueKey, format, references = [] }) {
  const [hover, setHover] = useState(null);
  if (!points || points.length < 2) return null;
  const width = 800;
  const height = 170;
  const values = points.map((p) => p[valueKey]);
  const floor = Math.min(...values);
  const ceiling = Math.max(...values);
  const middle = (floor + ceiling) / 2;
  const path = seriesPath(points, valueKey, width, height, floor, ceiling);
  const area = `${path} L${width},${height} L0,${height} Z`;
  const yOf = (value) => height - ((value - floor) / (ceiling - floor || 1)) * height;
  const last = values[values.length - 1];

  function handleMove(event) {
    const rect = event.currentTarget.getBoundingClientRect();
    if (!rect.width) return;
    const ratio = Math.min(Math.max((event.clientX - rect.left) / rect.width, 0), 1);
    setHover({ index: Math.round(ratio * (points.length - 1)), ratio });
  }

  const hoverPoint = hover ? points[hover.index] : null;

  return (
    <div className="quant-chart">
      <div
        className="quant-chart-plot"
        onMouseMove={handleMove}
        onMouseLeave={() => setHover(null)}
      >
        <svg viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" role="img" aria-label="历史走势">
          <path d={area} className="quant-chart-area" />
          <path d={path} className="quant-chart-line" />
          {references.map((ref) => (
            <line
              key={ref.label}
              x1="0"
              x2={width}
              y1={yOf(ref.value)}
              y2={yOf(ref.value)}
              className="quant-chart-ref"
            />
          ))}
          {hoverPoint && (
            <line
              x1={(hover.index / Math.max(points.length - 1, 1)) * width}
              x2={(hover.index / Math.max(points.length - 1, 1)) * width}
              y1="0"
              y2={height}
              className="quant-chart-cursor"
            />
          )}
          <circle cx={width} cy={yOf(last)} r="4" className="quant-chart-dot" />
        </svg>
        <div className="quant-y-axis" aria-hidden="true">
          <span>{format(ceiling)}</span>
          <span>{format(middle)}</span>
          <span>{format(floor)}</span>
        </div>
        {references.map((ref) => (
          <span
            key={`${ref.label}-label`}
            className="quant-ref-label"
            style={{ top: `${(yOf(ref.value) / height) * 100}%` }}
          >
            {ref.label} {format(ref.value)}
          </span>
        ))}
        {hoverPoint && (
          <div className="quant-tooltip" style={{ left: `${hover.ratio * 100}%` }}>
            <strong>{format(hoverPoint[valueKey])}</strong>
            <span>{hoverPoint.date}</span>
          </div>
        )}
      </div>
      <div className="quant-chart-axis">
        <span>{points[0].date}</span>
        <span className="quant-axis-range">
          区间 {format(floor)} ~ {format(ceiling)}
        </span>
        <span>{points[points.length - 1].date}</span>
      </div>
    </div>
  );
}

export default function QuantPage() {
  const [asOf, setAsOf] = useState(todayInput());
  const [data, setData] = useState(null);
  const [history, setHistory] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const load = useCallback(async (value) => {
    setLoading(true);
    setError("");
    try {
      const cutoff = value === todayInput() ? new Date().toISOString() : value;
      const [regime, trend] = await Promise.all([
        api(`/api/market/regime?as_of=${encodeURIComponent(cutoff)}`),
        api(`/api/market/regime/history?as_of=${encodeURIComponent(cutoff)}&window=250`).catch(() => null),
      ]);
      setData(regime);
      setHistory(trend);
    } catch (err) {
      setData(null);
      setHistory(null);
      setError(err.message || "查询失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load(todayInput());
  }, [load]);

  const status = data ? STATUS_TEXT[data.status] || { label: data.status, tone: "warn" } : null;
  const direction = directionDisplay(data);
  const snapshot = data?.snapshot || {};
  const bounds = Array.isArray(data?.volatility_boundaries) ? data.volatility_boundaries : [];
  const hmm = data?.hmm || {};
  const hv = data?.high_volatility_5d || {};

  return (
    <section className="quant-page">
      <header className="quant-heading">
        <span className="quant-kicker">QUANTITATIVE · 量化分析</span>
        <h1>量化分析</h1>
        <p>沪深300 · 市场状态、短期波动风险与 10 个交易日方向预判。</p>
      </header>

      <form className="quant-query" onSubmit={(e) => { e.preventDefault(); load(asOf); }}>
        <label htmlFor="quant-as-of">截止日期</label>
        <input
          id="quant-as-of"
          type="date"
          value={asOf}
          max={todayInput()}
          onChange={(e) => setAsOf(e.target.value)}
        />
        <button className="btn" type="submit" disabled={loading}>
          {loading ? "查询中…" : "查询"}
        </button>
        <span className="quant-hint">北京时间 18 点后当日数据才可用，非交易日自动回退到最近交易日。</span>
      </form>

      {error && <div className="alert">{error}</div>}

      {data && (
        <>
          <div className="quant-meta">
            <span className={`quant-chip ${status.tone}`}>{status.label}</span>
            <span>数据截至 <strong>{String(data.actual_as_of || "").slice(0, 10) || "—"}</strong></span>
            <span>覆盖 <strong>{snapshot.trading_days ?? "—"}</strong> 个交易日</span>
            <span>快照来源 <strong>{snapshot.snapshot_source === "runtime" ? "每日更新" : "随包基线"}</strong></span>
            <span>引擎版本 <strong>{snapshot.delivery_version || "—"}</strong></span>
          </div>

          {data.status !== "ok" && (
            <div className="alert">
              数据未覆盖所查日期（实际可用 {String(data.actual_as_of || "").slice(0, 10) || "—"}），
              因此不得据此做当期解读，只能作为历史背景。
            </div>
          )}

          <div className="quant-grid">
            <article className="quant-card">
              <span className="quant-label">市场状态</span>
              <strong className="quant-value">{data.trend || "—"}</strong>
              <span className="quant-sub">已持续 {data.trend_days ?? "—"} 个交易日</span>
            </article>
            <article className="quant-card">
              <span className="quant-label">波动风险</span>
              <strong className="quant-value">{data.risk_20d || "—"}</strong>
              <span className="quant-sub">
                已持续 {data.risk_days ?? "—"} 个交易日
                {bounds.length === 2 && ` · 分界 ${pct(bounds[0])} / ${pct(bounds[1])}`}
              </span>
            </article>
            <article className="quant-card">
              <span className="quant-label">20 日年化波动</span>
              <strong className="quant-value">{pct(data.volatility_20d_ann)}</strong>
              <span className="quant-sub">近 20 日累计收益 {pct(data.return20, 2)}</span>
            </article>
            <article className="quant-card">
              <span className="quant-label">未来 5 日高波动概率</span>
              <strong className="quant-value">{pct(hv.probability)}</strong>
              <span className="quant-sub">
                历史基准 {pct(hv.historical_rate)} · 阈值 {pct(hv.threshold_ann)}
              </span>
            </article>
          </div>

          <article className="quant-block quant-direction">
            <header><h2>沪深300 · 10 日方向预判</h2><span className="quant-chip">仅供参考</span></header>
            {direction ? (
              <>
                <div className="qd-stats">
                  <div><span>上涨概率</span><strong>{direction.up} <small>{direction.label}</small></strong></div>
                  <div><span>未上涨概率（含持平）</span><strong>{direction.other}</strong></div>
                  <div><span>历史上涨基准</span><strong>{direction.baseline}</strong></div>
                  <div><span>相对基准</span><strong>{direction.gap}</strong></div>
                </div>
                <div className="qd-track" aria-hidden="true">
                  <div style={{ width: direction.up }} />
                  <i style={{ left: direction.baseline }} />
                </div>
                <p className="quant-note">蓝条表示上涨概率，竖线表示历史基准。以信号日为 T，比较 T+11 与 T+1 的收盘价，按交易日计算。
                  上涨概率高于 50% 标记为偏涨，低于 50% 标记为偏弱。历史优势未达统计显著。</p>
                <details><summary>模型口径与检验结果</summary>
                  <p className="quant-note">{data.direction_10d.note}</p>
                  <p className="quant-note">基准取 2011 年以来、截至当月首个交易日前已结算的同口径上涨比例。</p>
                </details>
              </>
            ) : <p className="quant-note">当前日期没有可用的方向结果。波动风险和当前趋势不用于填补方向概率。</p>}
          </article>

          {history && (() => {
            const rank = Math.round(history.percentiles.volatility_pressure * 100);
            const currentVol = history.latest?.volatility_20d_ann;
            const dailySwing = typeof currentVol === "number" ? currentVol / Math.sqrt(252) : null;
            const pressureWord =
              rank >= 80 ? "已经明显紧张" : rank >= 50 ? "属于中等偏上，有点颠但还不算危险" : "还比较平静";
            const volMedian = history.reference.volatility_median;
            const volP80 = history.reference.volatility_p80;
            const volWord =
              typeof currentVol !== "number"
                ? "—"
                : currentVol >= volP80
                  ? `它已经越过了只有 20% 日子才会超过的“偏紧张线”（${pct(volP80)}），现在比过去一年绝大多数时间都颠`
                  : currentVol >= volMedian
                    ? `它高于过去一年一半日子的水平（${pct(volMedian)}），但离“偏紧张线”（${pct(volP80)}）还有一段`
                    : `它低于过去一年一半日子的水平（${pct(volMedian)}），说明最近比过去一年多数时间都平静`;
            const hvLatest = history.latest?.high_volatility_prob;
            const hvMedian = history.reference.high_vol_prob_median;
            const hvRank = Math.round(history.percentiles.high_volatility_prob * 100);
            const hvAbove = Math.max(0, 100 - hvRank);
            const thresholdAnn = typeof hv.threshold_ann === "number" ? hv.threshold_ann : null;
            const thresholdDaily = thresholdAnn !== null ? thresholdAnn / Math.sqrt(252) : null;
            const hvBase = typeof hv.historical_rate === "number" ? hv.historical_rate : null;
            const hvOneIn = hvBase && hvBase > 0 ? Math.max(2, Math.round(1 / hvBase)) : null;
            const hvVsMedian =
              typeof hvLatest === "number" && typeof hvMedian === "number" && hvLatest >= hvMedian;
            const hvWord =
              hvRank >= 80
                ? "模型认为未来一周出现剧烈颠簸的可能性偏高，需要提高警惕"
                : hvRank >= 50
                  ? "模型认为未来一周变颠的可能性中等偏上，略高于平时"
                  : "模型目前认为未来一周大概率还是“正常晃”，突然变得剧烈波动的可能性偏低";
            return (
            <>
              <article className="quant-block">
                <h2>大盘波动有多剧烈 · 近 20 日</h2>
                <div className="quant-percentile">
                  <div className="quant-percentile-main">
                    <strong className="quant-big">{rank}%</strong>
                    <span className="quant-sub">
                      过去一年（{history.window} 个交易日）里，有 {rank}% 的日子比现在更平静 —— 现在{pressureWord}
                    </span>
                  </div>
                  <div className="quant-percentile-ref">
                    <span>一半日子低于 <strong>{pct(history.reference.volatility_median)}</strong></span>
                    <span>只有 20% 的日子超过 <strong>{pct(history.reference.volatility_p80)}</strong></span>
                    <span>
                      一年最高 <strong>{pct(history.reference.volatility_max)}</strong> · 最低{" "}
                      <strong>{pct(history.reference.volatility_min)}</strong>
                    </span>
                  </div>
                </div>
                <QuantChart
                  points={history.points}
                  valueKey="volatility_20d_ann"
                  format={(value) => pct(value)}
                  references={[
                    { label: "一半日子", value: history.reference.volatility_median },
                    { label: "偏紧张线", value: history.reference.volatility_p80 },
                  ]}
                />
                <p className="quant-note">
                  <strong>这条线画的是什么：</strong>把沪深300 最近 20 个交易日每天的涨跌幅度，换算成“一年大概会有多大起落”。
                  线往上走，说明最近大盘每天上蹿下跳更厉害、拿股票更容易心慌；线往下走，说明行情更平静。
                </p>
                <p className="quant-note">
                  现在这条线在 <strong>{pct(currentVol)}</strong>
                  {dailySwing !== null && <>，大致相当于这段时间大盘<strong>平均每天上下晃 {pct(dailySwing)}</strong></>}
                  ；如果按这个劲头持续一年，指数一年内的起落幅度大概在 <strong>±{pct(currentVol)}</strong>{" "}
                  这个量级。{volWord}。
                </p>
                <p className="quant-note">
                  图中两条虚线是参照：下面那条是过去一年<strong>一半日子</strong>的水平，上面那条是只有{" "}
                  <strong>20% 的日子</strong>才会超过的“偏紧张线”。这是颠簸程度，不是涨跌预测。
                </p>
              </article>

              <article className="quant-block">
                <h2>未来一周会不会更颠 · 大幅波动概率</h2>
                <div className="quant-percentile">
                  <div className="quant-percentile-main">
                    <strong className="quant-big">{pct(hvLatest)}</strong>
                    <span className="quant-sub">
                      模型估算：未来 5 个交易日里，大盘出现“大幅波动”的可能性 ——{" "}
                      {hvVsMedian ? "高于" : "低于"}过去一年一半日子（{pct(hvMedian)}）
                    </span>
                  </div>
                  <div className="quant-percentile-ref">
                    <span>一半日子低于 <strong>{pct(hvMedian)}</strong></span>
                    <span>过去一年约 <strong>{hvAbove}%</strong> 的日子比现在高</span>
                    {thresholdAnn !== null && (
                      <span>
                        大幅波动门槛 <strong>{pct(thresholdAnn)}</strong>（年化）
                      </span>
                    )}
                  </div>
                </div>
                <QuantChart
                  points={history.points}
                  valueKey="high_volatility_prob"
                  format={(value) => pct(value)}
                  references={[{ label: "一半日子", value: hvMedian }]}
                />
                <p className="quant-note">
                  <strong>这条线画的是什么：</strong>每个点都是当天收盘后，模型对“接下来 5 个交易日大盘会不会大幅波动”给出的把握程度
                  （0% 表示认定不会，100% 表示认定一定会）。线往上冲，说明那天模型觉得未来一周很可能要剧烈颠簸；线往下走，说明模型觉得接下来一周会风平浪静。
                </p>
                <p className="quant-note">
                  这里的“大幅波动”，指未来一周沪深300 的波动幅度超过
                  <strong>
                    {thresholdAnn !== null ? `年化 ${pct(thresholdAnn)}` : "历史偏紧张线"}
                  </strong>
                  {thresholdDaily !== null && (
                    <>，大约相当于<strong>每天上下晃超过 {pct(thresholdDaily)}</strong></>
                  )}
                  。它<strong>既可能是大涨也可能是大跌</strong>，所以不是看跌信号。
                </p>
                <p className="quant-note">
                  现在这个概率是 <strong>{pct(hvLatest)}</strong>
                  ，过去一年一半日子是 {pct(hvMedian)}，而且一年里大约有 {hvAbove}% 的日子这个概率比现在更高。
                  {hvWord}。
                  {hvBase !== null && (
                    <>
                      {" "}作为参照：过去同类情况下这种“大幅波动”实际出现的频率约为 <strong>{pct(hvBase)}</strong>
                      {hvOneIn && `（大约每 ${hvOneIn} 次里 1 次）`}。
                    </>
                  )}
                </p>
              </article>
            </>
            );
          })()}

          <article className="quant-block">
            <h2>隐状态概率</h2>
            <div className="quant-bars">
              {["低", "中", "高"].map((label, index) => {
                const value = Array.isArray(hmm.low_mid_high) ? hmm.low_mid_high[index] : undefined;
                return (
                  <div key={label} className="quant-bar">
                    <span>{label}波动</span>
                    <div className="quant-track"><i style={{ width: pct(value, 1) }} /></div>
                    <strong>{pct(value)}</strong>
                  </div>
                );
              })}
            </div>
            <p className="quant-note">
              这是模型对当前市场处在“低 / 中 / 高波动状态”哪种的判断和把握程度，三个数加起来 100%。
              当前判定状态：{hmm.state || "—"}{hmm.uncertain ? "（模型置信度偏低）" : ""}。
              它同样只说明颠不颠，不代表涨跌方向。
            </p>
          </article>

          <article className="quant-block">
            <h2>使用限制</h2>
            <p className="quant-note">{data.display_notice}</p>
            <p className="quant-note">
              “上行 / 下行 / 震荡”描述当前市场状态。指数方向概率不能用于推断个股涨跌。
            </p>
            <p className="quant-note">
              该结果标记为 <strong>{data.validation_status}</strong>，不进入基本面证据准入链路。
            </p>
          </article>
        </>
      )}

    </section>
  );
}
