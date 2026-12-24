"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { StatusPill } from "../components/ui";

const MODE_LABEL = {
  verify: "综合分析",
  coverage: "基本面分析",
  refresh: "近期追踪",
};

const STEPS = [
  { n: 1, title: "选产出物", sub: "章节 + 档位" },
  { n: 2, title: "输入标的", sub: "公司 / 代码" },
  { n: 3, title: "确认并开始", sub: "自动查询资料" },
  { n: 4, title: "产出初稿", sub: "可溯源初稿" },
];

export default function HomePage() {
  const [health, setHealth] = useState(null);
  const [cases, setCases] = useState([]);
  const [runs, setRuns] = useState([]);
  const [error, setError] = useState(null);

  useEffect(() => {
    api("/api/health").then(setHealth).catch((e) => setError(e.message));
    api("/api/cases").then((d) => setCases(d.cases || [])).catch(() => {});
    api("/api/runs").then((d) => setRuns(d.runs || [])).catch(() => {});
  }, []);

  function latestRunFor(caseId) {
    let found = null;
    for (const r of runs) {
      if (r.case_id !== caseId) continue;
      if (!found || String(r.created_at || "") >= String(found.created_at || "")) found = r;
    }
    return found;
  }

  async function removeCase(caseId) {
    if (!window.confirm(`确认删除档案 ${caseId} 吗？它的版本、证据与运行记录会一并删除，且不可恢复。`)) return;
    try {
      await api(`/api/cases/${caseId}`, { method: "DELETE" });
      setCases((list) => list.filter((c) => c.case_id !== caseId));
    } catch (err) {
      window.alert(err.message || "删除失败，请稍后重试。");
    }
  }

  return (
    <div className="home-dashboard">
      {error && (
        <div className="alert error">
          {error}。请在 backend 目录启动 API：<span className="mono">.venv/Scripts/python.exe -m uvicorn app.main:app --port 8000</span>
        </div>
      )}

      {health && (
        <div className={`alert ${health.llm.enabled ? "ok" : "warn"}`}>
          {health.llm.enabled ? (
            <>
              模型服务已配置：<strong>{health.llm.provider}</strong> · {health.llm.model}（密钥只保存在服务端）。
            </>
          ) : (
            <>
              <strong>离线模式</strong>：未配置模型密钥，真实公司研究将显示服务限制。
            </>
          )}
        </div>
      )}

      <div className="hero">
        <div className="hero-main">
          <div>
            <div className="hero-kicker">FUNDAMENTAL ANALYSIS · 基本面分析</div>
            <h1>从资料到可溯源研报，按步骤完成</h1>
            <p>选定章节与档位 → 输入公司代码与截止时刻 → 系统自动查询三表与公告 → 生成研报。事实、情景与缺口分开标注，每个数字都能回到原文或复算。</p>
          </div>
          <Link className="hero-cta" href="/new/coverage">
            开始生成研报
          </Link>
        </div>
        <div className="hero-side">
          <Link className="entry" href="/analysis">
            <div className="kicker">COMPREHENSIVE ANALYSIS · 综合分析</div>
            <h2>验证投资观点，形成或更新判断</h2>
            <p>在已有研报的基础上结合大盘量化状态，检验原观点是否仍成立，列出依据、风险和待确认条件。</p>
            <div className="go">进入综合分析 →</div>
          </Link>
          <Link className="entry" href="/new/refresh">
            <div className="kicker">RECENT TRACKING · 近期追踪</div>
            <h2>最近 14 天出了什么事，原判断要不要动</h2>
            <p>持续捕捉公告、业绩预告、盘中异动、行业与政策资讯（留存链接与时间戳），点一下生成券商点评式近期简报。</p>
            <div className="go">进入近期追踪 →</div>
          </Link>
        </div>
      </div>

      <div className="wizard" style={{ pointerEvents: "none" }}>
        {STEPS.map((s) => (
          <div className={`wizard-step ${s.n === 1 ? "active" : ""}`} key={s.n}>
            <span className="wizard-num">{s.n}</span>
            <span className="wizard-text">
              <span className="wizard-title">{s.title}</span>
              <span className="wizard-sub">{s.sub}</span>
            </span>
          </div>
        ))}
      </div>

      <div className="grid-2" style={{ gridTemplateColumns: "minmax(0, 1fr)" }}>
        <div className="card archive-panel">
          <div className="card-title">
            <h2 id="archives">已有研究档案</h2>
            <span className="selected-pill">{cases.length} 个</span>
          </div>
          <div className="archive-scroll">
          {cases.length === 0 && <div className="empty">还没有研究档案。从上方“开始生成研报”开始。</div>}
          {cases.map((c) => {
            const latest = (c.versions || [])[c.versions.length - 1];
            const run = latestRunFor(c.case_id);
            const running = run && (run.status === "queued" || run.status === "running");
            const modeLabel = MODE_LABEL[run?.mode || latest?.mode] || run?.mode || latest?.mode || "研究";
            return (
              <div className="block" key={c.case_id}>
                <div className="row between">
                  <div>
                    <strong style={{ fontSize: 15 }}>{c.subject.name}</strong>{" "}
                    <span className="mono muted">{c.subject.market}:{c.subject.ticker}</span>
                    <div className="muted small">
                      <span className="mono">{c.case_id}</span> · {modeLabel} ·{" "}
                      {latest ? `当前 ${c.current_version_id}` : running ? "正在生成首个版本" : "尚无版本"}
                    </div>
                  </div>
                  <div className="row">
                    {(c.versions || []).map((v) => (
                      <Link key={v.version_id} className="version-btn" href={`/cases/${c.case_id}?version=${v.version_id}`}>
                        {v.version_id}
                      </Link>
                    ))}
                    {latest ? (
                      <Link
                        className="btn primary small"
                        title="打开纯享阅读模式"
                        href={`/cases/${c.case_id}/read?version=${c.current_version_id || latest.version_id}`}
                      >
                        阅读
                      </Link>
                    ) : running && run ? (
                      <Link
                        className="btn primary small"
                        href={`/runs/${run.run_id}?case_id=${c.case_id}`}
                      >
                        查看运行进度
                      </Link>
                    ) : null}
                    <button
                      type="button"
                      className="btn ghost small"
                      title="删除这个档案（版本、证据与运行记录会一并删除）"
                      onClick={() => removeCase(c.case_id)}
                    >
                      删除
                    </button>
                  </div>
                </div>
                {latest ? (
                  <>
                    <div className="muted small" style={{ marginTop: 6 }}>{latest.question}</div>
                    <div className="row" style={{ marginTop: 6 }}>
                      <StatusPill status={latest.research_status} />
                      <StatusPill status={latest.audit_status} />
                      <span className={`pill ${latest.check_status === "passed" ? "ok" : "bad"}`}>
                        工作底稿检查{latest.check_status === "passed" ? "通过" : "未通过"}
                      </span>
                      <span className="muted small">截止 {latest.as_of?.slice(0, 16).replace("T", " ")}</span>
                    </div>
                  </>
                ) : (
                  <div className="row" style={{ marginTop: 6 }}>
                    {run ? (
                      <>
                        <StatusPill status={run.status} />
                        <span className="muted small">
                          {run.error ? `运行失败：${run.error}` : running ? `阶段：${run.stage_label || run.stage || "进行中"}` : "本次运行未生成版本"}
                        </span>
                      </>
                    ) : (
                      <span className="muted small">这个档案还没有生成任何版本。</span>
                    )}
                  </div>
                )}
              </div>
            );
          })}
          </div>
        </div>
      </div>
    </div>
  );
}

