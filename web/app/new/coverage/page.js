"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { api, uploadMaterial } from "../../../lib/api";
import { WizardSteps } from "../../../components/ui";

const CHAPTERS = [
  {
    id: "company",
    title: "一、公司质地与竞争格局",
    desc: "公司做什么、如何赚钱、竞争力来自哪里。",
  },
  {
    id: "thesis",
    title: "二、投资逻辑、增长驱动与预期差",
    desc: "增长驱动、关键变量与市场预期。",
  },
  {
    id: "financials",
    title: "三、财务验证与估值定位",
    desc: "财务表现与估值框架。",
  },
  {
    id: "risks",
    title: "四、风险因素",
    desc: "可能影响研究判断的短期与中期风险。",
  },
  {
    id: "conclusion",
    title: "五、核心结论",
    desc: "核心观点与需要持续跟踪的问题。",
  },
];

const STEPS = [
  { id: "output", title: "选定产出", sub: "章节 + 档位" },
  { id: "subject", title: "输入标的", sub: "公司 / 代码" },
  { id: "materials", title: "准备材料", sub: "演示材料 / 上传" },
  { id: "confirm", title: "确认生成", sub: "检查设置" },
  { id: "run", title: "产出研报", sub: "可溯源初稿" },
];

export default function CoveragePage() {
  const router = useRouter();
  const [health, setHealth] = useState(null);
  const [step, setStep] = useState(1);
  const [subjectMode, setSubjectMode] = useState("DEMO");
  const [ticker, setTicker] = useState("DEMO01");
  const [name, setName] = useState("甲公司");
  const [asOf, setAsOf] = useState("2026-12-18T15:00");
  const [question, setQuestion] = useState("");
  const [chapters, setChapters] = useState(CHAPTERS.map((c) => c.id));
  const [collectOnly, setCollectOnly] = useState(false);
  const [selectedMaterials, setSelectedMaterials] = useState([]);
  const [uploads, setUploads] = useState([]);
  const [depth, setDepth] = useState("standard");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState(null);
  const [uploadMsg, setUploadMsg] = useState(null);

  useEffect(() => {
    api("/api/health").then(setHealth).catch(() => {});
  }, []);

  const demoMaterials = health?.demo_materials || [];
  const demoCompanies = health?.demo_companies || {};

  function pickCompany(t) {
    setTicker(t);
    setName(demoCompanies[t]?.name || "");
  }

  function toggleChapter(id) {
    setChapters((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
    setCollectOnly(false);
  }

  function toggleMaterial(mid) {
    setSelectedMaterials((prev) => (prev.includes(mid) ? prev.filter((x) => x !== mid) : [...prev, mid]));
  }

  function handleSideTicker(value) {
    setTicker(value);
    if (subjectMode === "DEMO" && value && !/^DEMO/i.test(value)) {
      setSubjectMode("CN");
      setName("");
    }
  }

  async function handleUpload(e) {
    const files = Array.from(e.target.files || []);
    if (!files.length) return;
    setUploadMsg("上传解析中…");
    const results = [];
    for (const f of files) {
      try {
        const r = await uploadMaterial(f);
        results.push(r);
        if (r.status === "parsed") setUploads((prev) => [...prev, r]);
      } catch (err) {
        results.push({ filename: f.name, status: "rejected", reason: err.message });
      }
    }
    setUploadMsg(results.map((r) => `${r.filename}：${r.status === "parsed" ? "已解析" : `未通过（${r.reason}）`}`).join("；"));
    e.target.value = "";
  }

  function validateStep1() {
    if (!collectOnly && chapters.length === 0) return "至少选择一个章节，或在确认页勾选“只收集材料”。";
    return null;
  }

  function validateStep2() {
    if (!ticker.trim()) return "请填写证券代码。";
    if (subjectMode !== "DEMO" && !name.trim()) return "请填写公司名称。";
    if (!asOf) return "请设定研究截止时刻。";
    return null;
  }

  function goNext() {
    setError(null);
    if (step === 1) {
      const msg = validateStep1();
      if (msg) return setError(msg);
      return setStep(2);
    }
    if (step === 2) {
      const msg = validateStep2();
      if (msg) return setError(msg);
      return setStep(3);
    }
    if (step === 3) return setStep(4);
  }

  function goBack() {
    setError(null);
    setStep((s) => Math.max(1, s - 1));
  }

  async function submit() {
    setError(null);
    const msg = validateStep1() || validateStep2();
    if (msg) {
      setError(msg);
      return;
    }
    const material_ids = [...selectedMaterials, ...uploads.map((u) => u.material_id)];
    const payload = {
      mode: "coverage",
      subject: { market: subjectMode, ticker: ticker.trim(), name: name.trim() },
      as_of: `${asOf.length === 16 ? asOf : asOf.slice(0, 16)}:00+08:00`,
      chapters: CHAPTERS.filter((c) => chapters.includes(c.id)).map((c) => c.id),
      collect_only: collectOnly,
      material_ids,
      depth,
    };
    if (question.trim()) payload.question = question.trim();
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

  function sideCta() {
    if (step < 4) {
      const msg = validateStep1() || (step >= 2 ? validateStep2() : null);
      if (msg) {
        setError(msg);
        return;
      }
      setError(null);
      setStep(4);
      return;
    }
    submit();
  }

  const selectedCount = collectOnly ? 0 : chapters.length;
  const subjectLabel = subjectMode === "DEMO" ? `${ticker} · ${name}` : `${name}（${subjectMode}:${ticker}）`;

  return (
    <div>
      <WizardSteps steps={STEPS} current={submitting ? 5 : step} onSelect={(n) => setStep(n)} />

      {error && <div className="alert error">{error}</div>}

      <div className="workspace">
        {/* ------------------------------ 左侧栏 ------------------------------ */}
        <aside className="side-card">
          <div className="side-section">
            <div className="side-head">
              <span className="side-label">大章节</span>
              <button
                type="button"
                className="side-link"
                onClick={() => setChapters(chapters.length === CHAPTERS.length ? [] : CHAPTERS.map((c) => c.id))}
              >
                {chapters.length === CHAPTERS.length ? "清空" : "全选"}
              </button>
            </div>
            <div className="side-chapters">
              {CHAPTERS.map((c) => (
                <label className="side-check" key={c.id}>
                  <input type="checkbox" checked={chapters.includes(c.id)} disabled={collectOnly} onChange={() => toggleChapter(c.id)} />
                  <span>{c.title}</span>
                </label>
              ))}
            </div>
          </div>

          <div className="side-section">
            <div className="side-head">
              <span className="side-label">详细档位</span>
            </div>
            <div className="side-options">
              <button type="button" className={`side-option ${depth === "deep" ? "active" : ""}`} onClick={() => setDepth("deep")}>
                <strong>深度</strong>
                <span>更多背景与分析</span>
              </button>
              <button type="button" className={`side-option ${depth === "standard" ? "active" : ""}`} onClick={() => setDepth("standard")}>
                <strong>简约</strong>
                <span>突出研究要点</span>
              </button>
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
            <p className="side-hint">生成时使用 Skill 2.4 写作规则；来源台账与门禁在导出时真实校验，初稿仅供人工复核。</p>
          </div>

          <div className="side-section">
            <div className="side-head">
              <span className="side-label">研究标的</span>
            </div>
            <input
              type="text"
              className="side-input"
              value={ticker}
              onChange={(e) => handleSideTicker(e.target.value)}
              placeholder="A 股代码或公司名"
            />
            <button type="button" className="next-btn side-cta" onClick={sideCta} disabled={submitting}>
              {submitting ? "提交中…" : "生成研报"}
            </button>
            <p className="side-hint">输入真实代码（如 600176）会自动切换为真实公司；DEMO 公司使用虚构材料演示。</p>
          </div>
        </aside>

        {/* ------------------------------ 右侧主区 ------------------------------ */}
        <section className="main-card">
          {step === 1 && (
            <>
              <div className="main-title-row">
                <div>
                  <h1 className="main-title">选定产出</h1>
                  <p className="main-sub">选择需要研究的章节和详细档位。</p>
                </div>
                <span className="selected-pill">已选 {selectedCount} / {CHAPTERS.length} 章</span>
              </div>
              <div className="chapter-options">
                {CHAPTERS.map((c) => {
                  const checked = !collectOnly && chapters.includes(c.id);
                  return (
                    <label key={c.id} className={`chapter-option ${checked ? "checked" : ""} ${collectOnly ? "disabled" : ""}`}>
                      <input type="checkbox" checked={checked} disabled={collectOnly} onChange={() => toggleChapter(c.id)} />
                      <span>
                        <span className="ch-title">{c.title}</span>
                        <span className="ch-desc">{c.desc}</span>
                      </span>
                    </label>
                  );
                })}
              </div>
              <div className="main-footer">
                <span className="hint">章节选择可随时调整；没有依据的章节会明确标注“暂不能判断”。</span>
                <button type="button" className="next-btn" onClick={goNext}>
                  下一步：输入标的 →
                </button>
              </div>
            </>
          )}

          {step === 2 && (
            <>
              <div className="main-title-row">
                <div>
                  <h1 className="main-title">输入标的</h1>
                  <p className="main-sub">输入公司名称与代码，设定研究截止时刻（Asia/Shanghai）。</p>
                </div>
                <span className="selected-pill">{subjectMode === "DEMO" ? "DEMO 演示" : "真实公司"}</span>
              </div>
              <div className="grid-2">
                <label className="field">
                  公司来源
                  <select
                    value={subjectMode}
                    onChange={(e) => {
                      const v = e.target.value;
                      setSubjectMode(v);
                      if (v === "DEMO") {
                        const first = Object.values(demoCompanies)[0];
                        pickCompany(first?.ticker || "DEMO01");
                      } else {
                        setTicker("");
                        setName("");
                      }
                    }}
                  >
                    <option value="DEMO">DEMO 演示公司（虚构材料）</option>
                    <option value="CN">真实市场公司（A 股）</option>
                  </select>
                </label>
                {subjectMode === "DEMO" ? (
                  <label className="field">
                    演示公司
                    <select value={ticker} onChange={(e) => pickCompany(e.target.value)}>
                      {Object.values(demoCompanies).map((c) => (
                        <option key={c.ticker} value={c.ticker}>
                          {c.ticker} · {c.name}
                        </option>
                      ))}
                    </select>
                  </label>
                ) : (
                  <div className="grid-2">
                    <label className="field">
                      证券代码
                      <input type="text" value={ticker} onChange={(e) => setTicker(e.target.value)} placeholder="如 600176" />
                    </label>
                    <label className="field">
                      公司名称
                      <input type="text" value={name} onChange={(e) => setName(e.target.value)} placeholder="如 中国巨石" />
                    </label>
                  </div>
                )}
                <label className="field">
                  研究截止时刻
                  <input type="datetime-local" value={asOf} onChange={(e) => setAsOf(e.target.value)} required />
                </label>
                <label className="field">
                  研究关注点（可选）
                  <input
                    type="text"
                    value={question}
                    onChange={(e) => setQuestion(e.target.value)}
                    placeholder="例如：2025 年报经营质量、电子布提价驱动与主要风险"
                  />
                </label>
              </div>
              {subjectMode !== "DEMO" && health && !health.llm?.enabled && (
                <div className="alert warn" style={{ marginTop: 12, marginBottom: 0 }}>
                  当前未配置模型密钥：真实公司研究将返回服务限制并登记缺口；可在首页改用 DEMO 演示公司。
                </div>
              )}
              <div className="main-footer">
                <button type="button" className="btn ghost" onClick={goBack}>← 上一步</button>
                <button type="button" className="next-btn" onClick={goNext}>下一步：准备材料 →</button>
              </div>
            </>
          )}

          {step === 3 && (
            <>
              <div className="main-title-row">
                <div>
                  <h1 className="main-title">准备材料</h1>
                  <p className="main-sub">选择演示材料或上传可定位的真实材料（txt / md / csv / json / pdf，≤10MB）。</p>
                </div>
                <span className="selected-pill">
                  已选 {selectedMaterials.length + uploads.length} 份材料
                </span>
              </div>
              {subjectMode === "DEMO" ? (
                <>
                  <p className="muted small" style={{ marginTop: 0 }}>
                    不勾选时使用该公司全部常规演示材料；DEMO 材料全部虚构，仅用于演示同一业务图。
                  </p>
                  <div className="check-list">
                    {demoMaterials.map((m) => (
                      <label className="check-item" key={m.material_id}>
                        <input type="checkbox" checked={selectedMaterials.includes(m.material_id)} onChange={() => toggleMaterial(m.material_id)} />
                        <span>
                          <strong>{m.title}</strong> <span className="mono muted">{m.material_id}</span>
                          <span className="muted small"> · {demoCompanies[m.company]?.name || m.company} · {m.doc_type} · 虚构</span>
                        </span>
                      </label>
                    ))}
                  </div>
                </>
              ) : (
                <p className="muted small" style={{ marginTop: 0 }}>
                  真实公司请上传可定位的材料；DEMO 虚构材料不能用于真实公司。上传时间即材料披露时间（保守的“当时可知”口径）。
                </p>
              )}
              <div className="section-label">上传自己的材料</div>
              <input type="file" multiple onChange={handleUpload} accept=".txt,.md,.csv,.json,.pdf" />
              {uploadMsg && <p className="muted small">{uploadMsg}</p>}
              {uploads.length > 0 && (
                <ul className="small" style={{ margin: "6px 0 0" }}>
                  {uploads.map((u) => (
                    <li key={u.material_id}>
                      {u.filename} · <span className="mono">{u.material_id}</span> · 已解析
                    </li>
                  ))}
                </ul>
              )}
              <div className="main-footer">
                <button type="button" className="btn ghost" onClick={goBack}>← 上一步</button>
                <button type="button" className="next-btn" onClick={goNext}>下一步：确认设置 →</button>
              </div>
            </>
          )}

          {step === 4 && (
            <>
              <div className="main-title-row">
                <div>
                  <h1 className="main-title">确认并生成研报</h1>
                  <p className="main-sub">检查设置无误后开始研究；生成过程可在进度页查看。</p>
                </div>
                <span className="selected-pill">{depth === "deep" ? "深度档" : "简约档"}</span>
              </div>

              <div className="grid-2">
                <div className="block">
                  <div className="block-title">研究标的</div>
                  <div style={{ fontWeight: 700, fontSize: 15 }}>{subjectLabel || "未填写"}</div>
                  <div className="muted small">截止 {asOf?.replace("T", " ")}（Asia/Shanghai）</div>
                </div>
                <div className="block">
                  <div className="block-title">产出章节</div>
                  <div>{collectOnly ? "只收集材料（不写作、不调用模型）" : CHAPTERS.filter((c) => chapters.includes(c.id)).map((c) => c.title).join("；") || "未选择"}</div>
                </div>
                <div className="block">
                  <div className="block-title">材料</div>
                  <div>
                    {selectedMaterials.length + uploads.length === 0
                      ? subjectMode === "DEMO"
                        ? "使用该公司全部常规演示材料"
                        : "未选择材料（将登记证据缺口）"
                      : `${selectedMaterials.length + uploads.length} 份材料已选择`}
                  </div>
                  <div className="muted small">
                    {[...selectedMaterials, ...uploads.map((u) => u.material_id)].join("、") || "—"}
                  </div>
                </div>
                <div className="block">
                  <div className="block-title">研究关注点</div>
                  <div>{question.trim() || "（未填写，使用默认公司研究问题）"}</div>
                </div>
              </div>

              <label className="check-item" style={{ marginTop: 4 }}>
                <input type="checkbox" checked={collectOnly} onChange={(e) => setCollectOnly(e.target.checked)} />
                <span>
                  <strong>只收集材料</strong>：coverage 的提前结束选项，只交付证据与缺口清单，不写作章节、不调用模型。
                </span>
              </label>

              <div className="main-footer">
                <button type="button" className="btn ghost" onClick={goBack}>← 上一步</button>
                <button type="button" className="next-btn" onClick={submit} disabled={submitting}>
                  {submitting ? "正在提交…" : "开始生成研报 →"}
                </button>
              </div>
            </>
          )}
        </section>
      </div>
    </div>
  );
}
