"use client";

import { useState } from "react";
import {
  buildPlansForAccount,
  formatMoneyRat,
  formatPercentPoints,
  formatPercentRat,
  formatYuanInt,
  isFundSymbol,
  lookThrough,
  rat,
  ratSub,
} from "../lib/portfolioMath";

const SOURCE_LABEL = {
  fixture: "演示披露（模拟数据，不是真实基金披露）",
  tencent: "公开披露",
};

function planLabel(amount, investYuan) {
  if (amount === 0) {
    return investYuan === 0 ? "不买（当前方案）" : "不买";
  }
  if (amount === investYuan) return "买全部（当前方案）";
  return "买一半";
}

function signedPp(diffRatio) {
  const s = diffRatio.num > 0n ? 1 : diffRatio.num < 0n ? -1 : 0;
  if (s === 0) return "不变";
  const abs = s > 0 ? diffRatio : rat(-diffRatio.num, diffRatio.den);
  return `${s > 0 ? "高" : "低"} ${formatPercentPoints(abs)} 个百分点`;
}

export default function PortfolioOverlap({
  symbols,
  valuesPre,
  candidateIndex,
  candidateSymbol,
  candidateName,
  cashYuan,
  investYuan,
  totalYuan,
  names,
  disclosures,
  disclosureStatus,
  disclosureError,
  disclosureKey,
  onRetry,
}) {
  const [detail, setDetail] = useState(null);

  const plans = buildPlansForAccount({
    valuesPre,
    candidateIndex,
    cashYuan,
    investYuan,
  });
  const disclosureData = disclosures || {
    funds: {},
    industry_map: {},
    industry_effective_date: null,
    source: null,
  };
  const fallbackNames = {
    ...(names || {}),
    [candidateSymbol]: candidateName,
  };

  const looks = [];
  for (const plan of plans) {
    try {
      looks.push(
        lookThrough({
          plan,
          symbols,
          disclosures: disclosureData,
          fallbackNames,
        })
      );
    } catch (err) {
      looks.push({ error: err.message, plan });
    }
  }
  const failed = looks.find((l) => l.error);
  if (failed) {
    return (
      <div className="alert error" role="alert">
        <strong>基金穿透校验没有通过，先不展示结果</strong>
        <div style={{ marginTop: 4 }}>{failed.error}</div>
      </div>
    );
  }

  const current = looks[looks.length - 1];
  const baseline = looks[0];
  const candidateKey = candidateSymbol;
  const candidateIsFund = isFundSymbol(candidateKey, disclosureData);
  const showStockTable = !candidateIsFund;
  const hasFunds = current.fundDetails.length > 0;
  const stockCurrent = current.byStock[candidateKey];
  const stockBaseline = baseline.byStock[candidateKey];

  function indirectCell(look, stockKey) {
    const stock = look.byStock[stockKey];
    const indirectUnits = stock?.indirectUnits || 0n;
    if (indirectUnits > 0n) {
      return {
        kind: "amount",
        units: indirectUnits,
        look,
        text: formatMoneyRat(look.toYuan(indirectUnits)),
      };
    }
    const hasFund = look.fundDetails.length > 0;
    if (!hasFund) return { kind: "zero", text: "¥0.00" };
    if (look.unknownDisclosureUnits > 0n) {
      return { kind: "unknown", text: "间接持仓未知" };
    }
    return { kind: "zero", text: "已识别 ¥0.00" };
  }

  const currentStockPct = stockCurrent ? stockCurrent.weight : rat(0, 1);
  const baselineStockPct = stockBaseline ? stockBaseline.weight : rat(0, 1);
  const currentIndustry = stockCurrent?.industry || null;
  const currentIndustryRow = currentIndustry
    ? current.byIndustry.find((row) => row.industry === currentIndustry)
    : null;
  const baselineIndustryRow = currentIndustry
    ? baseline.byIndustry.find((row) => row.industry === currentIndustry)
    : null;
  const candIndustryLabel = currentIndustry || "行业未知";

  let summaryText = "";
  if (candidateIsFund) {
    summaryText = `这次买入的是一只基金，已按同一穿透方法处理它的新增市值；下面直接展示整个账户的敞口，不单独展示某只股票的专属提示。`;
    if (current.unknownFundUnits > 0n) {
      summaryText += `基金还有 ${formatMoneyRat(current.toYuan(current.unknownFundUnits))} 未识别，实际构成可能已变化。`;
    }
  } else if (investYuan > 0) {
    summaryText = `买入 ${formatYuanInt(current.amountYuan)} 元后，按可用披露估算，你对 ${candidateName} 的已识别持仓从 ${formatPercentRat(baselineStockPct)} 升至 ${formatPercentRat(currentStockPct)}。`;
    if (current.unknownFundUnits > 0n) {
      summaryText += `基金还有 ${formatMoneyRat(current.toYuan(current.unknownFundUnits))} 未识别，实际构成可能已变化。`;
    }
    if (current.unknownDisclosureUnits > 0n) {
      summaryText += `当前基金披露暂不可用，间接持仓未知，仅展示已确认的直接金额。`;
    }
  } else {
    summaryText = `当前是不买方案：按可用披露估算，你对 ${candidateName} 的已识别持仓为 ${formatPercentRat(currentStockPct)}。`;
    if (current.unknownFundUnits > 0n) {
      summaryText += `基金还有 ${formatMoneyRat(current.toYuan(current.unknownFundUnits))} 未识别，实际构成可能已变化。`;
    }
    if (current.unknownDisclosureUnits > 0n) {
      summaryText += `当前基金披露暂不可用，间接持仓未知，仅展示已确认的直接金额。`;
    }
  }

  let diffText = "";
  if (investYuan > 0 && !candidateIsFund) {
    const stockDiff = ratSub(currentStockPct, baselineStockPct);
    const cashDiff = ratSub(current.cashWeight, baseline.cashWeight);
    const indDiff =
      currentIndustryRow && baselineIndustryRow
        ? ratSub(currentIndustryRow.weight, baselineIndustryRow.weight)
        : null;
    diffText = `当前方案与不买相比：${candidateName} 合计占比${signedPp(stockDiff)}，${candIndustryLabel}合计占比${indDiff ? signedPp(indDiff) : "不变"}，账户现金${signedPp(cashDiff)}。`;
  }

  // 整个账户的行业行：取所有方案里出现过的行业，按当前方案金额从大到小排
  const industryNames = [];
  const industrySeen = new Set();
  for (const look of [current, ...looks]) {
    for (const row of look.byIndustry) {
      if (!industrySeen.has(row.industry)) {
        industrySeen.add(row.industry);
        industryNames.push(row.industry);
      }
    }
  }
  const industryDisplayNames =
    candidateIsFund || !currentIndustry
      ? industryNames
      : [
          ...industryNames.filter((x) => x === currentIndustry),
          ...industryNames.filter((x) => x !== currentIndustry),
        ];

  const showIndustryUnknown = looks.some((l) => l.industryUnknownUnits > 0n);
  const selectedLook = detail
    ? looks.find((l) => l.amountYuan === detail.planAmount)
    : null;
  const selectedContribs =
    detail && selectedLook
      ? selectedLook.indirectDetailsByStock[detail.stock] || []
      : [];
  const selectedStock = detail && selectedLook ? selectedLook.byStock[detail.stock] : null;

  function toggleDetail(planAmount, stockKey) {
    setDetail((prev) =>
      prev && prev.planAmount === planAmount && prev.stock === stockKey
        ? null
        : { planAmount, stock: stockKey }
    );
  }

  const disclosureUnavailable = disclosureStatus === "error";
  const disclosureLoading = disclosureStatus === "loading";

  return (
    <div className="card" data-testid="overlap-card">
      <div className="card-title">
        <h2>持仓重叠：你的钱实际投向哪里？</h2>
        <span className="pill neutral">
          {disclosureData.source
            ? SOURCE_LABEL[disclosureData.source] || disclosureData.source
            : "披露数据"}
        </span>
      </div>

      {disclosureUnavailable && (
        <div className="alert error" role="alert" data-testid="disclosure-error">
          <strong>基金披露暂时不可用，下面把基金部分按未识别处理</strong>
          <div style={{ marginTop: 4 }}>
            {disclosureError?.message || "披露服务没有返回结果"}
          </div>
          <div className="small" style={{ marginTop: 4 }}>
            直接持仓和历史风险比较仍然有效，基金金额没有凭空变成 0，而是单独列在「未识别」里。
          </div>
          <button
            type="button"
            className="btn small"
            style={{ marginTop: 8 }}
            onClick={onRetry}
            disabled={disclosureLoading}
          >
            {disclosureLoading ? "正在重试…" : "重试读取披露"}
          </button>
        </div>
      )}
      {disclosureLoading && !disclosures && (
        <div className="muted small" data-testid="disclosure-loading">
          正在读取基金披露…
        </div>
      )}
      {disclosureData.notice && (
        <div className="alert warn" data-testid="disclosure-notice">
          {disclosureData.notice}
        </div>
      )}

      <div className="pf-quote" data-testid="overlap-summary">
        {summaryText}
        {diffText && <div style={{ marginTop: 4 }}>{diffText}</div>}
      </div>

      {showStockTable && (
        <>
          <h3>这只股票：{candidateName}</h3>
          <div className="pf-table-scroll">
            <table className="data" data-testid="stock-exposure-table">
              <thead>
                <tr>
                  <th>你的钱实际投向哪里</th>
                  {looks.map((look) => (
                    <th key={look.amountYuan}>
                      {planLabel(look.amountYuan, investYuan)}
                      <div className="muted small mono">{formatYuanInt(look.amountYuan)} 元</div>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td>{candidateName} 的直接持仓</td>
                  {looks.map((look) => (
                    <td key={look.amountYuan}>
                      {formatMoneyRat(
                        look.toYuan(look.byStock[candidateKey]?.directUnits || 0n)
                      )}
                    </td>
                  ))}
                </tr>
                <tr>
                  <td data-testid="indirect-row-label">
                    通过基金间接持有的 {candidateName}
                  </td>
                  {looks.map((look) => {
                    const cell = indirectCell(look, candidateKey);
                    return (
                      <td key={look.amountYuan}>
                        {cell.kind === "amount" ? (
                          <button
                            type="button"
                            className="pf-link-btn"
                            onClick={() => toggleDetail(look.amountYuan, candidateKey)}
                            title="点击查看基金名称、市值、权重、报告期、公开日期和来源"
                          >
                            {cell.text}
                          </button>
                        ) : cell.kind === "unknown" ? (
                          <span className="pf-unknown" data-testid="indirect-unknown">
                            {cell.text}
                          </span>
                        ) : (
                          cell.text
                        )}
                      </td>
                    );
                  })}
                </tr>
                <tr>
                  <th>{candidateName} 合计持仓金额与占账户比例</th>
                  {looks.map((look) => {
                    const stock = look.byStock[candidateKey];
                    return (
                      <th key={look.amountYuan} data-testid="stock-total-cell">
                        {formatMoneyRat(look.toYuan(stock?.totalUnits || 0n))}
                        <div className="muted small" style={{ fontWeight: 500 }}>
                          {formatPercentRat(stock?.weight || rat(0, 1))}
                        </div>
                      </th>
                    );
                  })}
                </tr>
              </tbody>
            </table>
          </div>

          {detail && selectedLook && (
            <div className="pf-detail-box" data-testid="indirect-detail">
              <div className="row between" style={{ marginBottom: 6 }}>
                <strong>
                  间接持有 {selectedStock?.name || detail.stock} 的来源明细（
                  {planLabel(selectedLook.amountYuan, investYuan)}）
                </strong>
                <button
                  type="button"
                  className="btn small ghost"
                  onClick={() => setDetail(null)}
                >
                  收起
                </button>
              </div>
              {selectedContribs.length > 0 ? (
                <div className="pf-table-scroll">
                  <table className="data">
                    <thead>
                      <tr>
                        <th>基金名称</th>
                        <th>基金市值</th>
                        <th>{selectedStock?.name || detail.stock} 权重</th>
                        <th>识别金额</th>
                        <th>报告期</th>
                        <th>公开日期</th>
                        <th>来源</th>
                      </tr>
                    </thead>
                    <tbody>
                      {selectedContribs.map((c, idx) => (
                        <tr key={`${c.fund}-${idx}`}>
                          <td>
                            {c.fundName} <span className="mono muted small">{c.fund}</span>
                          </td>
                          <td>{formatMoneyRat(selectedLook.toYuan(c.fundValueUnits))}</td>
                          <td>{formatPercentRat(c.weight)}</td>
                          <td>{formatMoneyRat(selectedLook.toYuan(c.amountUnits))}</td>
                          <td className="mono">{c.reportEnd || "—"}</td>
                          <td className="mono">{c.publishedAt || "—"}</td>
                          <td className="small">{c.source || "—"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <div className="muted small">这道持仓没有可识别的基金披露来源。</div>
              )}
              {selectedContribs.some((c) => c.availabilityAssumption === "next_trading_day_open") && (
                <p className="muted small" style={{ margin: "6px 0 0" }}>
                  公开日期只有日期没有时分，按下一个交易日开盘后才可用处理（保守假设）。
                </p>
              )}
            </div>
          )}

          {current.unknownFundUnits > 0n && (
            <p className="muted small" style={{ margin: "8px 0 0" }} data-testid="unknown-stock-note">
              已识别金额只包含披露里能确认的部分：基金还有{" "}
              <strong>{formatMoneyRat(current.toYuan(current.unknownFundUnits))}</strong>{" "}
              未识别，未分摊给已知股票，也没有被当成持有零元。
            </p>
          )}
        </>
      )}

      <h3>整个账户：行业与未识别金额</h3>
      <div className="pf-table-scroll">
        <table className="data" data-testid="account-exposure-table">
          <thead>
            <tr>
              <th>整个账户的资金去向</th>
              {looks.map((look) => (
                <th key={look.amountYuan}>
                  {planLabel(look.amountYuan, investYuan)}
                  <div className="muted small mono">{formatYuanInt(look.amountYuan)} 元</div>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {industryDisplayNames.map((industryName) => {
              const label = candidateIsFund
                ? `${industryName}行业已识别比例`
                : `${industryName}行业已识别比例${
                    industryName === currentIndustry ? `（含 ${candidateName}）` : ""
                  }`;
              return (
                <tr key={industryName}>
                  <td>{label}</td>
                  {looks.map((look) => {
                    const row = look.byIndustry.find((x) => x.industry === industryName);
                    return (
                      <td key={look.amountYuan}>
                        {formatPercentRat(row ? row.weight : rat(0, 1))}
                      </td>
                    );
                  })}
                </tr>
              );
            })}
            {showIndustryUnknown && (
              <tr>
                <td>行业未知（无法对应行业分类的股票）</td>
                {looks.map((look) => (
                  <td key={look.amountYuan}>
                    {formatPercentRat(look.industryUnknownWeight)}
                  </td>
                ))}
              </tr>
            )}
            <tr>
              <td>基金未披露或暂无法识别</td>
              {looks.map((look) => (
                <td key={look.amountYuan} data-testid="unknown-fund-ratio">
                  {formatPercentRat(look.unknownFundWeight)}
                </td>
              ))}
            </tr>
            <tr>
              <td>账户现金</td>
              {looks.map((look) => (
                <td key={look.amountYuan}>{formatPercentRat(look.cashWeight)}</td>
              ))}
            </tr>
          </tbody>
        </table>
      </div>

      <p className="muted small" style={{ margin: "8px 0 0" }}>
        {showStockTable
          ? `前几行解释 ${candidateName}，后几行解释整个账户，两组不能相加。`
          : "上面按整个账户列示行业与未识别金额。"}
        基金内部未确认的现金保留在「基金未披露或暂无法识别」里，不算账户可用现金。
      </p>

      <div className="pf-coverage-row" data-testid="coverage-row">
        <span>
          基金可识别比例：
          {current.fundCoverage
            ? formatPercentRat(current.fundCoverage)
            : "不适用（本账户没有基金持仓）"}
        </span>
        <span>
          已确认股票占账户：{formatPercentRat(current.stockCoverage)}
        </span>
        <span>基金未识别：{formatPercentRat(current.unknownFundWeight)}</span>
        <span>现金：{formatPercentRat(current.cashWeight)}</span>
        {disclosureData.industry_effective_date && (
          <span>行业映射截止日：{disclosureData.industry_effective_date}</span>
        )}
      </div>

      {current.fundDetails.some((d) => d.status !== "ok") && (
        <p className="muted small" style={{ margin: "6px 0 0" }}>
          暂无法识别的原因：
          {current.fundDetails
            .filter((d) => d.status !== "ok")
            .map((d) => `${d.fundName}（${d.fund}）：${d.reason}`)
            .join("；")}
        </p>
      )}
      {current.warnings.length > 0 && (
        <p className="muted small" style={{ margin: "4px 0 0" }}>
          {current.warnings.join("；")}
        </p>
      )}
    </div>
  );
}
