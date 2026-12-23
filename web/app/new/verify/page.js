"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { api, uploadMaterial } from "../../../lib/api";
import { WizardSteps } from "../../../components/ui";

const STEPS = [
  { id: "claim", title: "输入观点", sub: "想验证的判断" },
  { id: "subject", title: "选择标的", sub: "公司 / 截止日" },
  { id: "materials", title: "准备材料", sub: "演示材料 / 上传" },
  { id: "assumptions", title: "情景假设", sub: "价格 / 目标利润" },
  { id: "run", title: "验证观点", sub: "证据与反证" },
];

const OUTPUTS = [
  "结论与引用证据",
  "支持证据与反证",
  "缺口与未知变量",
  "情景测算（如设假设）",
  "风险与失效条件",
  "下次核验事件",
];

const SAMPLE_B = {
  subject: { market: "DEMO", ticker: "DEMO01", name: "甲公司" },
  as_of: "2026-12-18T15:00",
  question: "涨价后简化经营利润能否达到230万元？",
  material_ids: ["MAT-BASE"],
  price_change_pct: "5",
  target_wan: "230",
};

const SAMPLE_A = {
  subject: { market: "DEMO", ticker: "DEMO02", name: "乙公司" },
  as_of: "2026-12-18T15:00",
  question: "电子布涨价10%后，乙公司利润是否也会增长10%？",
  material_ids: ["MAT-A-NOTICE", "MAT-A-REPORT"],
  price_change_pct: "",
  target_wan: "",
};

