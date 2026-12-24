"use client";

import { useEffect, useState } from "react";
import { api } from "../lib/api";

export function WizardSteps({ steps, current, onSelect }) {
  return (
    <div className="wizard">
      {steps.map((s, i) => {
        const idx = i + 1;
        const state = idx < current ? "done" : idx === current ? "active" : "";
        return (
          <button
            key={s.id}
            type="button"
            className={`wizard-step ${state}`}
            onClick={() => onSelect && idx < current && onSelect(idx)}
            disabled={!onSelect || idx >= current}
            title={`${idx}. ${s.title}`}
          >
            <span className="wizard-num">{idx < current ? "✓" : idx}</span>
            <span className="wizard-text">
              <span className="wizard-title">{s.title}</span>
              <span className="wizard-sub">{s.sub}</span>
            </span>
          </button>
        );
      })}
    </div>
  );
}

export function StatusPill({ status, children }) {
  const map = {
    succeeded: ["ok", "已完成"],
    complete: ["ok", "研究完整"],
    passed: ["ok", "检查通过"],
    failed: ["bad", "失败"],
    partial: ["warn", "部分结论"],
    insufficient: ["bad", "资料不足"],
    not_run: ["neutral", "审计未运行"],
    blocked: ["bad", "正式交付被阻断"],
    queued: ["neutral", "排队中"],
    running: ["info", "进行中"],
  };
  const [cls, label] = map[status] || ["neutral", status];
  return <span className={`pill ${cls}`}>{children || label}</span>;
}

export function ResearchStatusPill({ status }) {
  const map = {
    complete: ["ok", "研究完整"],
    partial: ["warn", "部分结论"],
    insufficient: ["bad", "资料不足"],
  };
  const [cls, label] = map[status] || ["neutral", status];
  return <span className={`pill ${cls}`}>{label}</span>;
}

export function BlockCard({ block, onRef, variant }) {
  const evidenceRefs = (block.refs || []).filter((r) => r.kind === "evidence");
  const otherRefs = (block.refs || []).filter((r) => r.kind !== "evidence");
  const isAnswer = block.kind === "answer";
  if (isAnswer) {
    return (
      <div className="card">
        <div className="answer-block">
          <div className="label">结论 · {block.title || "回答原问题"}</div>
          <div className="block-text">{block.text}</div>
          <div className="chips">
            {(block.refs || []).map((r, i) => (
              <RefChip key={i} r={r} onRef={onRef} />
            ))}
          </div>
        </div>
      </div>
    );
  }
  return (
    <div className={`block ${variant || ""}`}>
      <div className="block-head">
        <span className="block-title">{block.title || block.kind}</span>
        <span className="muted small mono">{block.block_id}</span>
      </div>
      <div className="block-text">{block.text}</div>
      {(evidenceRefs.length > 0 || otherRefs.length > 0) && (
        <div className="chips">
          {(block.refs || []).map((r, i) => (
            <RefChip key={i} r={r} onRef={onRef} />
          ))}
        </div>
      )}
    </div>
  );
}

function RefChip({ r, onRef }) {
  let cls = "chip";
  let text = "";
  if (r.kind === "evidence") {
    cls += " evidence";
    text = `[${r.marker}] 原文`;
  } else if (r.kind === "calc") {
    cls += " calc";
    text = r.missing ? `计算 ${r.id}（缺失）` : `计算 ${r.id}`;
  } else if (r.kind === "variable") {
    cls += " variable";
    text = `变量 ${r.id}`;
  } else if (r.kind === "assumption") {
    cls += " variable";
    text = `用户假设 ${r.id}`;
  } else {
    text = r.id;
  }
  return (
    <button type="button" className={cls} onClick={() => onRef && onRef(r)} title={r.display || r.label || r.id}>
      {text}
    </button>
  );
}

export function ChartBars({ chart }) {
  if (!chart) return null;
  const values = chart.series[0].values;
  const max = Math.max(...values, ...(chart.reference_lines || []).map((l) => l.value || 0)) || 1;
  return (
    <div className="card">
      <div className="card-title">
        <h2>图表 · {chart.series[0].name}</h2>
        <span className="pill neutral">单位：{chart.unit}</span>
      </div>
      <div className="chart">
        {(chart.reference_lines || []).map((l, i) =>
          l.value !== null && l.unit === chart.unit ? (
            <div key={i} className="refline" style={{ bottom: `${18 + (l.value / max) * 128}px` }}>
              {l.name} {l.value} {l.unit}
            </div>
          ) : null
        )}
        {chart.categories.map((cat, i) => (
          <div className="bar-wrap" key={cat}>
            <div className="bar-value">
              {values[i]} {chart.unit}
            </div>
            <div className={`bar ${i === 1 ? "secondary" : ""}`} style={{ height: `${Math.max(2, (values[i] / max) * 128)}px` }} />
            <div className="bar-label">{cat}</div>
          </div>
        ))}
      </div>
      {chart.note && <p className="muted small" style={{ margin: "8px 0 0" }}>{chart.note}</p>}
      {(chart.reference_lines || []).some((l) => l.unit !== chart.unit) && (
        <p className="muted small" style={{ margin: "4px 0 0" }}>
          {(chart.reference_lines || [])
            .filter((l) => l.unit !== chart.unit && l.value !== null)
            .map((l) => `${l.name}：${l.value} ${l.unit}（${l.ref}）`)
            .join("；")}
        </p>
      )}
    </div>
  );
}

