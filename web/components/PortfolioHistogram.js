"use client";

import { useState } from "react";
import { formatMoneyRat, formatPercentRat } from "../lib/portfolioMath";

const W = 760;
const H = 270;
const PAD = { left: 46, right: 18, top: 26, bottom: 46 };

function ratToNumber(r) {
  return Number(r.num) / Number(r.den);
}

export default function PortfolioHistogram({ hist, thresholdRat }) {
  const [hover, setHover] = useState(null);
  const bins = hist.bins;
  const plotW = W - PAD.left - PAD.right;
  const plotH = H - PAD.top - PAD.bottom;
  const baselineY = PAD.top + plotH;

  const dataLo = ratToNumber(bins[0].lo);
  const dataHi = ratToNumber(bins[bins.length - 1].hi);
  const lineVal = thresholdRat ? -ratToNumber(thresholdRat) : null;
  let lo = Math.min(dataLo, 0, lineVal === null ? Infinity : lineVal);
  let hi = Math.max(dataHi, 0, lineVal === null ? -Infinity : lineVal);
  if (!Number.isFinite(lo)) lo = dataLo;
  if (!Number.isFinite(hi)) hi = dataHi;
  if (hi <= lo) {
    const pad = Math.max(1, Math.abs(lo) * 0.05);
    lo -= pad;
    hi += pad;
  }
  const xOf = (v) => PAD.left + ((v - lo) / (hi - lo)) * plotW;
  const maxCount = Math.max(1, ...bins.map((b) => b.count));
  const zeroX = xOf(0);
  const lineX = lineVal === null ? null : xOf(lineVal);
  const hoverBin = hover !== null && bins[hover] ? bins[hover] : null;
  const total = bins.reduce((acc, b) => acc + b.count, 0);

  return (
    <div data-testid="histogram">
      <div className="pf-hist-wrap">
        <svg
          viewBox={`0 0 ${W} ${H}`}
          className="pf-hist-svg"
          role="img"
          aria-label="期末盈亏分布图，左亏右赚"
        >
          {/* 网格线与纵轴刻度 */}
          {[0, 0.5, 1].map((t) => {
            const y = PAD.top + plotH - t * plotH;
            return (
              <g key={t}>
                <line
                  x1={PAD.left}
                  x2={PAD.left + plotW}
                  y1={y}
                  y2={y}
                  stroke="var(--line)"
                  strokeWidth="1"
                />
                <text x={PAD.left - 8} y={y + 4} textAnchor="end" fontSize="10" fill="var(--muted)">
                  {Math.round(maxCount * t)}
                </text>
              </g>
            );
          })}

          {/* 柱子 */}
          {bins.map((bin, i) => {
            let x0 = xOf(ratToNumber(bin.lo));
            let x1 = xOf(ratToNumber(bin.hi));
            if (hist.single) {
              const cx = xOf(ratToNumber(bin.lo));
              const half = Math.max(10, Math.min(28, plotW / 8));
              x0 = Math.max(PAD.left, Math.min(PAD.left + plotW - 2 * half, cx - half));
              x1 = x0 + 2 * half;
            }
            const barW = Math.max(1.5, x1 - x0 - 1);
            const barH = bin.count === 0 ? 0 : Math.max(1.5, (bin.count / maxCount) * plotH);
            const isLoss = ratToNumber(bin.hi) <= 0;
            const isProfit = ratToNumber(bin.lo) >= 0;
            const fill = isLoss ? "var(--danger)" : isProfit ? "var(--accent)" : "var(--warn)";
            const rangeText = hist.single
              ? `盈亏 ${formatMoneyRat(bin.lo)}`
              : `${formatMoneyRat(bin.lo)} ～ ${formatMoneyRat(bin.hi)}`;
            return (
              <rect
                key={i}
                x={x0}
                y={baselineY - barH}
                width={barW}
                height={barH}
                fill={fill}
                opacity={hover === i ? 1 : 0.86}
                onMouseEnter={() => setHover(i)}
                onMouseLeave={() => setHover(null)}
                onClick={() => setHover(i)}
                style={{ cursor: "pointer" }}
              >
                <title>{`${rangeText}：${bin.count} 次，占 ${formatPercentRat(bin.ratio)}`}</title>
              </rect>
            );
          })}

          {/* 零线 */}
          <line
            x1={zeroX}
            x2={zeroX}
            y1={PAD.top - 4}
            y2={baselineY}
            stroke="var(--muted)"
            strokeWidth="1.2"
            strokeDasharray="4 4"
          />
          <text x={zeroX} y={baselineY + 16} textAnchor="middle" fontSize="11" fill="var(--ink)">
            0 元
          </text>

          {/* 用户选择的亏损线 */}
          {lineX !== null && thresholdRat && (
            <g>
              <line
                x1={lineX}
                x2={lineX}
                y1={PAD.top - 4}
                y2={baselineY}
                stroke="var(--danger)"
                strokeWidth="1.4"
                strokeDasharray="5 3"
              />
              <text
                x={lineX}
                y={PAD.top - 10}
                fontSize="11"
                fontWeight="600"
                fill="var(--danger)"
                textAnchor={lineX > PAD.left + plotW * 0.68 ? "end" : "start"}
              >
                你在意的亏损线 {formatMoneyRat(thresholdRat)}
              </text>
            </g>
          )}

          {/* 坐标轴 */}
          <line
            x1={PAD.left}
            x2={PAD.left + plotW}
            y1={baselineY}
            y2={baselineY}
            stroke="var(--line-strong)"
            strokeWidth="1"
          />
          <text x={PAD.left} y={H - 10} fontSize="11" fill="var(--muted)">
            亏损 ←
          </text>
          <text x={PAD.left + plotW} y={H - 10} fontSize="11" fill="var(--muted)" textAnchor="end">
            → 赚钱
          </text>
        </svg>
        {hoverBin && (
          <div className="pf-hist-tip" data-testid="histogram-tip">
            <strong>
              {hist.single
                ? `盈亏 ${formatMoneyRat(hoverBin.lo)}`
                : `${formatMoneyRat(hoverBin.lo)} ～ ${formatMoneyRat(hoverBin.hi)}`}
            </strong>
            <div>
              {hoverBin.count} 次 · 占 {formatPercentRat(hoverBin.ratio)}
            </div>
          </div>
        )}
      </div>
      <p className="muted small pf-hist-caption">
        横轴是期末盈亏金额（左边亏、右边赚），纵轴是历史上出现过的次数。把鼠标移到柱子上，可以看金额区间、次数和占比。
      </p>
      <div className="pf-table-scroll">
        <table className="data" data-testid="histogram-table">
          <thead>
            <tr>
              <th>期末盈亏区间</th>
              <th>历史窗口数</th>
              <th>占比</th>
            </tr>
          </thead>
          <tbody>
            {bins.map((bin, i) => (
              <tr key={i}>
                <td>
                  {hist.single
                    ? `盈亏 ${formatMoneyRat(bin.lo)}`
                    : `${formatMoneyRat(bin.lo)} ～ ${formatMoneyRat(bin.hi)}`}
                </td>
                <td>{bin.count}</td>
                <td>{formatPercentRat(bin.ratio)}</td>
              </tr>
            ))}
            <tr>
              <th>合计</th>
              <th>{total}</th>
              <th>100.00%</th>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  );
}
