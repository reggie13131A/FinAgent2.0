"use client";
import Progress from "../../../components/progress";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useContext, useEffect, useRef, useState } from "react";
import { RunModeContext } from "../../../components/nav";
import { api, streamRunEvents } from "../../../lib/api";
import { StatusPill } from "../../../components/ui";

const STAGES = [
  { id: "scope", label: "范围与计划" },
  { id: "collect", label: "获取与准入" },
  { id: "investigate", label: "自主取证" },
  { id: "evaluate", label: "计算与审查" },
  { id: "commit", label: "保存版本" },
];

const MODE_LABEL = {
  verify: "综合分析",
  coverage: "基本面分析",
  refresh: "近期追踪",
};

export default function RunPage() {
  const params = useParams();
  const router = useRouter();
  const runId = params.runId;
  const [run, setRun] = useState(null);
  const setRunMode = useContext(RunModeContext);
  useEffect(() => {
    setRunMode(run?.mode);
    return () => setRunMode(null);
  }, [run?.mode, setRunMode]);
  const [events, setEvents] = useState([]);
  const [error, setError] = useState(null);
  const [streamError, setStreamError] = useState(null);
  const [redirecting, setRedirecting] = useState(false);
  const runRef = useRef(null);
  runRef.current = run;

  async function refreshRun() {
    try {
      const r = await api(`/api/runs/${runId}`);
      setRun(r);
      if (r.status === "succeeded" && r.version_id) {
        setRedirecting(true);
        setTimeout(() => {
          router.replace(`/cases/${r.case_id}?version=${r.version_id}`);
        }, 700);
      }
      return r;
    } catch (err) {
      setError(err.message);
      return null;
    }
  }

  useEffect(() => {
    if (!runId) return;
    let abort = null;
    let pollTimer = null;
    let cancelled = false;

    refreshRun().then((r) => {
      if (cancelled) return;
      if (r && (r.status === "succeeded" || r.status === "failed")) return;
      abort = streamRunEvents(runId, {
        onEvent: (ev, name) => {
          if (name === "ping" || ev.id == null) return;
          setEvents((prev) => {
            if (prev.some((x) => x.id === ev.id)) return prev;
            return [...prev, ev].sort((a, b) => a.id - b.id);
          });
        },
        onDone: () => {
          refreshRun();
        },
        onError: (err) => {
          setStreamError(err.message || "事件流中断，已切换为轮询");
        },
      });
      // 轮询兜底：即使 SSE 中断也能收敛到终态
      pollTimer = setInterval(async () => {
        const r = await refreshRun();
        if (r && (r.status === "succeeded" || r.status === "failed")) {
          clearInterval(pollTimer);
          if (abort) abort();
        }
      }, 1200);
    });

    return () => {
      cancelled = true;
      if (abort) abort();
      if (pollTimer) clearInterval(pollTimer);
    };
  }, [runId]);

  function stageState(stageId) {
    const evs = events.filter((e) => e.node === stageId && !(stageId === "investigate" && /任务 T-/.test(e.message)));
    if (evs.some((e) => e.status === "failed")) return "failed";
    if (evs.some((e) => e.status === "succeeded")) return "done";
    if (evs.some((e) => e.status === "running")) return "active";
    return "";
  }

  const terminal = run && (run.status === "succeeded" || run.status === "failed");

  return (
    <div className={run?.mode==="coverage"?"desk":""}>
      {run?.mode==="coverage" && <Progress step={4}/>}
      <div className="workspace" style={{ gridTemplateColumns: "1fr" }}>
        <section className="main-card">
          <div className="main-title-row">
            <div>
              <h1 className="main-title">{terminal ? run.status==="succeeded"?"研究完成":"研究失败" : "研究进行中"}</h1>
              <p className="main-sub">
                运行 <span className="mono">{runId}</span>
                {run && (
                  <>
                    {" "}· {MODE_LABEL[run.mode] || run.mode} · 档案{" "}
                    <Link href={`/cases/${run.case_id}`} style={{ color: "var(--accent)", fontWeight: 600 }}>{run.case_id}</Link>
                  </>
                )}
              </p>
            </div>
            <div className="row">
              {run && <StatusPill status={run.status} />}
              {run && <span className="selected-pill">阶段：{run.stage_label}</span>}
            </div>
          </div>

          {error && <div className="alert error">{error}</div>}
          {streamError && <div className="alert warn">{streamError}</div>}

          {run && (
            <>
              <div className="steps">
                {STAGES.map((s, i) => (
                  <div className={`step ${stageState(s.id)}`} key={s.id}>
                    <span className="wizard-num">{stageState(s.id) === "done" ? "✓" : i + 1}</span>
                    <span>
                      <span className="step-name">{s.label}</span>
                      <span className="step-id">{s.id}</span>
                    </span>
                  </div>
                ))}
              </div>

              {run.research_status && (
                <div className="row" style={{ marginBottom: 12 }}>
                  <span className="muted small">研究状态</span>
                  <StatusPill status={run.research_status} />
                </div>
              )}

              {run.status === "failed" && (
                <div className="alert error" style={{ marginBottom: 0 }}>
                  运行失败：{run.error || "未知错误"}。失败运行不会产生新版本；事件记录保留。
                </div>
              )}
              {run.status === "succeeded" && (
                <div className="alert ok" style={{ marginBottom: 0 }}>
                  已保存版本 <strong>{run.version_id}</strong>，研究状态：<StatusPill status={run.research_status} />。
                  {redirecting ? " 正在打开结果…" : ""}{" "}
                  <Link className="btn small primary" href={`/cases/${run.case_id}?version=${run.version_id}`}>
                    查看结果
                  </Link>
                </div>
              )}

              <div className="row" style={{ marginTop: 12 }}>
                <span className="pill neutral">模型调用 {run.usage?.total_model_calls ?? 0}</span>
                <span className="pill neutral">检索调用 {run.usage?.total_retrieval_calls ?? 0}</span>
                {run.usage?.unknown_billing > 0 && <span className="pill warn">未知计费 {run.usage.unknown_billing}</span>}
                {run.parent_version_id && <span className="pill info">父版本 {run.parent_version_id}</span>}
              </div>
            </>
          )}

          <div className="main-footer">
            <span className="hint">研究过程分五步执行：范围与计划 → 获取与准入 → 自主取证 → 计算与审查 → 保存版本；最多一次有界补证。</span>
            <div className="row">
              <Link href="/" className="btn ghost">返回工作台</Link>
              {run && run.status === "succeeded" && (
                <Link href={`/cases/${run.case_id}?version=${run.version_id}`} className="next-btn">查看结果 →</Link>
              )}
            </div>
          </div>
        </section>
      </div>

      <div className="card" style={{ marginTop: 16 }}>
        <div className="card-title">
          <h2>研究过程记录</h2>
          <span className="muted small">实时推送 · 断线自动续看</span>
        </div>
        {events.length === 0 && <div className="empty">等待事件…</div>}
        {events.length > 0 && (
          <div className="event-log">
            {events.map((ev) => (
              <div key={ev.id}>
                <span className="t">#{ev.id} {String(ev.time || "").slice(11, 19)}</span>
                <span className="n">{ev.node}</span>
                <span className={`s-${ev.status}`}>[{ev.status}]</span> {ev.message}
              </div>
            ))}
          </div>
        )}
        {terminal && (
          <div className="row" style={{ marginTop: 12 }}>
            <Link href="/" className="btn small">返回工作台</Link>
            {run && run.status === "succeeded" && (
              <Link href={`/cases/${run.case_id}?version=${run.version_id}`} className="btn small primary">查看结果</Link>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
