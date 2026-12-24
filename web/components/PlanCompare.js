"use client";

import { useState } from "react";
import {
  buildPlansForAccount,
  comparePlanEvaluations,
  evaluatePlan,
  formatMoneyNumber,
  formatMoneyRat,
  formatYuanInt,
  parseYuanInt,
  rat,
  ratSub,
} from "../lib/portfolioMath";

const GAMMAS = [
  { value: 1, label: "较低，γ = 1" },
  { value: 3, label: "中等，γ = 3" },
  { value: 6, label: "较高，γ = 6" },
];

const STATUS_META = {
  unset: { label: "未检查", cls: "neutral" },
  within: { label: "预算内", cls: "ok" },
  reached: { label: "刚好达到", cls: "warn" },
  over: { label: "超预算", cls: "bad" },
};

function planLabel(amount, investYuan) {
  if (amount === 0) return investYuan === 0 ? "不买（当前方案）" : "不买";
  if (amount === investYuan) return "买全部（当前方案）";
  return "买一半";
}

export default function PlanCompare({
  prepared,
  valuesPre,
  candidateIndex,
  cashYuan,
  investYuan,
  totalYuan,
  horizonDays,
}) {
  const [budgetText, setBudgetText] = useState("");
  const [gamma, setGamma] = useState(null);

  const plans = buildPlansForAccount({
    valuesPre,
    candidateIndex,
    cashYuan,
    investYuan,
  });

  let evals;
  try {
    evals = plans.map((plan) => evaluatePlan(prepared, plan));
  } catch (err) {
    return (
      <div className="alert error" role="alert">
        <strong>方案校验没有通过，先不展示结果</strong>
        <div style={{ marginTop: 4 }}>{err.message}</div>
      </div>
    );
  }

  const rawBudget = budgetText.trim();
  let budgetYuan = null;
  let budgetError = null;
  if (rawBudget !== "") {
    const parsed = parseYuanInt(rawBudget, { allowZero: true });
    if (parsed === null) {
      budgetError = "损失预算要填整数金额（元）";
    } else if (parsed > totalYuan) {
      budgetError = `损失预算不能超过账户总资产 ¥${formatYuanInt(totalYuan)}`;
    } else {
      budgetYuan = parsed;
    }
  }
  const budgetValid = budgetError === null;

  const labels = plans.map((p) => planLabel(p.amountYuan, investYuan));
  const comparison = comparePlanEvaluations(evals, {
    budgetYuan: budgetValid ? budgetYuan : null,
    gamma,
  });

  const budgetRat = budgetYuan === null ? null : rat(BigInt(budgetYuan), 1n);

  function statusText(i) {
    const st = comparison.statusByPlan[i];
    if (st === "unset") return "未检查";
    if (st === "reached") return "刚好达到";
    if (st === "within") {
      return `剩 ${formatMoneyRat(ratSub(budgetRat, evals[i].es))}`;
    }
    return `超 ${formatMoneyRat(ratSub(evals[i].es, budgetRat))}`;
  }

  function ceAt(i, g) {
    const ce = evals[i].ceByGamma[g];
    return ce === null || ce === undefined ? "不适用" : formatMoneyNumber(ce);
  }

  function buildSummary() {
    if (!budgetValid) return "请先把账户损失预算改成 0 到总资产之间的整数，或者留空表示不检查。";
    if (!comparison.budgetProvided) {
      return gamma === null
        ? "还没填损失预算、也没选风险偏好：下面只并排展示三个方案，不做预算检查，也不标优选。"
        : "还没填损失预算：下面只并排展示三个方案，不做预算检查，也不标优选。";
    }
    const budgetLabel = `¥${formatYuanInt(budgetYuan)}`;
    if (gamma === null) {
      let text = `已填损失预算 ${budgetLabel}，但还没选风险偏好，暂不判断哪档更合适。`;
      if (comparison.feasibleIndices.length === 0) {
        const over0 = ratSub(evals[0].es, budgetRat);
        text += `连「不买」也超标：最差 5% 平均亏 ${formatMoneyRat(evals[0].es)}，超出 ${formatMoneyRat(over0)}。`;
      } else if (comparison.feasibleIndices.length === 1) {
        const idx = comparison.feasibleIndices[0];
        text += `按这个预算，只有「${labels[idx]}」满足。`;
      }
      return text;
    }
    if (comparison.reason === "no_feasible") {
      const over0 = ratSub(evals[0].es, budgetRat);
      return `没有方案满足预算：连「不买」的最差 5% 平均损失也有 ${formatMoneyRat(evals[0].es)}，超出预算 ${formatMoneyRat(over0)}。`;
    }
    if (comparison.reason === "single_feasible") {
      const idx = comparison.leaders[0];
      const st = comparison.statusByPlan[idx];
      const remainText =
        st === "reached"
          ? "刚好卡在预算上"
          : `预算还剩 ${formatMoneyRat(ratSub(budgetRat, evals[idx].es))}`;
      return `只有「${labels[idx]}」（投入 ¥${formatYuanInt(plans[idx].amountYuan)}）在预算内：最差 5% 平均亏 ${formatMoneyRat(evals[idx].es)}，${remainText}。`;
    }
    if (comparison.reason === "incomplete_ce") {
      return `预算内有 ${comparison.feasibleIndices.length} 个方案，但有的方案在部分历史情景下期末财富不为正，算不出等价财富，暂不标优选。`;
    }
    if (comparison.reason !== "highest_ce") {
      return "暂时无法比较这些方案。";
    }

    const leaders = comparison.leaders;
    const leaderIdx = leaders[0];
    const leaderCe = evals[leaderIdx].ceByGamma[gamma];
    const feasibleCount = comparison.feasibleIndices.length;
    const parts = [];
    if (leaders.length > 1) {
      parts.push(
        `在 ${feasibleCount} 个预算内方案里，${leaders.map((i) => `「${labels[i]}」`).join("、")} 的等价财富并列最高（约 ${formatMoneyNumber(leaderCe)} 元）。`
      );
    } else if (leaderIdx === 0) {
      parts.push(
        `在 ${feasibleCount} 个预算内方案里，「不买」的等价财富最高（约 ${formatMoneyNumber(leaderCe)} 元），买入没有带来更高的等价财富。`
      );
    } else if (comparison.feasibleIndices.includes(0)) {
      const diff = leaderCe - evals[0].ceByGamma[gamma];
      parts.push(
        `在 ${feasibleCount} 个预算内方案里，「${labels[leaderIdx]}」的等价财富比「不买」高 ${formatMoneyNumber(diff).replace("¥", "")} 元。`
      );
    } else {
      const over0 = ratSub(evals[0].es, budgetRat);
      parts.push(
        `在 ${feasibleCount} 个预算内方案里，「${labels[leaderIdx]}」的等价财富最高（约 ${formatMoneyNumber(leaderCe)} 元）；「不买」超出预算 ${formatMoneyRat(over0)}。`
      );
    }

    // 超预算但等价财富更高的方案，单独说明取舍
    const overPlans = plans
      .map((plan, i) => ({ plan, i }))
      .filter(
        ({ i }) =>
          comparison.statusByPlan[i] === "over" &&
          evals[i].ceByGamma[gamma] !== null &&
          evals[i].ceByGamma[gamma] !== undefined
      )
      .sort((a, b) => evals[b.i].ceByGamma[gamma] - evals[a.i].ceByGamma[gamma]);
    if (overPlans.length > 0) {
      const bestOver = overPlans[0];
      if (evals[bestOver.i].ceByGamma[gamma] > leaderCe) {
        const overAmt = ratSub(evals[bestOver.i].es, budgetRat);
        parts.push(
          `「${labels[bestOver.i]}」的等价财富更高（约 ${formatMoneyNumber(evals[bestOver.i].ceByGamma[gamma])} 元），但最差 5% 平均损失超出预算 ${formatMoneyRat(overAmt)} 元。`
        );
      }
    }
    return parts.join(" ");
  }

  const ceExplainerIdx = comparison.leaders.length
    ? comparison.leaders[0]
    : plans.length > 1
      ? plans.length - 1
      : 0;
  const ceExplainerValue =
    gamma !== null ? evals[ceExplainerIdx].ceByGamma[gamma] : null;

  return (
    <div className="card" data-testid="plan-compare-card">
      <div className="card-title">
        <h2>方案比较：不买、买一半还是买全部？</h2>
        <span className="pill neutral">
          持有 {horizonDays} 个交易日 · 当前计划金额 ¥{formatYuanInt(investYuan)}
        </span>
      </div>
      <p className="muted small" style={{ marginTop: 0, marginBottom: 16 }}>
        「买一半」按上面计划金额的一半算；三种方案总资产相同，买入都从现金里扣。预算按最差 5% 时段的平均损失检查。
      </p>

      <div className="pf-grid" style={{ gridTemplateColumns: "repeat(2, minmax(0, 1fr))" }}>
        <label className="field">
          整个账户的损失预算（元，可留空）
          <input
            type="text"
            inputMode="numeric"
            autoComplete="off"
            placeholder="例如 13000；留空表示不检查"
            value={budgetText}
            onChange={(e) => setBudgetText(e.target.value)}
            aria-label="整个账户的损失预算"
            data-testid="budget-input"
          />
          <span className="pf-hint">
            遇到历史最差 5% 时段，希望整个账户平均最多亏多少？留空 = 不检查；填 0 = 一分钱也不想亏。
          </span>
          {budgetError && (
            <span className="pf-field-error" data-testid="budget-error">
              {budgetError}
            </span>
          )}
        </label>
        <div className="field">
          风险偏好（可选）
          <div className="pf-choice-row" data-testid="gamma-options">
            <button
              type="button"
              className={`pf-choice ${gamma === null ? "active" : ""}`}
              onClick={() => setGamma(null)}
            >
              未选择（看三档）
            </button>
            {GAMMAS.map((g) => (
              <button
                key={g.value}
                type="button"
                className={`pf-choice ${gamma === g.value ? "active" : ""}`}
                onClick={() => setGamma(g.value)}
              >
                {g.label}
              </button>
            ))}
          </div>
          <span className="pf-hint">
            三档 γ = 1 / 3 / 6 是演示参数；切换只改变「等价财富」，不影响历史损失和预算判断。
          </span>
        </div>
      </div>

      {!budgetValid ? (
        <div className="alert error" role="alert" style={{ marginTop: 12 }}>
          请先把账户损失预算改成 0 到 ¥{formatYuanInt(totalYuan)} 之间的整数，或者留空表示不检查。
        </div>
      ) : (
        <>
          <div className="pf-quote" data-testid="plan-summary">
            {buildSummary()}
          </div>

          <div className="pf-table-scroll">
            <table className="data" data-testid="plan-table">
              <thead>
                <tr>
                  <th>{horizonDays} 日方案</th>
                  {plans.map((plan, i) => {
                    const st = comparison.statusByPlan[i];
                    const meta = STATUS_META[st];
                    const isLeader = comparison.leaders.includes(i);
                    return (
                      <th key={plan.amountYuan} data-testid={`plan-col-${i}`}>
                        <div>{labels[i]}</div>
                        <div className="muted small mono">
                          投入 ¥{formatYuanInt(plan.amountYuan)}
                        </div>
                        <div style={{ marginTop: 6 }}>
                          <span className={`pill ${meta.cls}`}>{meta.label}</span>
                        </div>
                        {isLeader && (
                          <div className="pf-leader-badge" data-testid="leader-badge">
                            {comparison.reason === "single_feasible"
                              ? "唯一满足预算的金额"
                              : `本次比较中预算内等价财富最高${
                                  comparison.leaders.length > 1 ? "（并列）" : ""
                                }`}
                          </div>
                        )}
                      </th>
                    );
                  })}
                </tr>
              </thead>
              <tbody>
                <tr>
                  <th>剩余现金</th>
                  {evals.map((ev) => (
                    <td key={ev.amountYuan}>{formatMoneyRat(rat(BigInt(ev.cashYuan), 1n))}</td>
                  ))}
                </tr>
                <tr>
                  <th>历史平均期末账户金额</th>
                  {evals.map((ev) => (
                    <td key={ev.amountYuan} data-testid="mean-wealth">
                      {formatMoneyRat(ev.meanWealth)}
                    </td>
                  ))}
                </tr>
                <tr>
                  <th>最差 5% 时段平均损失</th>
                  {evals.map((ev) => (
                    <td key={ev.amountYuan} data-testid="plan-es95">
                      {formatMoneyRat(ev.es)}
                    </td>
                  ))}
                </tr>
                <tr>
                  <th>预算余量</th>
                  {evals.map((ev, i) => (
                    <td key={ev.amountYuan} data-testid={`budget-status-${i}`}>
                      {statusText(i)}
                    </td>
                  ))}
                </tr>
                <tr>
                  <th>确定性等价财富</th>
                  {evals.map((ev, i) => (
                    <td key={ev.amountYuan} data-testid={`ce-cell-${i}`}>
                      {gamma === null ? (
                        <span className="muted">未选择（见下方三档）</span>
                      ) : !ev.ceAvailable || ev.ceByGamma[gamma] === null ? (
                        <span className="pf-loss">不适用</span>
                      ) : (
                        <strong>{formatMoneyNumber(ev.ceByGamma[gamma])}</strong>
                      )}
                    </td>
                  ))}
                </tr>
              </tbody>
            </table>
          </div>

          {evals.some((ev) => !ev.ceAvailable) && (
            <div className="alert warn" data-testid="ce-unavailable-note" style={{ marginTop: 12 }}>
              这些方案在部分历史情景下期末财富不为正，算不出确定性等价财富（历史损失仍照常列出）：
              {evals
                .map((ev, i) => (!ev.ceAvailable ? `「${labels[i]}」` : null))
                .filter(Boolean)
                .join("、")}
              。
            </div>
          )}

          <h3 style={{ marginTop: 22 }}>换一种风险偏好：三档对照</h3>
          <div className="pf-table-scroll">
            <table className="data" data-testid="tier-table">
              <thead>
                <tr>
                  <th>风险偏好</th>
                  {labels.map((label, idx) => (
                    <th key={idx}>{label}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {GAMMAS.map((g) => (
                  <tr
                    key={g.value}
                    className={gamma === g.value ? "pf-row-active" : ""}
                  >
                    <th>{g.label}</th>
                    {evals.map((ev, idx) => (
                      <td key={ev.amountYuan}>{ceAt(idx, g.value)}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="pf-explain-box" data-testid="ce-explainer">
            <div className="pf-explain-title">「确定性等价财富」怎么理解？</div>
            {gamma !== null && ceExplainerValue !== null ? (
              <p>
                它把「有赚有亏的结果」折算成一个确定的金额：按你选的 γ = {gamma}，「
                {labels[ceExplainerIdx]}」这组结果对你的吸引力，相当于期末确定拿到约{" "}
                <strong>{formatMoneyNumber(ceExplainerValue)}</strong>
                （已包含原来的 {formatMoneyRat(rat(BigInt(totalYuan), 1n))} 总资产）。数字不会兑现，也不是收益承诺。
              </p>
            ) : (
              <p>
                它把「有赚有亏的结果」折算成一个确定的金额，方便横向比较方案。先选一档风险偏好来看对应数值；未选时三档并列，不替你定性。数字不会兑现，也不是收益承诺。
              </p>
            )}
            <details className="pf-details" style={{ marginTop: 10 }}>
              <summary>口径与演示参数说明</summary>
              <p>
                γ = 1 / 3 / 6 是演示参数，没有经过问卷测评，也不替代正式的风险承受能力评估。
                只代表这个账户在这组历史情景下的试算，没考虑账户外财富、收入和负债；历史窗口有重叠，不是独立预测。
              </p>
            </details>
          </div>
        </>
      )}
    </div>
  );
}
