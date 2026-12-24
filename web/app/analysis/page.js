"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { api, uploadMaterial } from "../../lib/api";
import { directionDisplay } from "../../lib/direction.mjs";
import "./analysis.css";

const DEFAULT_QUESTION = "结合研报截止时刻的基本面与大盘状态，原研报的核心判断是否仍然成立？";

function pct(value, digits = 1) {
  return typeof value === "number" && Number.isFinite(value) ? `${(value * 100).toFixed(digits)}%` : "—";
}

function conclusionText(version) {
  const blocks = version?.blocks || [];
  const conclusion = blocks.find((b) => b.chapter === "conclusion");
  const answer = blocks.find((b) => b.kind === "answer");
  const block = conclusion || answer || blocks[0];
  return block?.text || "";
}

function defaultQuestion(version) {
  const clean = conclusionText(version)
    .replace(/\[E\d+\]/g, "")
    .replace(/\s+/g, " ")
    .trim();
  if (!clean) return DEFAULT_QUESTION;
  const excerpt = clean.length > 220 ? `${clean.slice(0, 220)}…` : clean;
  return `原研报结论摘录：${excerpt}\n请结合研报截止时刻的基本面与大盘状态，判断上述核心判断是否仍然成立，并说明依据、反证与主要风险。`;
}

function dateTime(value) {
  return String(value || "").replace("T", " ").slice(0, 16);
}

