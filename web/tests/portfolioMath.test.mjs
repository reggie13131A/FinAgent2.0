import test from "node:test";
import assert from "node:assert/strict";
import {
  buildPlansForAccount,
  canonicalSymbol,
  ceFromWealthInts,
  comparePlanEvaluations,
  formatMoneyRat,
  isValidSymbol,
  lookThrough,
  parseYuanInt,
  positionLimit,
  rat,
  ratToCents,
} from "../lib/portfolioMath.js";

test("金额只接受安全整数，零元由调用方显式允许", () => {
  assert.equal(parseYuanInt("10000"), 10000);
  assert.equal(parseYuanInt("0"), null);
  assert.equal(parseYuanInt("0", { allowZero: true }), 0);
  assert.equal(parseYuanInt("10.01"), null);
  assert.equal(parseYuanInt("-1"), null);
});

test("真实 A 股与基金代码不会被误拒", () => {
  for (const symbol of ["600176", "000001", "300750", "688981", "510300", "159915", "DEMO:甲", "DEMO02"]) {
    assert.equal(isValidSymbol(symbol), true, symbol);
  }
  assert.equal(canonicalSymbol("sh600176"), "600176");
  assert.equal(isValidSymbol("abc"), false);
});

test("有理数采用四舍五入到分，不经过浮点累计", () => {
  assert.equal(ratToCents(rat(1n, 8n)), 13n);
  assert.equal(ratToCents(rat(-1n, 8n)), -13n);
  assert.equal(formatMoneyRat(rat(1000n, 1n)), "¥1,000.00");
});

test("参考上限同时受现金与亏损预算约束", () => {
  assert.deepEqual(positionLimit(10000, 1000, rat(1n, 10n)), {
    disabled: false,
    limitYuan: 10000,
    binding: "cash",
  });
  assert.deepEqual(positionLimit(50000, 1000, rat(1n, 10n)), {
    disabled: false,
    limitYuan: 10000,
    binding: "risk_budget",
  });
});

test("历史尾部没有亏损时不生成伪上限", () => {
  const result = positionLimit(10000, 1000, rat(0n, 1n));
  assert.equal(result.disabled, true);
  assert.equal(result.limitYuan, null);
  assert.match(result.reason, /无法给出/);
});

test("方案比较固定为不买、半仓、全仓，买入不消灭现金", () => {
  const plans = buildPlansForAccount({ valuesPre: [2000], candidateIndex: 0, cashYuan: 8000, investYuan: 4000 });
  assert.deepEqual(plans.map((p) => p.amountYuan), [0, 2000, 4000]);
  assert.deepEqual(plans.map((p) => p.cashYuan), [8000, 6000, 4000]);
  assert.ok(plans.every((p) => p.totalYuan === 10000));
  assert.equal(buildPlansForAccount({ valuesPre: [0], candidateIndex: 0, cashYuan: 1000, investYuan: 0 }).length, 1);
});

test("直接持仓与基金穿透合并，未知部分不强行归因", () => {
  const result = lookThrough({
    plan: { amountYuan: 3000, values: [2000, 3000], cashYuan: 5000, totalYuan: 10000 },
    symbols: ["600176", "510300"],
    disclosures: {
      funds: {
        510300: {
          status: "ok",
          fund_name: "演示 ETF",
          items: [
            { symbol: "600176", name: "中国巨石", weight: "0.5" },
            { symbol: "000001", name: "平安银行", weight: "0.25" },
          ],
        },
      },
      industry_map: { 600176: "建筑材料", "000001": "银行" },
    },
    fallbackNames: { 600176: "中国巨石", "000001": "平安银行" },
  });
  assert.equal(formatMoneyRat(result.toYuan(result.byStock["600176"].totalUnits)), "¥3,500.00");
  assert.equal(formatMoneyRat(result.toYuan(result.byStock["000001"].totalUnits)), "¥750.00");
  assert.equal(formatMoneyRat(result.toYuan(result.unknownFundUnits)), "¥750.00");
  assert.equal(formatMoneyRat(result.toYuan(result.cashUnits)), "¥5,000.00");
});

test("基金没有可用披露时全部间接持仓保持未知", () => {
  const result = lookThrough({
    plan: { amountYuan: 0, values: [4000], cashYuan: 6000, totalYuan: 10000 },
    symbols: ["510300"],
    disclosures: { funds: { 510300: { status: "error", reason: "暂无披露" } }, industry_map: {} },
  });
  assert.equal(result.toYuan(result.unknownFundUnits).num, 4000n);
  assert.equal(result.fundCoverage.num, 0n);
  assert.match(result.warnings[0], /间接持仓未知/);
});

test("确定性等价财富不退化为期望值", () => {
  assert.equal(ceFromWealthInts([150000n, 150000n], 150000, 1n, 1), 150000);
  const ce = ceFromWealthInts([100000n, 200000n], 150000, 1n, 1);
  assert.ok(Math.abs(ce - 141421.356237) < 0.001);
  assert.ok(ce < 150000);
});

test("方案只在预算内、效用已知且最高时并列领先", () => {
  const evaluations = [
    { es: rat(500n), ceByGamma: { 1: 100 } },
    { es: rat(1000n), ceByGamma: { 1: 100 } },
    { es: rat(1001n), ceByGamma: { 1: 200 } },
  ];
  const result = comparePlanEvaluations(evaluations, { budgetYuan: 1000, gamma: 1 });
  assert.deepEqual(result.statusByPlan, ["within", "reached", "over"]);
  assert.deepEqual(result.feasibleIndices, [0, 1]);
  assert.deepEqual(result.leaders, [0, 1]);
  assert.equal(result.reason, "highest_ce");
});

test("未选择预算或风险偏好时不给出误导性排序", () => {
  const evaluations = [{ es: rat(500n), ceByGamma: { 1: 100 } }];
  assert.equal(comparePlanEvaluations(evaluations, {}).reason, "no_budget");
  assert.equal(comparePlanEvaluations(evaluations, { budgetYuan: 1000 }).reason, "no_gamma");
});
