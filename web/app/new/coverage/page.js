"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { api, uploadMaterial } from "../../../lib/api";
import Progress from "../../../components/progress";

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

export default function CoveragePage() {
  const router = useRouter();
  const [guide,setGuide] = useState("2.0");
  const [kind,setKind] = useState("");
  const [uploading,setUploading] = useState(false);
  const [health, setHealth] = useState(null);
  const [step, setStep] = useState(1);
  const [subjectMode, setSubjectMode] = useState("DEMO");
  const [ticker, setTicker] = useState("DEMO01");
  const [name, setName] = useState("甲公司");
  const [asOf, setAsOf] = useState("2026-12-18T15:00");
  const [question, setQuestion] = useState("");
  const [chapters, setChapters] = useState(CHAPTERS.slice(0,3).map((c) => c.id));
  const [collectOnly, setCollectOnly] = useState(false);
  const [selectedMaterials, setSelectedMaterials] = useState([]);
  const [uploads, setUploads] = useState([]);
  const [depth, setDepth] = useState("standard");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState(null);
  const [uploadMsg, setUploadMsg] = useState(null);

  useEffect(() => {
    api("/api/health").then(setHealth).catch(() => setError("材料服务暂时不可用，请检查后端连接。"));
  }, []);

  useEffect(() => {
    setSelectedMaterials([]);
    setUploads([]);
    setUploadMsg(null);
    setKind("");
  }, [ticker, subjectMode]);

  const demoMaterials = (health?.demo_materials || []).filter(m => m.company === ticker);
  const demoCompanies = health?.demo_companies || {};

  function pickCompany(t) {
    setTicker(t);
    setName(demoCompanies[t]?.name || "");
  }

  function selectAllChapters() {
    setChapters(CHAPTERS.map((c) => c.id));
    setCollectOnly(false);
  }

  function clearChapters() {
    setChapters([]);
    setCollectOnly(false);
  }

  function quickConfirm() {
    const msg = validateStep1();
    if (msg) return setError(msg);
    setError(null);
    setStep(4);
  }
  function toggleChapter(id) {
    setChapters((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
    setCollectOnly(false);
  }

  function toggleMaterial(mid) {
    setSelectedMaterials((prev) => (prev.includes(mid) ? prev.filter((x) => x !== mid) : [...prev, mid]));
  }

  async function handleUpload(e) {
    const files = Array.from(e.target.files || []);
    if (!files.length) return;
    setUploading(true);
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
    setUploading(false);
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

  const subjectLabel = ticker + " · " + name;
  const types = {annual_report:"年报", announcement:"公告", transcript:"活动记录", industry_notice:"行业调价函"};
  const locked = uploading || submitting;
  return (
    <div className="desk">
      <Progress step={step} back={locked ? null : n => {setStep(n);setError(null)}} subject={step>1 ? subjectLabel : ""}/>
      {error && <div role="alert" className="alert error">{error}</div>}
      <section className="slab">
        {step === 1 && <>
          <div className="scope-label"><span className="tag">研究范围</span></div>
          <div className="choices">
            {CHAPTERS.map(c => <label key={c.id}>
              <input type="checkbox" checked={chapters.includes(c.id)} onChange={()=>toggleChapter(c.id)}/>
              <span><b>{c.title.slice(2)}</b><small>{c.desc}</small></span>
            </label>)}
          </div>
          <div className="quick-actions" aria-label="快捷操作">
            <span>快捷操作</span>
            <button type="button" onClick={selectAllChapters}>全选章节</button>
            <button type="button" onClick={clearChapters}>清空章节</button>
            <button type="button" onClick={quickConfirm}>快速生成</button>
          </div>          <div className="settings">
            <div>整篇详略 <div className="switches">
              {[["deep","深度"],["standard","简洁"]].map(([v,label])=><button key={v} aria-pressed={depth===v} onClick={()=>setDepth(v)}>{label}</button>)}
            </div></div>
            <div>写作指南 <div className="switches">
              {["1.0","2.0"].map(v=><button key={v} aria-pressed={guide===v} onClick={()=>setGuide(v)}>{v}</button>)}
            </div></div>
          </div>
        </>}
        {step===2 && <>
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
        </>}
        {step===3 && <>
          {subjectMode==="DEMO" ? <>
            <div className="row between"><strong>虚构演示材料 · {name}</strong>
              <select aria-label="材料类型" value={kind} onChange={e=>setKind(e.target.value)}>
                <option value="">全部类型</option>
                {[...new Set(demoMaterials.map(m=>m.doc_type))].map(t=><option key={t} value={t}>{types[t]||t}</option>)}
              </select>
            </div>
            <p className="muted">未勾选时使用该公司全部常规演示材料。筛选仅改变列表显示。</p>
            {demoMaterials.filter(m=>!kind||m.doc_type===kind).map(m=>
              <label className="check-item" key={m.material_id}>
                <input type="checkbox" checked={selectedMaterials.includes(m.material_id)} onChange={()=>toggleMaterial(m.material_id)}/>
                {m.title} · {types[m.doc_type]||m.doc_type}
              </label>)}
          </> : <p>暂未接入自动推荐。请上传研报或财报，上传时间视为披露时间，晚于研究截止时刻的材料无法采用。</p>}
          <p>上传补充材料 · TXT / MD / CSV / JSON / PDF，每份不超过 10 MB</p>
          <input aria-label="上传材料" disabled={locked} type="file" multiple onChange={handleUpload} accept=".txt,.md,.csv,.json,.pdf"/>
          <p role="status">{uploadMsg}</p>
          {uploads.map(u=><div key={u.material_id}>{u.filename} · {u.parsed_rows} 行
            <button className="btn ghost" onClick={()=>setUploads(old=>old.filter(i=>i!==u))}>移除</button>
          </div>)}
        </>}
        {step===4 && <>
          <p>{depth==="deep"?"深度":"简洁"} · 写作指南 {guide} · {guide==="2.0"?"驱动因素、反证和验证条件":"事实与主要观点"}（仅供阅读参考，不改变生成设置）</p>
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

        </>}
      </section>
      <div className="desk-actions">
        {step>1 && <button className="step-action" disabled={locked} onClick={goBack}>上一步</button>}
        <button className={step === 4 && collectOnly ? "forward" : "forward step-action"} disabled={locked || !chapters.length} onClick={step===4?submit:goNext}>
          {submitting?"提交中…":step===4?collectOnly?"收集材料":"生成初稿":step===2?"查询资料":"下一步"}
        </button>
      </div>
    </div>
  );
}