export function EvidenceDrawer({ caseId, evidenceId, onClose, onRef }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    let cancelled = false;
    setData(null);
    setError(null);
    api(`/api/evidence/${evidenceId}${caseId ? `?case_id=${caseId}` : ""}`)
      .then((d) => {
        if (!cancelled) setData(d);
      })
      .catch((e) => {
        if (!cancelled) setError(e.message);
      });
    return () => {
      cancelled = true;
    };
  }, [evidenceId, caseId]);
  return (
    <>
      <div className="drawer-backdrop" onClick={onClose} />
      <aside className="drawer">
        <div className="row between">
          <h2>证据原文</h2>
          <button className="btn small" onClick={onClose}>
            关闭
          </button>
        </div>
        {error && <div className="alert error">{error}</div>}
        {!data && !error && <p className="muted">加载中…</p>}
        {data && (
          <div className="stack">
            <div className="row">
              <StatusPill status={data.status === "admitted" ? "succeeded" : "failed"}>
                {data.status === "admitted" ? "已准入" : "未准入"}
              </StatusPill>
              <span className="mono muted">{data.evidence_id}</span>
            </div>
            <div className="quote">{data.evidence.quote}</div>
            <dl className="kv">
              <dt>准入原因</dt>
              <dd>{data.evidence.admission_reason || "—"}</dd>
              <dt>来源</dt>
              <dd>
                {data.source?.title || "—"}
                <br />
                <span className="muted small">{data.source?.publisher}</span>
              </dd>
              {/^https?:\/\//i.test(data.source?.url || "") && (
                <>
                  <dt>原始链接</dt>
                  <dd>
                    <a href={data.source.url + (data.evidence.locator.page ? "#page=" + data.evidence.locator.page : "")}
                       target="_blank" rel="noopener noreferrer">
                      {data.evidence.locator.page ? "查看原文第 " + data.evidence.locator.page + " 页" : "打开来源"}
                    </a>
                  </dd>
                </>
              )}
              <dt>来源类型</dt>
              <dd>{data.source?.doc_type || "—"}{data.source?.simulated ? "（虚构材料）" : ""}</dd>
              <dt>披露时间</dt>
              <dd>{data.source?.disclosed_at || "—"}{data.source?.revised_at ? `（修订：${data.source.revised_at}）` : ""}</dd>
              <dt>当时可知时间</dt>
              <dd>{data.evidence.available_at || "—"}</dd>
              <dt>版本说明</dt>
              <dd>{data.evidence.source_version_note || "—"}</dd>
              <dt>期间 / 指标</dt>
              <dd>{data.evidence.period || "—"} / {data.evidence.metric || "—"}</dd>
              <dt>定位</dt>
              <dd>
                {data.evidence.locator.locator_type}
                {data.evidence.locator.page ? ` · 第 ${data.evidence.locator.page} 页` : ""}
                {data.evidence.locator.table ? ` · 表：${data.evidence.locator.table}` : ""}
                {data.evidence.locator.cell ? ` · 单元格：${data.evidence.locator.cell}` : ""}
                {data.evidence.locator.field ? ` · 字段：${data.evidence.locator.field}` : ""}
                {data.evidence.locator.record_key ? ` · 记录：${data.evidence.locator.record_key}` : ""}
              </dd>
              <dt>文件指纹</dt>
              <dd className="mono">{data.source?.file_fingerprint || "—"}</dd>
            </dl>
            {data.context && (
              <>
                <div className="section-label">原文上下文</div>
                <div className="quote">{data.context}</div>
              </>
            )}
          </div>
        )}
      </aside>
    </>
  );
}

export function CalcDrawer({ calc, view, onClose, onEvidence }) {
  if (!calc) return null;
  const evidenceIds = new Set((view.citations || []).map((c) => c.evidence_id));
  return (
    <>
      <div className="drawer-backdrop" onClick={onClose} />
      <aside className="drawer">
        <div className="row between">
          <h2>{calc.label || calc.id}</h2>
          <button className="btn small" onClick={onClose}>
            关闭
          </button>
        </div>
        <p className="muted small mono">{calc.id} · {calc.formula} · v{calc.formula_version || "1.0"}</p>
        {calc.value === null ? (
          <div className="alert warn">未产生结果：{calc.missing_reason || "缺少输入"}（缺公式输入不产生结果）</div>
        ) : (
          <div className="answer-block" style={{ marginBottom: 14 }}>
            <div className="label">结果</div>
            <div style={{ fontSize: 22, fontWeight: 600 }}>{calc.display}</div>
            <div className="muted small">存储值（未舍入）：{calc.value} {calc.unit} · 展示层舍入：{calc.display_kind}</div>
          </div>
        )}
        {calc.scenario && (
          <div className="alert warn">这是情景计算（依赖用户假设或目标假设），不代表已经发生的市场事实。</div>
        )}
        <div className="section-label">输入与来源</div>
        <table className="data">
          <thead>
            <tr>
              <th>输入</th>
              <th>数值</th>
              <th>来源</th>
              <th>修订</th>
            </tr>
          </thead>
          <tbody>
            {(calc.inputs || []).map((inp, i) => (
              <tr key={i}>
                <td>{inp.key}</td>
                <td>{inp.value} {inp.unit}</td>
                <td>
                  {inp.origin === "assumption" ? (
                    <span className="pill warn">用户假设</span>
                  ) : inp.origin === "calc" ? (
                    <span className="pill info">计算 {inp.ref_id}</span>
                  ) : (
                    <button
                      className="btn ghost small"
                      onClick={() => inp.ref_id && onEvidence && onEvidence(inp.ref_id)}
                      disabled={!inp.ref_id}
                    >
                      {inp.ref_id || "—"}
                    </button>
                  )}
                </td>
                <td>{inp.revision}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </aside>
    </>
  );
}
