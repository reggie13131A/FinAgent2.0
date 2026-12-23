"use client";

import { useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { api, uploadMaterial } from "../../../lib/api";
import { WizardSteps } from "../../../components/ui";

const STEPS = [
  { id: "case", title: "选择档案", sub: "档案 / 父版本" },
  { id: "changes", title: "调整变化", sub: "假设 / 材料 / 来源" },
  { id: "confirm", title: "确认更新", sub: "检查变化清单" },
  { id: "run", title: "生成新版本", sub: "增量更新" },
];

export default function RefreshPage() {
  const router = useRouter();
  const [step, setStep] = useState(1);
  const [cases, setCases] = useState([]);
  const [caseId, setCaseId] = useState("");
  const [versionId, setVersionId] = useState("");
  const [versionDetail, setVersionDetail] = useState(null);
  const [pricePct, setPricePct] = useState("");
  const [targetWan, setTargetWan] = useState("");
  const [addMaterialIds, setAddMaterialIds] = useState([]);
  const [excludeIds, setExcludeIds] = useState([]);
  const [asOf, setAsOf] = useState("");
  const [rewriteBlockId, setRewriteBlockId] = useState("");
  const [uploads, setUploads] = useState([]);
  const [uploadMsg, setUploadMsg] = useState(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    api("/api/cases").then((d) => {
      setCases(d.cases || []);
      if (d.cases && d.cases.length > 0) {
        setCaseId(d.cases[0].case_id);
        setVersionId(d.cases[0].current_version_id || "");
      }
    }).catch((e) => setError(e.message));
  }, []);

  const selectedCase = useMemo(() => cases.find((c) => c.case_id === caseId), [cases, caseId]);

  useEffect(() => {
    if (!caseId || !versionId) {
      setVersionDetail(null);
      return;
    }
    setVersionDetail(null);
    setExcludeIds([]);
    setRewriteBlockId("");
    api(`/api/cases/${caseId}/versions/${versionId}`).then(setVersionDetail).catch(() => {});
  }, [caseId, versionId]);

  async function handleUpload(e) {
    const files = Array.from(e.target.files || []);
    if (!files.length) return;
    setUploadMsg("上传解析中…");
    const results = [];
    for (const f of files) {
      try {
        const r = await uploadMaterial(f);
        results.push(r);
        if (r.status === "parsed") {
          setUploads((prev) => [...prev, r]);
          setAddMaterialIds((prev) => [...prev, r.material_id]);
        }
      } catch (err) {
        results.push({ filename: f.name, status: "rejected", reason: err.message });
      }
    }
    setUploadMsg(results.map((r) => `${r.filename}：${r.status === "parsed" ? "已解析" : `未通过（${r.reason}）`}`).join("；"));
    e.target.value = "";
  }

  function selectCase(c) {
    setCaseId(c.case_id);
    setVersionId(c.current_version_id || "");
    setStep(1);
    setError(null);
  }

  function buildChanges() {
    const changes = {};
    const assumptions = {};
    if (pricePct !== "") assumptions.price_change = String(Number(pricePct) / 100);
    if (targetWan !== "") assumptions.target_profit_cny = String(Number(targetWan) * 10000);
    if (Object.keys(assumptions).length) changes.assumptions = assumptions;
    if (addMaterialIds.length) changes.add_material_ids = addMaterialIds;
    if (excludeIds.length) changes.exclude_source_ids = excludeIds;
    if (asOf) changes.as_of = `${asOf.length === 16 ? asOf : asOf.slice(0, 16)}:00+08:00`;
    if (rewriteBlockId) changes.rewrite_block_id = rewriteBlockId;
    return changes;
  }

  async function submit() {
    setError(null);
    const changes = buildChanges();
    if (Object.keys(changes).length === 0) {
      setError("至少需要一项变化：调整假设、新增材料、排除来源、修改截止日或单段改写。");
      return;
    }
    const payload = {
      mode: "refresh",
      case_id: caseId,
      parent_version_id: versionId,
      changes,
      quant_requested: false,
    };
    setSubmitting(true);
    try {
      const res = await api("/api/runs", { method: "POST", body: payload });
      router.push(`/runs/${res.run_id}?case_id=${res.case_id}`);
    } catch (err) {
      const detail = err.payload?.detail;
      setError(Array.isArray(detail) ? detail.join("；") : err.message);
      setSubmitting(false);
    }
  }

  const evidenceList = versionDetail ? (versionDetail.citations || []) : [];
  const blocks = versionDetail ? (versionDetail.blocks || []) : [];

  function summaryItems() {
    const items = [];
    if (pricePct !== "") items.push(`价格变化假设：${pricePct}%`);
    if (targetWan !== "") items.push(`目标利润：${targetWan} 万元`);
    if (addMaterialIds.length) items.push(`新增材料：${addMaterialIds.join("、")}`);
    if (excludeIds.length) items.push(`排除来源/证据：${excludeIds.join("、")}`);
    if (asOf) items.push(`新截止时刻：${asOf.replace("T", " ")}`);
    if (rewriteBlockId) items.push(`单段改写：${rewriteBlockId}`);
    return items;
  }

  function sideCta() {
    if (!versionDetail) {
      setError("请先选择档案与父版本。");
      return;
    }
    if (step < 3) {
      setError(null);
      setStep(3);
      return;
    }
    submit();
  }

  return (
    <div>
      <WizardSteps steps={STEPS} current={submitting ? 4 : step} onSelect={(n) => setStep(n)} />

      {error && <div className="alert error">{error}</div>}

      <div className="workspace">
        {/* ------------------------------ 左侧栏 ------------------------------ */}
        <aside className="side-card refresh-side-card">
          <div className="side-section refresh-archives-section">
            <div className="side-head">
              <span className="side-label">已有档案</span>
              <span className="side-link" style={{ cursor: "default" }}>{cases.length} 个</span>
            </div>
            <div className="side-chapters refresh-archives-scroll">
              {cases.length === 0 && <span className="side-hint">还没有档案，请先完成一次研报产出或观点验证。</span>}
              {cases.map((c) => (
                <button
                  type="button"
                  key={c.case_id}
                  className={`side-option ${c.case_id === caseId ? "active" : ""}`}
                  onClick={() => selectCase(c)}
                  style={{ textAlign: "left" }}
                >
                  <strong>{c.subject.name}</strong>
                  <span>{c.case_id} · {c.subject.ticker} · 当前 {c.current_version_id}</span>
                </button>
              ))}
            </div>
          </div>

          <div className="side-section">
            <div className="side-head">
              <span className="side-label">写作 Skill</span>
            </div>
            <div className="side-options" style={{ gridTemplateColumns: "repeat(3, 1fr)" }}>
              <button type="button" className="side-option" disabled title="历史版本仅展示，当前固定使用 Skill 2.4">
                <strong>Skill 1.0</strong>
                <span>原始写作指南</span>
              </button>
              <button type="button" className="side-option" disabled title="历史版本仅展示，当前固定使用 Skill 2.4">
                <strong>Skill 2.0</strong>
                <span>来源与证据</span>
              </button>
              <button type="button" className="side-option active" title="当前写作与门禁规则">
                <strong>Skill 2.4</strong>
                <span>来源台账与校验</span>
              </button>
            </div>
            <p className="side-hint">增量更新只重做受影响部分，其余复用父版本；父版本必须仍是当前版本，否则返回 409。</p>
          </div>

          <div className="side-section">
            <button type="button" className="next-btn side-cta" onClick={sideCta} disabled={submitting || !versionDetail}>
              {submitting ? "提交中…" : "生成新版本"}
            </button>
            <p className="side-hint">仅改假设时不抓取历史材料、不调用模型，复用父版本证据与发现。</p>
          </div>
        </aside>

        {/* ------------------------------ 右侧主区 ------------------------------ */}
        <section className="main-card">
          {step === 1 && (
            <>
              <div className="main-title-row">
                <div>
                  <h1 className="main-title">选择档案与父版本</h1>
                  <p className="main-sub">选择要更新的研究档案；新版本将保留旧版本，旧版本仍可随时打开。</p>
                </div>
                <span className="selected-pill">{versionDetail ? `父版本 ${versionDetail.version_id}` : "待选择"}</span>
              </div>

              {cases.length === 0 ? (
                <div className="empty">还没有档案，请先完成一次研报产出或观点验证。</div>
              ) : (
                <>
                  <div className="grid-2">
                    <label className="field">
                      档案
                      <select
                        value={caseId}
                        onChange={(e) => {
                          const c = cases.find((x) => x.case_id === e.target.value);
                          setCaseId(e.target.value);
                          setVersionId(c?.current_version_id || "");
                        }}
                      >
                        {cases.map((c) => (
                          <option key={c.case_id} value={c.case_id}>
                            {c.case_id} · {c.subject.name}（{c.subject.ticker}）
                          </option>
                        ))}
                      </select>
                    </label>
                    <label className="field">
                      父版本（默认当前版本）
                      <select value={versionId} onChange={(e) => setVersionId(e.target.value)}>
                        {(selectedCase?.versions || []).map((v) => (
                          <option key={v.version_id} value={v.version_id}>
                            {v.version_id}{v.version_id === selectedCase?.current_version_id ? "（当前）" : "（过期，将被 409 拒绝）"} · {v.question}
                          </option>
                        ))}
                      </select>
                    </label>
                  </div>
                  {versionDetail && (
                    <div className="alert info" style={{ marginTop: 12, marginBottom: 0 }}>
                      父版本 {versionDetail.version_id}：{versionDetail.subject.name} · 截止 {versionDetail.as_of} · {versionDetail.status_labels.research}
                      。当前假设：{Object.keys(versionDetail.assumptions || {}).length ? Object.entries(versionDetail.assumptions).map(([k, v]) => `${k}=${v}`).join("，") : "无"}
                    </div>
                  )}
                </>
              )}

              <div className="main-footer">
                <span className="hint">选择当前版本作为父版本；过期父版本会被后端 409 拒绝。</span>
                <button type="button" className="next-btn step-action" onClick={() => setStep(2)} disabled={!versionDetail}>
                  下一步：调整变化 →
                </button>
              </div>
            </>
          )}

          {step === 2 && versionDetail && (
            <>
              <div className="refresh-changes-scroll">
              <div className="main-title-row">
                <div>
                  <h1 className="main-title">调整变化</h1>
                  <p className="main-sub">只修改需要变化的部分：假设、材料、来源、截止日或单段改写。</p>
                </div>
                <span className="selected-pill">{summaryItems().length} 项变化</span>
              </div>

              <div className="card" style={{ boxShadow: "none", marginBottom: 12 }}>
                <h2>调整用户假设（只改情景，不改事实记录）</h2>
                <div className="grid-2">
                  <label className="field">
                    公司实际成交价较基期变化（%）
                    <input type="number" step="0.01" value={pricePct} onChange={(e) => setPricePct(e.target.value)} placeholder="留空表示沿用父版本" />
                  </label>
                  <label className="field">
                    目标利润（万元）
                    <input type="number" step="0.01" value={targetWan} onChange={(e) => setTargetWan(e.target.value)} placeholder="留空表示沿用父版本" />
                  </label>
                </div>
              </div>

              <div className="card" style={{ boxShadow: "none", marginBottom: 12 }}>
                <h2>新增材料</h2>
                <input type="file" multiple onChange={handleUpload} accept=".txt,.md,.csv,.json,.pdf" />
                {uploadMsg && <p className="muted small">{uploadMsg}</p>}
                {uploads.length > 0 && (
                  <ul className="small">
                    {uploads.map((u) => (
                      <li key={u.material_id}>{u.filename} · <span className="mono">{u.material_id}</span></li>
                    ))}
                  </ul>
                )}
                {versionDetail.subject.market === "DEMO" && (
                  <p className="muted small">
                    提示：DEMO 档案不接受真实上传材料（命名空间隔离）。DEMO 更正公告 MAT-BASE-CORRECTION 可作为增量材料演示：
                    <label className="check-item" style={{ marginTop: 6 }}>
                      <input
                        type="checkbox"
                        checked={addMaterialIds.includes("MAT-BASE-CORRECTION")}
                        onChange={(e) =>
                          setAddMaterialIds((prev) =>
                            e.target.checked ? [...prev, "MAT-BASE-CORRECTION"] : prev.filter((x) => x !== "MAT-BASE-CORRECTION")
                          )
                        }
                      />
                      <span>新增 MAT-BASE-CORRECTION（虚构更正公告：单位变动成本 8 元/件）</span>
                    </label>
                  </p>
                )}
              </div>

              <div className="card" style={{ boxShadow: "none", marginBottom: 12 }}>
                <h2>排除来源（撤销依赖它的数字与文本）</h2>
                {evidenceList.length === 0 ? (
                  <p className="muted small">父版本没有已准入证据。</p>
                ) : (
                  <div className="check-list">
                    {evidenceList.map((c) => (
                      <label className="check-item" key={c.evidence_id}>
                        <input
                          type="checkbox"
                          checked={excludeIds.includes(c.evidence_id)}
                          onChange={(e) =>
                            setExcludeIds((prev) =>
                              e.target.checked ? [...prev, c.evidence_id] : prev.filter((x) => x !== c.evidence_id)
                            )
                          }
                        />
                        <span>
                          <strong>[{c.marker}]</strong> {c.quote}
                          <span className="muted small"> · {c.source_title} · {c.evidence_id}</span>
                        </span>
                      </label>
                    ))}
                  </div>
                )}
              </div>

              <div className="card" style={{ boxShadow: "none", marginBottom: 0 }}>
                <h2>修改截止日 / 单段改写</h2>
                <div className="grid-2">
                  <label className="field">
                    新截止时刻（留空表示不变）
                    <input type="datetime-local" value={asOf} onChange={(e) => setAsOf(e.target.value)} />
                  </label>
                  <label className="field">
                    单段改写 block_id（只重写该段，其余不变）
                    <select value={rewriteBlockId} onChange={(e) => setRewriteBlockId(e.target.value)}>
                      <option value="">不改写</option>
                      {blocks.map((b) => (
                        <option key={b.block_id} value={b.block_id}>
                          {b.block_id} · {b.title || b.kind}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>
              </div>
              </div>

              <div className="main-footer">
                <button type="button" className="btn ghost step-action" onClick={() => setStep(1)}>← 上一步</button>
                <button type="button" className="next-btn step-action" onClick={() => setStep(3)}>下一步：确认更新 →</button>
              </div>
            </>
          )}

          {step === 3 && versionDetail && (
            <>
              <div className="main-title-row">
                <div>
                  <h1 className="main-title">确认更新</h1>
                  <p className="main-sub">确认变化清单后生成新版本；旧版本永久保留、可打开。</p>
                </div>
                <span className="selected-pill">{versionDetail.version_id} → 新版本</span>
              </div>

              <div className="block">
                <div className="block-title">档案与父版本</div>
                <div style={{ fontWeight: 700, fontSize: 15 }}>{versionDetail.subject.name}（{versionDetail.subject.ticker}）</div>
                <div className="muted small">{versionDetail.case_id} · 父版本 {versionDetail.version_id} · 截止 {versionDetail.as_of}</div>
              </div>

              <div className="block">
                <div className="block-title">本次变化（{summaryItems().length} 项）</div>
                {summaryItems().length === 0 ? (
                  <div className="muted small">尚未设置任何变化，请返回上一步调整假设、材料、来源或改写段落。</div>
                ) : (
                  <ul className="small" style={{ margin: "4px 0 0", paddingLeft: 18 }}>
                    {summaryItems().map((s, i) => <li key={i}>{s}</li>)}
                  </ul>
                )}
              </div>

              <div className="main-footer">
                <button type="button" className="btn ghost step-action" onClick={() => setStep(2)}>← 上一步</button>
                <button type="button" className="next-btn" onClick={submit} disabled={submitting}>
                  {submitting ? "正在提交…" : "生成新版本 →"}
                </button>
              </div>
            </>
          )}
        </section>
      </div>
    </div>
  );
}
