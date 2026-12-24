"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { api, downloadExport } from "../../../lib/api";
import { BlockCard, CalcDrawer, ChartBars, EvidenceDrawer, ResearchStatusPill, StatusPill } from "../../../components/ui";
import PortfolioPanel from "../../../components/PortfolioPanel";

const TABS = [
  { id: "card", label: "验证卡" },
  { id: "report", label: "报告章节" },
  { id: "portfolio", label: "仓位方案" },
  { id: "diff", label: "版本对比" },
  { id: "export", label: "导出与追问" },
  { id: "evidence", label: "证据索引" },
];

const ORDER = ["answer", "support", "counter", "unknown", "calc", "risk", "next_check", "note", "chapter", "summary"];

const MODE_LABEL = {
  verify: "观点验证",
  coverage: "研报产出",
  refresh: "更新判断",
};

export default function CasePage() {
  const params = useParams();
  const caseId = params.caseId;
  const [caseData, setCaseData] = useState(null);
  const [versionId, setVersionId] = useState(null);
  const [view, setView] = useState(null);
  const [tab, setTab] = useState("card");
  const [error, setError] = useState(null);
  const [evidenceId, setEvidenceId] = useState(null);
  const [calcObj, setCalcObj] = useState(null);
  const [diffAgainst, setDiffAgainst] = useState("");
  const [diff, setDiff] = useState(null);
  const [diffError, setDiffError] = useState(null);
  const [exportMsg, setExportMsg] = useState(null);
  const [exportBusy, setExportBusy] = useState(false);
  const [question, setQuestion] = useState("");
  const [qa, setQa] = useState(null);
  const [qaBusy, setQaBusy] = useState(false);

  useEffect(() => {
    api(`/api/cases/${caseId}`)
      .then((d) => {
        setCaseData(d);
        const sp = new URLSearchParams(window.location.search);
        const wanted = sp.get("version");
        const valid = (d.versions || []).some((v) => v.version_id === wanted);
        setVersionId(valid ? wanted : d.current_version_id || (d.versions[0] && d.versions[0].version_id));
      })
      .catch((e) => setError(e.message));
  }, [caseId]);

  useEffect(() => {
    if (!versionId) return;
    setView(null);
    setDiff(null);
    setExportMsg(null);
    setQa(null);
    api(`/api/cases/${caseId}/versions/${versionId}`)
      .then((v) => {
        setView(v);
        // 研报产出默认展示报告章节，观点验证默认展示验证卡
        setTab(v.mode === "coverage" && (v.chapters_view || []).length > 0 ? "report" : "card");
        const parent = v.parent_diff ? v.parent_version_id : (v.versions || []).filter((x) => x.version_id !== versionId).slice(-1)[0]?.version_id || "";
        setDiffAgainst(parent);
      })
      .catch((e) => setError(e.message));
  }, [caseId, versionId]);

  useEffect(() => {
    if (tab !== "diff" || !versionId || !diffAgainst) return;
    setDiffError(null);
    api(`/api/cases/${caseId}/versions/${versionId}/diff?against=${diffAgainst}`)
      .then(setDiff)
      .catch((e) => setDiffError(e.message));
  }, [tab, caseId, versionId, diffAgainst]);

  function switchVersion(vid) {
    setVersionId(vid);
    window.history.replaceState(null, "", `/cases/${caseId}?version=${vid}`);
  }

  function openRef(r) {
    if (r.kind === "evidence") {
      setEvidenceId(r.id);
      return;
    }
    if (!view) return;
    if (r.kind === "calc") {
      const calc = (view.numbers || []).find((n) => n.kind === "calc" && n.id === r.id);
      if (calc) setCalcObj(calc);
      return;
    }
    if (r.kind === "variable" || r.kind === "assumption") {
      const num = (view.numbers || []).find((n) => n.kind === "variable" && n.id === r.id);
      if (num) {
        setCalcObj({
          id: num.id,
          label: num.label,
          formula: "变量记录（来自证据或用户假设）",
          formula_version: "1.0",
          value: num.value,
          display: num.display,
          unit: num.unit,
          display_kind: num.provenance === "assumption" ? "假设" : num.value_type,
          missing_reason: null,
          scenario: num.provenance === "assumption",
          inputs: [
            {
              key: num.id,
              value: num.value,
              unit: num.unit,
              origin: num.provenance === "assumption" ? "assumption" : "evidence",
              ref_id: num.evidence_id || num.calc_id,
              revision: num.revision,
            },
          ],
        });
      }
    }
  }

  async function handleExport(delivery) {
    setExportBusy(true);
    setExportMsg(null);
    try {
      const blob = await downloadExport(caseId, versionId, delivery);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${caseId}-${versionId}-工作底稿.docx`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      setExportMsg({ type: "ok", text: `已导出 ${caseId}-${versionId} 工作底稿（.docx）。导出后已回读校验标题、版本、正文、数字与引用角标。` });
    } catch (err) {
      const payload = err.payload || {};
      setExportMsg({
        type: "error",
        text: payload.error || err.message,
        status: err.status,
        reasons: payload.reasons || payload.problems || (Array.isArray(payload.detail) ? payload.detail : null),
        audit_status: payload.audit_status,
        gate: payload.gate || null,
      });
    } finally {
      setExportBusy(false);
    }
  }

  async function ask(e) {
    e.preventDefault();
    if (!question.trim()) return;
    setQaBusy(true);
    setQa(null);
    try {
      const res = await api(`/api/cases/${caseId}/versions/${versionId}/questions`, {
        method: "POST",
        body: { question: question.trim() },
      });
      setQa(res);
    } catch (err) {
      setQa({ error: err.message });
    } finally {
      setQaBusy(false);
    }
  }

  const grouped = useMemo(() => {
    if (!view) return {};
    const out = {};
    for (const kind of ORDER) {
      const blocks = (view.blocks || []).filter((b) => b.kind === kind);
      if (blocks.length) out[kind] = blocks;
    }
    return out;
  }, [view]);

  if (error) {
    return (
      <div>
        <div className="alert error">{error}</div>
        <Link href="/" className="btn">返回工作台</Link>
      </div>
    );
  }
  if (!view) return <div className="card muted">加载版本数据…</div>;

  const isDemo = view.subject.market === "DEMO";
  const offline = view.model_config_id === "offline-demo";
  const nonChapterBlocks = (view.blocks || []).filter((b) => b.kind !== "chapter");
  const researchRisk = view.decision?.risk || (() => {
    const notes = view.research_record?.exclusion_notes || [];
    if (notes.some((text) => /盈利仍稳定|利润下滑后|盈利下滑后|盈利仍良好/.test(text))) return "stable";
    if (notes.some((text) => /高波动/.test(text))) return "high";
    if (notes.some((text) => /下滑|恶化|承压|转亏/.test(text))) return "pressure";
    return null;
  })();

  return (
    <div>
      <div className="main-card" style={{ marginBottom: 14, padding: "20px 24px" }}>
        <div className="main-title-row" style={{ marginBottom: 4 }}>
          <div>
            <h1 className="main-title" style={{ fontSize: 23 }}>
              {view.subject.name}{" "}
              <span className="mono muted" style={{ fontSize: 14, fontWeight: 400 }}>{view.subject.market}:{view.subject.ticker}</span>
            </h1>
            <p className="main-sub" style={{ marginBottom: 10 }}>{view.question}</p>
          </div>
          <div className="row">
            <span className="selected-pill">档案 {view.case_id}</span>
            <span className="selected-pill">截止 {view.as_of?.slice(0, 16).replace("T", " ")}</span>
            {view.is_current ? <span className="pill info">当前版本</span> : <span className="pill neutral">历史版本</span>}
          </div>
        </div>
        <div className="row between" style={{ borderTop: "1px solid var(--line)", paddingTop: 12 }}>
          <div className="row">
            {(view.versions || []).map((v) => (
              <button key={v.version_id} className={`version-btn ${v.version_id === versionId ? "active" : ""}`} onClick={() => switchVersion(v.version_id)}>
                {v.version_id}
              </button>
            ))}
            <span className="muted small">切换版本不改变历史快照</span>
          </div>
          <div className="row">
            <ResearchStatusPill status={view.research_status} />
            <StatusPill status={view.audit_status} />
            <span className={`pill ${view.check_status === "passed" ? "ok" : "bad"}`}>工作底稿检查：{view.check_status === "passed" ? "通过" : "未通过"}</span>
            <span className="pill neutral">{MODE_LABEL[view.mode] || view.mode}</span>
            <span className="pill neutral">{view.depth === "deep" ? "深度档" : "简约档"}</span>
          </div>
        </div>
      </div>

      {isDemo && (
        <div className="alert warn">
          DEMO 离线演示档案：全部材料均为虚构，仅用于验证业务规则与数值计算；{offline ? "当前未配置模型密钥，使用确定性离线演示研究员（不调用任何模型）。" : `模型配置：${view.model_config_id}。`}
        </div>
      )}

      <div className="tabs">
        {TABS.map((t) => (
          <button key={t.id} className={`tab ${tab === t.id ? "active" : ""}`} onClick={() => setTab(t.id)}>
            {t.label}
          </button>
        ))}
      </div>

      <div className="case-tab-scroll">

      {/* ------------------------------ 验证卡 ------------------------------ */}
      {tab === "card" && (
        <div>
          {grouped.answer && grouped.answer.map((b) => <BlockCard key={b.block_id} block={b} onRef={openRef} />)}
          <ChartBars chart={view.chart} />

          {view.chapters_view && view.chapters_view.length > 0 && (
            <div className="card">
              <div className="card-title">
                <h2>章节内容（固定章序）</h2>
                <span className="pill neutral">{view.chapters_view.map((c) => c.title).join(" / ")}</span>
              </div>
              {view.chapters_view.map((ch) => (
                <div className="chapter" key={ch.id}>
                  <h2>{ch.title}</h2>
                  {ch.blocks.map((b) => (
                    <div key={b.block_id}>
                      <div className="block-text" style={{ marginBottom: 8 }}>{b.text}</div>
                      <div className="chips" style={{ marginTop: 0, marginBottom: 10 }}>
                        {(b.refs || []).map((r, i) => (
                          <button key={i} className={`chip ${r.kind}`} onClick={() => openRef(r)}>
                            {r.kind === "evidence" ? `[${r.marker}] 原文` : r.kind === "calc" ? `计算 ${r.id}` : `变量 ${r.id}`}
                          </button>
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              ))}
            </div>
          )}

          {view.change_summary && view.change_summary.length > 0 && (
            <div className="card">
              <div className="card-title">
                <h2>本版本变化（{view.parent_version_id ? `相对 ${view.parent_version_id}` : "首次生成"}）</h2>
                {view.parent_version_id && (
                  <button className="btn small" onClick={() => setTab("diff")}>
                    查看逐条对比
                  </button>
                )}
              </div>
              {view.change_summary.map((c, i) => (
                <div className="block" key={i}>
                  <ChangeSummaryItem c={c} />
                </div>
              ))}
            </div>
          )}

          {["support", "counter", "unknown", "calc", "risk", "next_check", "note"].map((kind) => {
            const blocks = (grouped[kind] || []).filter((b) => b.kind !== "chapter");
            if (!blocks.length) return null;
            return (
              <div className="card" key={kind}>
                <div className="card-title">
                  <h2>{blocks[0].title || kind}</h2>
                  <span className="pill neutral">{blocks.length} 段</span>
                </div>
                {blocks.map((b) => (
                  <BlockCard key={b.block_id} block={b} onRef={openRef} />
                ))}
              </div>
            );
          })}

          {view.gaps && view.gaps.length > 0 && (
            <div className="card">
              <div className="card-title">
                <h2>缺口清单</h2>
                <span className="pill warn">{view.gaps.length} 项</span>
              </div>
              <table className="data">
                <thead>
                  <tr>
                    <th>类型</th>
                    <th>缺口</th>
                    <th>影响结论</th>
                    <th>所需材料</th>
                  </tr>
                </thead>
                <tbody>
                  {view.gaps.map((g) => (
                    <tr key={g.gap_id}>
                      <td><span className="pill neutral">{g.kind}</span></td>
                      <td>{g.description}</td>
                      <td>{g.material_to_conclusion ? "是" : "否"}</td>
                      <td>{g.needed_material || "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {view.quant && view.quant.status !== "not_requested" && (
            <div className="card">
              <div className="card-title">
                <h2>量化验证</h2>
                <StatusPill status={view.quant.status === "ok" ? "succeeded" : view.quant.status === "disabled" ? "not_run" : "partial"}>
                  状态：{view.quant.status}
                </StatusPill>
              </div>
              {view.quant.reason && <p style={{ marginTop: 0 }}>{view.quant.reason}</p>}
              {(view.quant.results || []).length > 0 && (
                <table className="data">
                  <thead>
                    <tr>
                      <th>持有期（交易日）</th>
                      <th>有效样本</th>
                      <th>区间</th>
                      <th>指标</th>
                      <th>估计值</th>
                      <th>置信区间</th>
                      <th>基准</th>
                    </tr>
                  </thead>
                  <tbody>
                    {view.quant.results.map((r, i) => (
                      <tr key={i}>
                        <td>{r.horizon_trading_days}</td>
                        <td>{r.n_effective}</td>
                        <td>{r.sample_start} ~ {r.sample_end}</td>
                        <td>{r.metric}</td>
                        <td><strong>{r.estimate === null ? "—" : r.estimate}</strong> {r.unit}</td>
                        <td>{r.ci_low === null ? "—" : `${r.ci_low} ~ ${r.ci_high}`}（{r.ci_method}）</td>
                        <td>{r.benchmark}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
              {view.quant.provenance && (
                <details style={{ marginTop: 10 }}>
                  <summary className="small muted">可复核 provenance</summary>
                  <pre className="mono" style={{ whiteSpace: "pre-wrap" }}>{JSON.stringify(view.quant.provenance, null, 2)}</pre>
                </details>
              )}
              {(view.quant.limitations || []).length > 0 && (
                <p className="muted small">局限：{view.quant.limitations.join("；")}</p>
              )}
            </div>
          )}

          {view.reviews && view.reviews.length > 0 && (
            <div className="card">
              <div className="card-title">
                <h2>审查与规则记录</h2>
                <span className="pill neutral">{view.reviews.length} 条</span>
              </div>
              <table className="data">
                <thead>
                  <tr>
                    <th>规则</th>
                    <th>对象</th>
                    <th>级别</th>
                    <th>原因</th>
                    <th>处理</th>
                  </tr>
                </thead>
                <tbody>
                  {view.reviews.map((r) => (
                    <tr key={r.issue_id}>
                      <td><span className="mono">{r.rule_no}</span><div className="muted small">{r.rule_text}</div></td>
                      <td className="mono">{r.object_id}</td>
                      <td><span className={`pill ${r.impact === "block" ? "bad" : r.impact === "warn" ? "warn" : "neutral"}`}>{r.impact}</span></td>
                      <td>{r.reason}</td>
                      <td>{r.resolution}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <p className="muted small">
            规则版本 {view.rule_version} · Skill 版本 {view.skill_version} · 模型配置 {view.model_config_id} · 已准入证据 {view.evidence_count} 条 · 生成于 {view.created_at}
          </p>
        </div>
      )}

      {/* ------------------------------ 报告章节 ------------------------------ */}
      {tab === "report" && (
        <div>
          <div className="row no-print" style={{ marginBottom: 12 }}>
            <button className="btn small" onClick={() => window.print()}>打印 / 另存为 PDF</button>
            <span className="muted small">报告与验证卡共用同一快照、引用映射与数值白名单。</span>
          </div>
          {view.chapters_view && view.chapters_view.length > 0 ? (
            view.chapters_view.map((ch) => (
              <div className="chapter" key={ch.id}>
                <h2>{ch.title}</h2>
                {ch.blocks.map((b) => (
                  <p key={b.block_id}>{b.text}</p>
                ))}
              </div>
            ))
          ) : (
            <div className="card">
              <h2>研究报告 · {view.subject.name}</h2>
              <p className="muted small">截止 {view.as_of} · 版本 {view.version_id} · {view.status_labels.research}</p>
              {ORDER.filter((k) => k !== "answer").map((kind) =>
                (grouped[kind] || []).filter((b) => b.kind !== "chapter").map((b) => (
                  <div key={b.block_id} style={{ marginBottom: 14 }}>
                    <h3>{b.title || kind}</h3>
                    <p style={{ margin: 0, lineHeight: 1.85 }}>{b.text}</p>
                  </div>
                ))
              )}
              <h3 style={{ marginTop: 16 }}>来源索引</h3>
              <ol className="small">
                {(view.citations || []).map((c) => (
                  <li key={c.marker} value={Number(c.marker.slice(1))}>
                    {c.quote}（{c.source_title}，{c.publisher}）
                  </li>
                ))}
              </ol>
            </div>
          )}
        </div>
      )}

      {/* ------------------------------ 版本对比 ------------------------------ */}
      {tab === "diff" && (
        <div>
          <div className="card">
            <div className="row">
              <label className="field" style={{ minWidth: 280 }}>
                对比基准版本（旧） vs 当前查看版本 {versionId}（新）
                <select value={diffAgainst} onChange={(e) => setDiffAgainst(e.target.value)}>
                  <option value="">请选择旧版本</option>
                  {(view.versions || []).filter((v) => v.version_id !== versionId).map((v) => (
                    <option key={v.version_id} value={v.version_id}>{v.version_id}</option>
                  ))}
                </select>
              </label>
              {view.parent_diff && <span className="pill info">当前版本父版本：{view.parent_version_id}</span>}
            </div>
          </div>
          {diffError && <div className="alert error">{diffError}</div>}
          {!diffAgainst && <div className="empty">该版本没有更早的版本可供对比。</div>}
          {diff && (
            <>
              <div className="card">
                <h2>用户调整与状态</h2>
                {diff.user_adjustments.length === 0 ? <p className="muted small">无用户假设调整。</p> : (
                  <table className="data">
                    <thead><tr><th>假设</th><th>旧</th><th>新</th></tr></thead>
                    <tbody>
                      {diff.user_adjustments.map((a) => (
                        <tr key={a.key}><td>{a.key}</td><td className="diff-old">{a.old ?? "无"}</td><td className="diff-new">{a.new ?? "无"}</td></tr>
                      ))}
                    </tbody>
                  </table>
                )}
                <div className="row" style={{ marginTop: 10 }}>
                  <span className="pill neutral">研究状态：{diff.research_status.old} → {diff.research_status.new}</span>
                  {diff.rule_changed && <span className="pill warn">规则/Skill 版本发生变化</span>}
                </div>
              </div>
              <div className="grid-2">
                <div className="card">
                  <h2>新增披露</h2>
                  {diff.new_evidence.length === 0 ? <p className="muted small">无新增证据。</p> : (
                    <ul className="small">{diff.new_evidence.map((e) => <li key={e} className="mono">{e}</li>)}</ul>
                  )}
                  <h2 style={{ marginTop: 14 }}>移除/撤销证据</h2>
                  {diff.removed_evidence.length === 0 ? <p className="muted small">无移除证据。</p> : (
                    <ul className="small">{diff.removed_evidence.map((e) => <li key={e} className="mono">{e}</li>)}</ul>
                  )}
                </div>
                <div className="card">
                  <h2>计算差异</h2>
                  {diff.calc_diffs.length === 0 ? <p className="muted small">无计算差异。</p> : (
                    <table className="data">
                      <thead><tr><th>计算</th><th>旧</th><th>新</th><th>差额</th></tr></thead>
                      <tbody>
                        {diff.calc_diffs.map((c) => (
                          <tr key={c.calc_id}>
                            <td>{c.label}<div className="muted small mono">{c.calc_id}</div></td>
                            <td className="diff-old">{c.old_display}</td>
                            <td className="diff-new">{c.new_display}</td>
                            <td>{c.missing_reason ? `缺失：${c.missing_reason}` : c.delta ? `${c.delta} ${c.unit}` : "—"}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </div>
              </div>
              <div className="card">
                <h2>文本变化（{diff.block_diffs.length} 段）</h2>
                {diff.block_diffs.length === 0 ? <p className="muted small">无段落文本变化。</p> : diff.block_diffs.map((b) => (
                  <div className="block" key={b.block_id}>
                    <div className="block-title mono">{b.block_id}</div>
                    {b.old && <div className="diff-old small" style={{ marginTop: 4 }}>{b.old}</div>}
                    {b.new && <div className="diff-new small" style={{ marginTop: 4 }}>{b.new}</div>}
                  </div>
                ))}
              </div>
              <div className="card">
                <h2>变更摘要（新版本记录）</h2>
                {diff.change_summary.length === 0 ? <p className="muted small">无变更摘要。</p> : diff.change_summary.map((c, i) => (
                  <div key={i} className="block"><ChangeSummaryItem c={c} /></div>
                ))}
              </div>
            </>
          )}
        </div>
      )}

      {/* ------------------------------ 导出与追问 ------------------------------ */}
      {tab === "export" && (
        <div>
          <div className="card">
            <div className="card-title">
              <h2>导出 · {versionId}</h2>
              <StatusPill status={view.audit_status} />
            </div>
            <p className="muted small" style={{ marginTop: 0 }}>
              首版仅开放<strong>工作底稿</strong>（.docx），由已保存快照生成并回读校验。正式交付由 <strong>Skill 2.4 门禁</strong>（yanbao-writer v2.4 · validate_report.py）真实校验 B1–B28（含 B28 三表模型留痕），并把快照映射为 registry.yaml / sources.yaml 台账；未通过时返回 409 并列出真实校验原因。
            </p>
            <div className="row">
              <button className="btn primary" disabled={exportBusy} onClick={() => handleExport("worksheet")}>
                {exportBusy ? "生成中…" : "导出工作底稿（.docx）"}
              </button>
              <button className="btn" disabled={exportBusy} onClick={() => handleExport("formal")}>
                尝试正式交付（查看门禁）
              </button>
            </div>
            {exportMsg && (
              <div className={`alert ${exportMsg.type === "ok" ? "ok" : "error"}`} style={{ marginTop: 12, marginBottom: 0 }}>
                <strong>{exportMsg.text}</strong>
                {exportMsg.audit_status && <span className="pill bad" style={{ marginLeft: 8 }}>audit_status: {exportMsg.audit_status}</span>}
                {exportMsg.gate && (
                  <span className="pill neutral" style={{ marginLeft: 8 }}>
                    {exportMsg.gate.skill} {exportMsg.gate.skill_version} · BLOCKER {exportMsg.gate.blocker_count} / WARN {exportMsg.gate.warn_count}
                  </span>
                )}
                {exportMsg.reasons && (
                  <ul style={{ margin: "6px 0 0" }}>
                    {exportMsg.reasons.map((r, i) => <li key={i}>{r}</li>)}
                  </ul>
                )}
              </div>
            )}
            {view.check_status !== "passed" && (
              <div className="alert warn" style={{ marginTop: 12, marginBottom: 0 }}>
                工作底稿检查未通过：{(view.check_details || []).map((d) => `${d.block_id}:${d.issue}`).join("；") || "存在未解析引用或情景措辞问题"}。导出会被拒绝，可继续查看已验证卡片。
              </div>
            )}
          </div>

          <div className="card">
            <h2>只读追问</h2>
            <p className="muted small" style={{ marginTop: 0 }}>在当前快照上检索已准入证据并带来源答复，不修改版本。</p>
            <form onSubmit={ask} className="row">
              <input type="text" style={{ flex: 1, minWidth: 260 }} value={question} onChange={(e) => setQuestion(e.target.value)} placeholder="例如：公司的基期销量和平均售价是多少？" />
              <button type="submit" className="btn primary" disabled={qaBusy}>{qaBusy ? "检索中…" : "提问"}</button>
            </form>
            {qa && (
              <div className="block" style={{ marginTop: 12 }}>
                {qa.error ? <div className="alert error">{qa.error}</div> : (
                  <>
                    <div className="block-text">{qa.answer}</div>
                    <div className="chips">
                      {(qa.citations || []).map((c) => (
                        <button key={c.marker} className="chip evidence" onClick={() => setEvidenceId(c.evidence_id)}>
                          [{c.marker}] {c.source_title}
                        </button>
                      ))}
                    </div>
                    <p className="muted small" style={{ marginBottom: 0 }}>只读追问 · 版本 {qa.version_id} 未改变</p>
                  </>
                )}
              </div>
            )}
          </div>
        </div>
      )}

      {/* ------------------------------ 仓位方案 ------------------------------ */}
      {tab === "portfolio" && (
        <PortfolioPanel
          symbol={view.subject.ticker}
          name={view.subject.name}
          asOf={view.as_of}
          versionId={view.version_id}
          researchRisk={researchRisk}
        />
      )}

      {/* ------------------------------ 证据索引 ------------------------------ */}
      {tab === "evidence" && (
        <div>
          <div className="card">
            <div className="card-title">
              <h2>引用索引（角标 → 原文）</h2>
              <span className="pill neutral">{view.citations.length} 条</span>
            </div>
            <table className="data">
              <thead>
                <tr>
                  <th>角标</th>
                  <th>原文</th>
                  <th>来源</th>
                  <th>定位</th>
                  <th>当时可知</th>
                  <th>引用段落</th>
                </tr>
              </thead>
              <tbody>
                {(view.citations || []).map((c) => (
                  <tr key={c.marker} style={{ cursor: "pointer" }} onClick={() => setEvidenceId(c.evidence_id)}>
                    <td><span className="pill info">[{c.marker}]</span></td>
                    <td>{c.quote}</td>
                    <td>{c.source_title}<div className="muted small">{c.publisher} · {c.doc_type}</div></td>
                    <td>
                      {c.locator.locator_type}
                      {c.locator.page ? ` · 第 ${c.locator.page} 页` : ""}
                      {c.locator.table ? ` · ${c.locator.table}` : ""}
                      {c.locator.cell ? ` / ${c.locator.cell}` : ""}
                      {c.version_note && <div className="muted small">{c.version_note}</div>}
                    </td>
                    <td className="small">{c.available_at}</td>
                    <td className="small">{c.cited_in.length ? c.cited_in.join("、") : "（未在正文引用）"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {view.rejected_evidence && view.rejected_evidence.length > 0 && (
            <div className="card">
              <div className="card-title">
                <h2>未准入记录（不进正文）</h2>
                <span className="pill warn">{view.rejected_evidence.length} 条</span>
              </div>
              <table className="data">
                <thead><tr><th>证据</th><th>原因</th><th>原文</th></tr></thead>
                <tbody>
                  {view.rejected_evidence.map((e) => (
                    <tr key={e.evidence_id}>
                      <td className="mono">{e.evidence_id}</td>
                      <td>{e.reason}</td>
                      <td className="small">{e.quote}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      </div>
      {evidenceId && <EvidenceDrawer caseId={caseId} evidenceId={evidenceId} onClose={() => setEvidenceId(null)} />}
      {calcObj && (
        <CalcDrawer
          calc={calcObj}
          view={view}
          onClose={() => setCalcObj(null)}
          onEvidence={(eid) => {
            setCalcObj(null);
            setEvidenceId(eid);
          }}
        />
      )}
    </div>
  );
}

function ChangeSummaryItem({ c }) {
  if (c.type === "user_adjustment") {
    return (
      <div>
        <span className="pill warn">用户调整</span>{" "}
        <strong>{c.key}</strong>：<span className="diff-old">{c.old ?? "无"}</span> → <span className="diff-new">{c.new}</span>
        <div className="muted small">用户调整假设属于情景变化，不改变事实记录。</div>
      </div>
    );
  }
  if (c.type === "calc_delta") {
    return (
      <div>
        <span className="pill info">计算差异</span>{" "}
        <strong>{c.label}</strong> <span className="mono muted">{c.calc_id}</span>：
        <span className="diff-old">{c.old_display}</span> → <span className="diff-new">{c.new_display}</span>
        {c.delta_display && <span>（差额 {c.delta_display}）</span>}
        {c.note && <div className="muted small">{c.note}</div>}
      </div>
    );
  }
  if (c.type === "new_disclosure") {
    return (
      <div>
        <span className="pill ok">新披露</span> <span className="mono">{c.evidence_id}</span>
        <div className="small">{c.description}</div>
      </div>
    );
  }
  if (c.type === "exclusion") {
    return (
      <div>
        <span className="pill bad">排除来源</span> <span className="mono">{c.source_id}</span>
        <div className="muted small">{c.description}；依赖它的变量、论断、计算、风险与正文已复核并撤销或置空。</div>
      </div>
    );
  }
  if (c.type === "rewrite") {
    return (
      <div>
        <span className="pill info">单段改写</span> <span className="mono">{c.block_id}</span>
        <div className="muted small">{c.description}</div>
      </div>
    );
  }
  return <div>{JSON.stringify(c)}</div>;
}