export default function AnalysisPage() {
  const router = useRouter();
  const [cases, setCases] = useState(null);
  const [caseId, setCaseId] = useState("");
  const [versionId, setVersionId] = useState("");
  const [versionDetail, setVersionDetail] = useState(null);
  const [outlook, setOutlook] = useState(null);
  const regime = outlook?.market;
  const direction = directionDisplay(regime);
  const [regimeError, setRegimeError] = useState("");
  const [question, setQuestion] = useState(DEFAULT_QUESTION);
  const [pricePct, setPricePct] = useState("");
  const [targetWan, setTargetWan] = useState("");
  const [analysisType, setAnalysisType] = useState("fundamental");
  const [uploads, setUploads] = useState([]);
  const [uploadMsg, setUploadMsg] = useState(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState(null);

  const archives = useMemo(
    () => (cases || []).filter((c) => c.current_version_id),
    [cases]
  );

  useEffect(() => {
    api("/api/cases")
      .then((d) => {
        const list = d.cases || [];
        setCases(list);
        const first = list.find((c) => c.current_version_id);
        if (first) {
          setCaseId(first.case_id);
          setVersionId(first.current_version_id);
        }
      })
      .catch((e) => setError(e.message));
  }, []);

  useEffect(() => {
    if (!caseId || !versionId) {
      setVersionDetail(null);
      return;
    }
    let alive = true;
    setVersionDetail(null);
    api(`/api/cases/${caseId}/versions/${versionId}`)
      .then((d) => {
        if (!alive) return;
        setVersionDetail(d);
        setQuestion(defaultQuestion(d));
      })
      .catch((e) => alive && setError(e.message));
    return () => {
      alive = false;
    };
  }, [caseId, versionId]);

  useEffect(() => {
    if (!versionDetail) {
      setOutlook(null);
      return;
    }
    let alive = true;
    setOutlook(null);
    setRegimeError("");
    api(`/api/cases/${versionDetail.case_id}/versions/${versionDetail.version_id}/investment-view`)
      .then((d) => alive && setOutlook(d))
      .catch((e) => alive && setRegimeError(e.message || "量化状态暂时不可用"));
    return () => {
      alive = false;
    };
  }, [versionDetail]);

  function selectArchive(c) {
    setCaseId(c.case_id);
    setVersionId(c.current_version_id || "");
    setError(null);
    setPricePct("");
    setTargetWan("");
    setUploads([]);
    setUploadMsg(null);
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
    setUploadMsg(
      results
        .map((r) => `${r.filename}：${r.status === "parsed" ? "已解析" : `未通过（${r.reason}）`}`)
        .join("；")
    );
    e.target.value = "";
  }

  function buildPayload() {
    const view = question.trim();
    if (view.length < 2) throw new Error("请写下要验证的观点或问题（至少 2 个字）。");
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
    const subject = versionDetail.subject;
    return {
      mode: "verify",
      reference_report: { case_id: versionDetail.case_id, version_id: versionDetail.version_id },
      subject: { market: subject.market, ticker: subject.ticker, name: subject.name },
      as_of: versionDetail.as_of,
      question: view,
      material_ids: uploads.map((u) => u.material_id),
      depth: "deep",
      assumptions,
      quant_requested: false,
    };
  }

  async function submit() {
    setError(null);
    if (!versionDetail) {
      setError("请先选择一份研报档案。");
      return;
    }
    if (analysisType === "tracking") {
      // 追踪近况不走 verify 流水线，而是进入真正的近期追踪模块（skills4.0：采资讯 + 近期简报）
      router.push(`/new/refresh?case_id=${caseId}&autostart=1`);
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

  const hv = regime?.high_volatility_5d || {};
  const vol = regime?.volatility_20d_ann;
  const dailySwing = typeof vol === "number" ? vol / Math.sqrt(252) : null;
  const conclusion = versionDetail ? conclusionText(versionDetail) : "";
  const citationCount = (versionDetail?.citations || []).length;

  return (
    <section>
      <header className="an-heading">
        <span className="an-kicker">COMPREHENSIVE ANALYSIS · 综合分析</span>
        <h1>综合分析</h1>
        <p>把基本面研报与大盘量化放在一起：验证投资观点 → 形成或更新判断 → 输出时机评估。</p>
      </header>

      {error && (
        <div className="alert error" role="alert" style={{ marginBottom: 12 }}>
          {error}
        </div>
      )}

      {cases !== null && archives.length === 0 && (
        <div className="an-empty">
          <h2>还没有可用的深度研报</h2>
          <p>
            综合分析以已有研报为基准：先完成一次基本面分析，得到可溯源的结论与证据，
            再回到这里结合大盘量化状态验证你的投资观点。
          </p>
          <Link className="next-btn" href="/new/coverage">
            去做基本面分析 →
          </Link>
        </div>
      )}

      {archives.length > 0 && (
        <div className="workspace">
          {/* ------------------------------ 左侧栏 ------------------------------ */}
          <aside className="side-card">
            <div className="side-section">
              <div className="side-head">
                <span className="side-label">选择研究档案</span>
                <span className="side-link" style={{ cursor: "default" }}>{archives.length} 份</span>
              </div>
              <div className="an-archive-list">
                {archives.map((c) => (
                  <button
                    type="button"
                    key={c.case_id}
                    className={`side-option ${c.case_id === caseId ? "active" : ""}`}
                    onClick={() => selectArchive(c)}
                    style={{ textAlign: "left" }}
                  >
                    <strong>{c.subject.name}</strong>
                    <span>
                      {c.case_id} · {c.subject.ticker} · 当前 {c.current_version_id}
                    </span>
                  </button>
                ))}
              </div>
            </div>

            <div className="side-section">
              <div className="side-head">
                <span className="side-label">分析步骤</span>
              </div>
              <ol className="an-steps">
                <li>验证投资观点<small>原判断的依据是否仍然成立</small></li>
                <li>形成或更新判断<small>区分经营变化与短期市场波动</small></li>
                <li>输出时机评估<small>列出依据、风险与待确认条件</small></li>
              </ol>
            </div>

            <div className="side-section">
              <div className="side-head">
                <span className="side-label">分析类型</span>
              </div>
              <div className="side-options">
                <button
                  type="button"
                  className={`side-option ${analysisType === "fundamental" ? "active" : ""}`}
                  onClick={() => setAnalysisType("fundamental")}
                >
                  <strong>基本面分析</strong>
                  <span>复核原研报基本面与证据</span>
                </button>
                <button
                  type="button"
                  className={`side-option ${analysisType === "tracking" ? "active" : ""}`}
                  onClick={() => setAnalysisType("tracking")}
                >
                  <strong>追踪近况</strong>
                  <span>skills4.0 采近 14 天资讯出简报</span>
                </button>
              </div>
            </div>

            <div className="side-section">
              <button
                type="button"
                className="next-btn side-cta"
                onClick={submit}
                disabled={submitting || !versionDetail}
              >
                {submitting ? "提交中…" : analysisType === "tracking" ? "前往生成追踪简报" : "开始综合分析"}
              </button>
              <p className="side-hint">
                {analysisType === "tracking"
                  ? "追踪近况调用近期追踪模块（skills4.0）：采集最近 14 天六通道资讯并生成近期简报，不改写原研报。"
                  : "以所选研报为基准重新取证与验证，不修改原档案；结果保存为新的综合分析档案。"}
              </p>
            </div>
          </aside>

          {/* ------------------------------ 右侧主区 ------------------------------ */}
          <section className="main-card">
            <div className="main-title-row">
              <div>
                <h1 className="main-title">
                  {versionDetail ? `综合分析 · ${versionDetail.subject.name}（${versionDetail.subject.ticker}）` : "综合分析"}
                </h1>
                <p className="main-sub">
                  参考下方研报结论与大盘状态，写下要验证的观点；系统会重新取证，给出支持证据、反证、缺口、风险与失效条件。
                </p>
              </div>
              <span className="selected-pill">
                {versionDetail ? `${versionDetail.case_id} · ${versionDetail.version_id}` : "加载中"}
              </span>
            </div>

            {versionDetail && analysisType === "tracking" && (
              <div className="an-card" style={{ marginTop: 4 }}>
                <div className="an-card-head">
                  <span className="an-card-title">追踪近况 · skills4.0 近期追踪</span>
                  <span className="pill info">近 14 天</span>
                </div>
                <p style={{ marginTop: 0, lineHeight: 1.85 }}>
                  以 {versionDetail.subject.name}（{versionDetail.subject.ticker}，{versionDetail.case_id} ·{" "}
                  {versionDetail.version_id}）为基准，真正进入近期追踪模块：采集最近 14 个自然日（约 10 个交易日）的
                  公司公告、业绩预告、盘中异动、行业产业与政策资讯，按 skills4.0 R0 / R1 生成券商个股点评式《近期简报》，
                  并用 R01—R10 门禁校验。
                </p>
                <ul className="an-outputs">
                  <li><strong>不改写基本面</strong>：只引用基准研报的结论、投资逻辑与风险，不重做估值模型。</li>
                  <li><strong>六通道资讯时间线</strong>：每条资讯保留时间戳、等级（L1—L5）、原文摘录与链接，L4/L5 只作线索。</li>
                  <li><strong>近期简报</strong>：事件 / 投资要点 ▌（含逻辑复核逐条 强化·中性·证伪）/ 基本数据 / 盈利预测与估值 / 信息来源。</li>
                </ul>
                <div className="an-cta-row">
                  <button type="button" className="next-btn" onClick={submit}>
                    前往近期追踪生成简报 →
                  </button>
                  <span className="muted small">将在「近期追踪」页自动开始采集并生成，约 1 分钟。</span>
                </div>
              </div>
            )}

            {versionDetail && analysisType === "fundamental" && (
              <>
                <div className="an-grid">
                  <div className="an-card">
                    <div className="an-card-head">
                      <span className="an-card-title">基本面结论（来自该研报）</span>
                      <span className="pill neutral">
                        {versionDetail.status_labels?.research || versionDetail.research_status || "—"}
                      </span>
                    </div>
                    <p className="an-quote">{conclusion || "该版本没有结论文本。"}</p>
                    <div className="an-meta">
                      <span>截止 {dateTime(versionDetail.as_of)}</span>
                      <span>已准入证据 {citationCount} 条</span>
                      <span>结论摘录已带入下方观点框，可修改</span>
                      <Link href={`/cases/${versionDetail.case_id}?version=${versionDetail.version_id}`}>
                        查看完整研报 →
                      </Link>
                    </div>
                  </div>

                  <div className="an-card">
                    <div className="an-card-head">
                      <span className="an-card-title">量化状态 · 沪深300</span>
                      {regime && (
                        <span className={`pill ${regime.status === "ok" ? "ok" : "warn"}`}>
                          {regime.status === "ok" ? "可用" : "数据滞后"}
                        </span>
                      )}
                    </div>
                    {regime ? (
                      <>
                        <div className="an-kv">
                          <div>
                            <span>当前趋势</span>
                            <strong>{regime.trend || "—"}</strong>
                            <small>已持续 {regime.trend_days ?? "—"} 个交易日</small>
                          </div>
                          <div>
                            <span>波动档位</span>
                            <strong>{regime.risk_20d || "—"}</strong>
                            <small>已持续 {regime.risk_days ?? "—"} 个交易日</small>
                          </div>
                          <div>
                            <span>20 日年化波动</span>
                            <strong>{pct(vol)}</strong>
                            <small>{dailySwing !== null && `平均每天上下晃约 ${pct(dailySwing)}`}</small>
                          </div>
                          <div>
                            <span>未来一周大幅波动概率</span>
                            <strong>{pct(hv.probability)}</strong>
                            <small>只说明会不会颠，不含涨跌方向</small>
                          </div>
                          <div>
                            <span>10 日上涨概率 · 参考</span>
                            <strong>{direction ? direction.up + " · " + direction.label : "—"}</strong>
                            <small>{direction ? "历史基准 " + direction.baseline + "，相差 " + direction.gap : "无同期方向结果"}</small>
                          </div>
                        </div>
                        <div className="an-meta">
                          <span>数据截至 {String(regime.actual_as_of || "").slice(0, 10) || "—"}</span>
                          {regime.status !== "ok" && <span>未覆盖研报截止日，仅作历史背景</span>}
                          <Link href="/quant">查看量化分析 →</Link>
                        </div>
                      </>
                    ) : regimeError ? (
                      <p className="muted small">量化状态暂时不可用：{regimeError}</p>
                    ) : (
                      <p className="muted small">正在读取大盘量化状态…</p>
                    )}
                    <p className="an-hint">
                      方向模型比较 T+11 与 T+1 的指数收盘价。历史优势未达统计显著，不能推导个股方向。
                    </p>
                  </div>
                </div>

                <div className="an-section">
                  {outlook && (
                    <section className="an-card" style={{ marginBottom: 16 }}>
                      <strong>原研报观点摘录 · 研报时点（脚本生成）</strong>
                      <p className="an-hint" style={{ marginTop: 4 }}>
                        以下经营依据、风险线索与时机描述由脚本从原研报摘录，不是模型新生成的观点；综合分析会在此基础上重新取证并结合下方量化状态给出判断。
                      </p>
                      <p>{outlook.stance}</p>
                      {outlook.facts.map(f => <div key={f.claim_id}>
                        <b>{f.role === "risk" ? "风险线索" : "经营依据"}</b> · {f.text}
                        <div className="an-hint">{f.claim_id} · 原报告 {f.evidence_ids.length} 条引用</div>
                      </div>)}
                      <div>{outlook.timing}</div>
                      {outlook.next_check && <div>下次核验 · {outlook.next_check}</div>}
                      <p className="an-hint">{outlook.boundary}</p>
                    </section>
                  )}
                  <h2>1 · 验证投资观点</h2>
                  <label className="field">
                    要验证的观点 / 问题
                    <textarea
                      style={{ minHeight: 140 }}
                      value={question}
                      onChange={(e) => setQuestion(e.target.value)}
                      placeholder="例如：结合研报截止时刻的基本面与大盘状态，原研报的核心判断是否仍然成立？"
                    />
                  </label>
                  <div className="grid-2" style={{ marginTop: 12 }}>
                    <label className="field">
                      公司实际成交价较基期变化（%，可选）
                      <input
                        type="number"
                        step="0.01"
                        value={pricePct}
                        onChange={(e) => setPricePct(e.target.value)}
                        placeholder="留空表示不设定"
                      />
                    </label>
                    <label className="field">
                      目标利润（万元，可选）
                      <input
                        type="number"
                        step="0.01"
                        value={targetWan}
                        onChange={(e) => setTargetWan(e.target.value)}
                        placeholder="留空表示不设目标"
                      />
                    </label>
                  </div>
                  <p className="muted small">
                    情景假设只用于情景测算，不会写成已发生事实；全部留空则只做证据验证。
                  </p>
                </div>

                <div className="an-section">
                  <h2>2 · 补充材料（可选）</h2>
                  <p className="muted small">
                    基本面结论与大盘状态已自动带出；如需引用公告正文或研报原文，可在此补传。
                    TXT / MD / CSV / JSON / PDF，每份不超过 10 MB。
                  </p>
                  <input
                    aria-label="上传补充材料"
                    type="file"
                    multiple
                    onChange={handleUpload}
                    accept=".txt,.md,.csv,.json,.pdf"
                  />
                  {uploadMsg && <p className="muted small" role="status">{uploadMsg}</p>}
                  {uploads.length > 0 && (
                    <ul className="small">
                      {uploads.map((u) => (
                        <li key={u.material_id}>
                          {u.filename} · <span className="mono">{u.material_id}</span> · 已解析
                          <button
                            type="button"
                            className="btn ghost small"
                            onClick={() => setUploads((old) => old.filter((i) => i !== u))}
                          >
                            移除
                          </button>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>

                <div className="an-section">
                  <h2>3 · 将输出什么</h2>
                  <ul className="an-outputs">
                    <li><strong>综合判断</strong>：原判断是否仍成立（已披露事实、缺口、反证与未知变量）</li>
                    <li><strong>量化与时机评估</strong>：结合沪深300 趋势、波动档位、未来一周高波动概率，判断波动环境与参与节奏（只作环境，不作公司证据、不预测个股方向）</li>
                    <li><strong>后续核验</strong>：风险与失效条件、下次核验事件</li>
                  </ul>
                  <div className="an-cta-row">
                    <button type="button" className="next-btn" onClick={submit} disabled={submitting}>
                      {submitting ? "正在提交…" : "开始综合分析 →"}
                    </button>
                  </div>
                </div>
              </>
            )}
          </section>
        </div>
      )}
    </section>
  );
}