export default function VerifyPage() {
  const router = useRouter();
  const [health, setHealth] = useState(null);
  const [step, setStep] = useState(1);
  const [subjectMode, setSubjectMode] = useState("DEMO");
  const [ticker, setTicker] = useState("DEMO01");
  const [name, setName] = useState("甲公司");
  const [asOf, setAsOf] = useState("2026-12-18T15:00");
  const [question, setQuestion] = useState(SAMPLE_B.question);
  const [selectedMaterials, setSelectedMaterials] = useState(["MAT-BASE"]);
  const [uploads, setUploads] = useState([]);
  const [pricePct, setPricePct] = useState("5");
  const [targetWan, setTargetWan] = useState("230");
  const [depth, setDepth] = useState("standard");
  const [quantRequested, setQuantRequested] = useState(false);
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

  function applySample(sample) {
    setSubjectMode("DEMO");
    setTicker(sample.subject.ticker);
    setName(sample.subject.name);
    setAsOf(sample.as_of);
    setQuestion(sample.question);
    setSelectedMaterials(sample.material_ids);
    setPricePct(sample.price_change_pct);
    setTargetWan(sample.target_wan);
    setStep(1);
    setError(null);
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
    if (question.trim().length < 2) return "请写下要验证的观点或问题（至少 2 个字）。";
    return null;
  }

  function validateStep2() {
    if (!ticker.trim()) return "请填写证券代码。";
    if (subjectMode !== "DEMO" && !name.trim()) return "请填写公司名称。";
    if (!asOf) return "请设定研究截止时刻。";
    return null;
  }

  function buildPayload() {
    const assumptions = {};
    if (pricePct !== "") {
      const pct = Number(pricePct);
      if (Number.isNaN(pct)) throw new Error("价格变化假设必须是数字");
      assumptions.price_change = String(pct / 100);
    }
    if (targetWan !== "") {
      const target = Number(targetWan);
      if (Number.isNaN(target)) throw new Error("目标利润必须是数字");
      assumptions.target_profit_cny = String(target * 10000);
    }
    const material_ids = [...selectedMaterials, ...uploads.map((u) => u.material_id)];
    return {
      mode: "verify",
      subject: { market: subjectMode, ticker: ticker.trim(), name: name.trim() },
      as_of: `${asOf.length === 16 ? asOf : asOf.slice(0, 16)}:00+08:00`,
      question: question.trim(),
      material_ids,
      depth,
      assumptions,
      quant_requested: quantRequested,
    };
  }

  async function submit() {
    setError(null);
    const msg = validateStep1() || validateStep2();
    if (msg) {
      setError(msg);
      return;
    }
    let payload;
    try {
      payload = buildPayload();
    } catch (err) {
      setError(err.message);
      return;
    }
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
              <span className="side-label">输出要点</span>
              <span className="side-link" style={{ cursor: "default" }}>固定</span>
            </div>
            <div className="side-chapters">
              {OUTPUTS.map((t) => (
                <label className="side-check" key={t}>
                  <input type="checkbox" checked readOnly />
                  <span>{t}</span>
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
            <p className="side-hint">事实、情景与缺口分开标注；未准入证据不进入结论。</p>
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
              {submitting ? "提交中…" : "验证观点"}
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
                  <h1 className="main-title">输入你的观点</h1>
                  <p className="main-sub">写下想验证的判断或问题；系统会拆成可证伪假设，并区分已披露事实与情景计算。</p>
                </div>
                <span className="selected-pill">观点验证</span>
              </div>
              <label className="field">
                用户观点 / 问题
                <textarea
                  style={{ minHeight: 140 }}
                  value={question}
                  onChange={(e) => setQuestion(e.target.value)}
                  placeholder="例如：涨价后简化经营利润能否达到 230 万元？"
                />
              </label>
              <div className="row" style={{ marginTop: 12 }}>
                <span className="muted small">快速填入示例：</span>
                <button type="button" className="btn small" onClick={() => applySample(SAMPLE_B)}>样本 B（甲公司 · 250 万元达标）</button>
                <button type="button" className="btn small" onClick={() => applySample(SAMPLE_A)}>样本 A（乙公司 · 调价函不等于利润增长）</button>
              </div>
              <div className="main-footer">
                <span className="hint">观点越具体，越容易拆出可证伪假设与失效条件。</span>
                <button type="button" className="next-btn step-action" onClick={goNext}>下一步：选择标的 →</button>
              </div>
            </>
          )}

          {step === 2 && (
            <>
              <div className="main-title-row">
                <div>
                  <h1 className="main-title">选择标的</h1>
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
                        <option key={c.ticker} value={c.ticker}>{c.ticker} · {c.name}</option>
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
              </div>
              {subjectMode !== "DEMO" && health && !health.llm?.enabled && (
                <div className="alert warn" style={{ marginTop: 12, marginBottom: 0 }}>
                  当前未配置模型密钥：真实公司研究将返回服务限制并登记缺口；可在首页改用 DEMO 演示公司。
                </div>
              )}
              <div className="main-footer">
                <button type="button" className="btn ghost step-action" onClick={goBack}>← 上一步</button>
                <button type="button" className="next-btn step-action" onClick={goNext}>下一步：准备材料 →</button>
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
                <span className="selected-pill">已选 {selectedMaterials.length + uploads.length} 份材料</span>
              </div>
              {subjectMode === "DEMO" ? (
                <>
                  <p className="muted small" style={{ marginTop: 0 }}>
                    勾选本次研究允许使用的虚构演示材料；未勾选的材料不会被检索。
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
                <button type="button" className="btn ghost step-action" onClick={goBack}>← 上一步</button>
                <button type="button" className="next-btn step-action" onClick={goNext}>下一步：情景假设 →</button>
              </div>
            </>
          )}

          {step === 4 && (
            <>
              <div className="main-title-row">
                <div>
                  <h1 className="main-title">情景假设</h1>
                  <p className="main-sub">用户假设只用于情景测算，不会写成已发生事实；全部留空则只做证据验证。</p>
                </div>
                <span className="selected-pill">{depth === "deep" ? "深度档" : "简约档"}</span>
              </div>

              <div className="grid-2">
                <label className="field">
                  公司实际成交价较基期变化（%）
                  <input type="number" step="0.01" value={pricePct} onChange={(e) => setPricePct(e.target.value)} placeholder="留空表示不设定" />
                </label>
                <label className="field">
                  目标利润（万元）
                  <input type="number" step="0.01" value={targetWan} onChange={(e) => setTargetWan(e.target.value)} placeholder="留空表示不设目标" />
                </label>
              </div>

              <div className="block" style={{ marginTop: 14 }}>
                <div className="block-title">本次验证设置</div>
                <div style={{ fontSize: 13 }}>观点：{question.trim() || "（未填写）"}</div>
                <div className="muted small">标的：{subjectLabel || "未填写"} · 截止 {asOf?.replace("T", " ")} · 材料 {selectedMaterials.length + uploads.length} 份</div>
              </div>

              <label className="check-item">
                <input type="checkbox" checked={quantRequested} onChange={(e) => setQuantRequested(e.target.checked)} />
                <span>
                  <strong>历史量化验证</strong>：请求量化端口验证（当前默认关闭，仅记录 disabled 原因，不伪造结果）。
                </span>
              </label>

              <div className="main-footer">
                <button type="button" className="btn ghost step-action" onClick={goBack}>← 上一步</button>
                <button type="button" className="next-btn" onClick={submit} disabled={submitting}>
                  {submitting ? "正在提交…" : "开始验证观点 →"}
                </button>
              </div>
            </>
          )}
        </section>
      </div>
    </div>
  );
}
