"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { api, uploadMaterial } from "../../../lib/api";
import Progress from "../../../components/progress";

const DRAFT_KEY = "finagent-coverage-draft";
function todayCutoff() {
  return new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Shanghai" }).format(new Date()) + "T23:59";
}
const RUN_STAGE = {
  queued: "排队中",
  starting: "准备中",
  scope: "确定范围与计划",
  collect: "获取与准入材料",
  investigate: "自主取证",
  evaluate: "计算与审查",
  commit: "保存版本与结果",
  done: "已完成",
};
const RUN_MODE = { coverage: "基本面分析", verify: "综合分析", refresh: "近期追踪" };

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
  const [uploading,setUploading] = useState(false);
  const [health, setHealth] = useState(null);
  const [step, setStep] = useState(1);
  const [subjectMode, setSubjectMode] = useState("CN");
  const [ticker, setTicker] = useState("");
  const [name, setName] = useState("");
  const [asOf, setAsOf] = useState(todayCutoff);
  const [customTime, setCustomTime] = useState(false);
  const [question, setQuestion] = useState("");
  const [chapters, setChapters] = useState(CHAPTERS.slice(0,3).map((c) => c.id));
  const [collectOnly, setCollectOnly] = useState(false);
  const [uploads, setUploads] = useState([]);
  const [analysisType, setAnalysisType] = useState("fundamental");
  const [archives, setArchives] = useState(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState(null);
  const [uploadMsg, setUploadMsg] = useState(null);
  const [running, setRunning] = useState([]);
  const hydrated = useRef(false);

  useEffect(() => {
    api("/api/health").then(setHealth).catch(() => setError("材料服务暂时不可用，请检查后端连接。"));
  }, []);

  // 切到其它页面再回来时，从 sessionStorage 恢复上次填写的草稿
  useEffect(() => {
    try {
      const raw = window.sessionStorage.getItem(DRAFT_KEY);
      if (raw) {
        const d = JSON.parse(raw);
        if (d && typeof d === "object") {
          if (typeof d.step === "number") setStep(Math.min(3, Math.max(1, d.step)));
          if (d.subjectMode === "CN" || d.subjectMode === "DEMO") setSubjectMode(d.subjectMode);
          if (typeof d.ticker === "string") setTicker(d.ticker);
          if (typeof d.name === "string") setName(d.name);
          if (d.asOf && (d.customTime ?? (d.asOf !== "2026-12-18T15:00"))) {
            setAsOf(d.asOf);
            setCustomTime(true);
          }
          if (typeof d.question === "string") setQuestion(d.question);
          if (Array.isArray(d.chapters)) {
            setChapters(d.chapters.filter((id) => CHAPTERS.some((c) => c.id === id)));
          }
          if (typeof d.collectOnly === "boolean") setCollectOnly(d.collectOnly);
          if (Array.isArray(d.uploads)) setUploads(d.uploads);
          if (d.analysisType === "tracking") {
            setAnalysisType("tracking");
            setStep(1);
          } else if (d.analysisType === "fundamental" || d.depth === "deep" || d.depth === "standard") {
            setAnalysisType("fundamental");
          }
        }
      }
    } catch {
      /* 草稿损坏时忽略，使用初始值 */
    }
    hydrated.current = true;
  }, []);

  useEffect(() => {
    if (!hydrated.current) return;
    try {
      window.sessionStorage.setItem(
        DRAFT_KEY,
        JSON.stringify({ step, subjectMode, ticker, name, asOf, customTime, question, chapters, collectOnly, uploads, analysisType })
      );
    } catch {
      /* 存储不可用时忽略 */
    }
  }, [step, subjectMode, ticker, name, asOf, customTime, question, chapters, collectOnly, uploads, analysisType]);

  // 追踪近况需要已有基准研报：切到追踪近况时读取可选档案
  useEffect(() => {
    if (analysisType !== "tracking" || archives !== null) return;
    api("/api/cases")
      .then((d) => setArchives((d.cases || []).filter((c) => c.current_version_id)))
      .catch(() => setArchives([]));
  }, [analysisType, archives]);

  // 轮询正在运行的任务，回到本页也能看到进度入口
  useEffect(() => {
    let alive = true;
    const load = () =>
      api("/api/runs")
        .then((d) => {
          if (!alive) return;
          setRunning((d.runs || []).filter((r) => r.status === "queued" || r.status === "running"));
        })
        .catch(() => {});
    load();
    const timer = setInterval(load, 5000);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, []);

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
    setStep(3);
  }
  function toggleChapter(id) {
    setChapters((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
    setCollectOnly(false);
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
        if (r.status === "parsed") {
          const receivedAt = Date.now();
          setUploads((prev) => [...prev, { ...r, receivedAt }]);
        }
      } catch (err) {
        results.push({ filename: f.name, status: "rejected", reason: err.message });
      }
    }
    setUploadMsg(results.filter(r => r.status !== "parsed").map(r => `${r.filename}：未通过（${r.reason}）`).join("；"));
    setUploading(false);
    e.target.value = "";
  }

  function validateStep1() {
    if (!collectOnly && chapters.length === 0) return "至少选择一个章节，或在确认页勾选“只收集材料”。";
    return null;
  }

  function validateStep2() {
    if (!ticker.trim()) return "请填写证券代码。";
    if (!name.trim()) return "请填写公司名称。";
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
    const material_ids = uploads.map((u) => u.material_id);
    const payload = {
      mode: "coverage",
      subject: { market: subjectMode, ticker: ticker.trim(), name: name.trim() },
      as_of: `${asOf.length === 16 ? asOf : asOf.slice(0, 16)}:00+08:00`,
      chapters: CHAPTERS.filter((c) => chapters.includes(c.id)).map((c) => c.id),
      collect_only: collectOnly,
      material_ids,
      depth: analysisType === "fundamental" ? "deep" : "standard",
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
  const locked = uploading || submitting;
  return (
    <div className="desk">
      {running.length > 0 && (
        <div className="coverage-running" role="status">
          <div className="coverage-running-text">
            <span className="coverage-running-dot" aria-hidden="true" />
            <span>
              后台有研究正在进行：
              {running.map((r) => `${r.run_id} · ${RUN_MODE[r.mode] || r.mode} · ${RUN_STAGE[r.stage] || r.stage}`).join("；")}
              （切走页面不会中断）
            </span>
          </div>
          <Link className="btn small" href={`/runs/${running[0].run_id}?case_id=${running[0].case_id}`}>
            查看运行进度 →
          </Link>
        </div>
      )}
      <Progress step={step} back={locked ? null : n => {setStep(n);setError(null)}} subject={step>1 ? subjectLabel : ""}/>
      {error && <div role="alert" className="alert error">{error}</div>}
      <section className="slab">
        {step === 1 && <>
          <div className="settings" style={{ marginBottom: 14 }}>
            <div>分析类型 <div className="switches">
              {[["fundamental","基本面分析"],["tracking","追踪近况"]].map(([v,label])=><button key={v} aria-pressed={analysisType===v} onClick={()=>setAnalysisType(v)}>{label}</button>)}
            </div></div>
          </div>
          {analysisType === "fundamental" ? (
            <>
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
              </div>
            </>
          ) : (
            <div className="block">
              <div className="block-title">追踪近况 · skills4.0 近期追踪</div>
              <p className="muted small" style={{ marginTop: 0, lineHeight: 1.8 }}>
                追踪近况以已有基本面研报为基准，调用近期追踪模块与 skills4.0：
                采集最近 14 个自然日（约 10 个交易日）的公司公告、业绩预告、盘中异动、行业产业与政策资讯（保留时间戳与原文链接），
                按 R0 / R1 生成券商个股点评式《近期简报》，并过 R01—R10 门禁；不改写基本面、不重做估值。
              </p>
              {archives === null && <p className="muted small">正在读取已有研报档案…</p>}
              {archives !== null && archives.length === 0 && (
                <p className="muted small">
                  还没有可用于追踪的基准研报（需当前版本）。请先切回「基本面分析」完成一次研报，再来追踪近况。
                </p>
              )}
              {archives !== null && archives.length > 0 && (
                <div className="choices" style={{ marginTop: 8 }}>
                  {archives.map((c) => (
                    <Link
                      key={c.case_id}
                      href={`/new/refresh?case_id=${c.case_id}&autostart=1`}
                      style={{ textDecoration: "none" }}
                    >
                      <label style={{ cursor: "pointer" }}>
                        <span>
                          <b>{c.subject.name}（{c.subject.ticker}）</b>
                          <small>{c.case_id} · 基准 {c.current_version_id} · 点击进入近期追踪并自动生成简报 →</small>
                        </span>
                      </label>
                    </Link>
                  ))}
                </div>
              )}
            </div>
          )}
        </>}
        {step===2 && <>
              <div className="grid-2">
                <label className="field">
                  市场
                  <select
                    value={subjectMode}
                    onChange={(e) => {
                      setSubjectMode(e.target.value);
                      setTicker("");
                      setName("");
                      setUploads([]);
                      setUploadMsg(null);
                    }}
                  >
                    <option value="CN">A 股市场</option>
                    <option value="US" disabled>美股市场（暂未接入）</option>
                  </select>
                </label>
                <div className="grid-2">
                  <label className="field">
                    证券代码
                    <input
                      type="text"
                      value={ticker}
                      onChange={(e) => {
                        if (e.target.value !== ticker) {
                          setUploads([]);
                          setUploadMsg(null);
                        }
                        setTicker(e.target.value);
                      }}
                      placeholder="如 600176"
                    />
                  </label>
                  <label className="field">
                    公司名称
                    <input type="text" value={name} onChange={(e) => setName(e.target.value)} placeholder="如 中国巨石" />
                  </label>
                </div>
                <label className="field">
                  研究截止时刻
                  <input type="datetime-local" value={asOf} onChange={(e) => { setCustomTime(true); setAsOf(e.target.value); }} required />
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
              {health && !health.llm?.enabled && (
                <div className="alert warn" style={{ marginTop: 12, marginBottom: 0 }}>
                  当前未配置模型密钥：研究将返回服务限制并登记缺口。
                </div>
              )}
        </>}
        {step===3 && <>
          <p>分析类型：基本面分析 · 写作规则依据 Skill 2.4</p>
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
                    {uploads.length === 0
                      ? "自动查询财务三表、巨潮公告原文和卖方研报题录"
                      : `自动查询三表、公告与研报，另有 ${uploads.length} 份补充材料`}
                  </div>
                  <div className="muted small">按研究截止时间筛选，优先读取定期报告及近 90 天公告，最多 40 份 PDF。扫描件或下载失败的公告仅保留题录。</div>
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

              <div className="block" style={{ marginTop: 12 }}>
                <div className="block-title">补充材料（可选）</div>
                <p className="muted small">缺失的公告或卖方研报原文可在此补传 · TXT / MD / CSV / JSON / PDF，每份不超过 10 MB</p>
                <input aria-label="上传材料" disabled={locked} type="file" multiple onChange={handleUpload} accept=".txt,.md,.csv,.json,.pdf"/>
                {uploadMsg && <p role="status">{uploadMsg}</p>}
                {uploads.some(u => u.receivedAt > Date.parse(asOf.slice(0, 16) + ":00+08:00")) && (
                  <p className="alert warn" role="alert">研究截止时间早于文件上传完成时间。系统按上传时间筛选补充材料，晚于截止时间的文件会被排除。如需使用，请点“上一步”调整研究截止时间，已上传文件会保留。</p>
                )}
                {uploads.map(u=><div className="row" key={u.material_id}>{u.filename} · {u.parsed_rows > 0 ? `已解析 ${u.parsed_rows} 行` : "已解析"}
                  <button className="btn ghost" onClick={()=>setUploads(old=>old.filter(i=>i!==u))}>移除</button>
                </div>)}
              </div>

        </>}
      </section>
      <div className="desk-actions">
        {step>1 && <button className="step-action" disabled={locked} onClick={goBack}>上一步</button>}
        {!(step === 1 && analysisType === "tracking") && (
          <button className={step === 3 && collectOnly ? "forward" : "forward step-action"} disabled={locked || !chapters.length} onClick={step===3?submit:goNext}>
            {submitting?"提交中…":step===3?collectOnly?"收集材料":"生成初稿":step===2?"查询资料":"下一步"}
          </button>
        )}
      </div>
    </div>
  );
}



