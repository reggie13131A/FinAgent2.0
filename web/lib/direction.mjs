export function directionDisplay(market) {
  const d = market?.direction_10d;
  if (market?.status !== "ok" || !d || d.as_of !== market.actual_as_of ||
      ![d.probability, d.base_rate].every(x => Number.isFinite(x) && x >= 0 && x <= 1)) return null;
  const pct = x => (x * 100).toFixed(2) + "%";
  const delta = Math.round((d.probability - d.base_rate) * 10000) / 100;
  const up = pct(d.probability);
  return { up, other: pct(1 - d.probability), baseline: pct(d.base_rate),
    gap: (delta > 0 ? "+" : "") + delta.toFixed(2) + " 个百分点",
    label: up === "50.00%" ? "方向均衡" : d.probability > 0.5 ? "偏涨" : "偏弱" };
}
