"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { StatusPill } from "../components/ui";

const MODE_LABEL = {
  verify: "观点验证",
  coverage: "研报产出",
  refresh: "更新判断",
};

const STEPS = [
  { n: 1, title: "选产出物", sub: "章节 + 档位" },
  { n: 2, title: "输入标的", sub: "公司 / 代码" },
  { n: 3, title: "推荐研报和财报", sub: "演示材料 / 上传" },
  { n: 4, title: "整合材料", sub: "检查设置" },
  { n: 5, title: "产出初稿", sub: "可溯源初稿" },
];

export default function HomePage() {
  const [health, setHealth] = useState(null);
  const [cases, setCases] = useState([]);
  const [error, setError] = useState(null);

  useEffect(() => {
    api("/api/health").then(setHealth).catch((e) => setError(e.message));
    api("/api/cases").then((d) => setCases(d.cases || [])).catch(() => {});
  }, []);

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
              模型服务已配置：<strong>{health.llm.provider}</strong> · {health.llm.model}（密钥只保存在服务端）。DEMO 演示公司固定使用离线演示研究员。
            </>
          ) : (
            <>
              <strong>离线演示模式</strong>：未配置模型密钥，真实公司研究将显示服务限制；DEMO 演示公司（虚构材料）可完整运行同一业务图。
            </>
          )}
        </div>
      )}

      <div className="hero">
        <div className="hero-main">
          <div>
            <div className="hero-kicker">REPORT GENERATION · 研报产出</div>
            <h1>从资料到可溯源研报，按步骤完成</h1>
            <p>选定章节与档位 → 输入公司代码 → 推荐研报和财报 → 生成研报。事实、情景与缺口分开标注，每个数字都能回到原文或复算。</p>
          </div>
          <Link className="hero-cta" href="/new/coverage">
            开始生成研报
          </Link>
        </div>
        <div className="hero-side">
          <Link className="entry" href="/new/verify">
            <div className="kicker">VIEWPOINT CHECK · 观点询问与验证</div>
            <h2>输入一个观点，验证它站不站得住</h2>
            <p>拆出可证伪假设，给出支持证据、反证、缺失变量、情景测算、失效条件和下次核验事件。</p>
            <div className="go">进入观点验证 →</div>
          </Link>
          <Link className="entry" href="/new/refresh">
            <div className="kicker">UPDATE JUDGMENT · 更新判断</div>
            <h2>有新事实或新假设时，更新上次判断</h2>
            <p>增量更新只重做受影响部分，逐条对比旧预期与新结论；旧版本永久保留、可打开。</p>
            <div className="go">进入更新判断 →</div>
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

      <div className="grid-2">
        <div className="card archive-panel">
          <div className="card-title">
            <h2 id="archives">已有研究档案</h2>
            <span className="selected-pill">{cases.length} 个</span>
          </div>
          <div className="archive-scroll">
          {cases.length === 0 && <div className="empty">还没有研究档案。从上方“开始生成研报”或“观点验证”开始。</div>}
          {cases.map((c) => {
            const latest = (c.versions || [])[c.versions.length - 1];
            return (
              <div className="block" key={c.case_id}>
                <div className="row between">
                  <div>
                    <strong style={{ fontSize: 15 }}>{c.subject.name}</strong>{" "}
                    <span className="mono muted">{c.subject.market}:{c.subject.ticker}</span>
                    <div className="muted small">
                      <span className="mono">{c.case_id}</span> · {MODE_LABEL[latest?.mode] || latest?.mode || "研究"} · 当前 {c.current_version_id}
                    </div>
                  </div>
                  <div className="row">
                    {(c.versions || []).map((v) => (
                      <Link key={v.version_id} className="version-btn" href={`/cases/${c.case_id}?version=${v.version_id}`}>
                        {v.version_id}
                      </Link>
                    ))}
                  </div>
                </div>
                {latest && (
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
                )}
              </div>
            );
          })}
          </div>
        </div>

        <div className="card materials-panel">
          <div className="card-title">
            <h2>DEMO 演示材料（全部虚构）</h2>
            <span className="pill neutral">命名空间隔离</span>
          </div>
          {health ? (
            <>
              <p className="muted small" style={{ marginTop: 0 }}>
                DEMO 材料只用于 market=DEMO 的虚构公司，不能与真实公司材料混用；真实公司请上传自己的可定位材料。
              </p>
              <table className="data">
                <thead>
                  <tr>
                    <th>材料</th>
                    <th>公司</th>
                    <th>类型</th>
                  </tr>
                </thead>
                <tbody>
                  {(health.demo_materials || []).map((m) => (
                    <tr key={m.material_id}>
                      <td>
                        <div className="mono">{m.material_id}</div>
                        <div className="muted small">{m.title}</div>
                      </td>
                      <td>
                        {health.demo_companies[m.company]?.name || m.company}
                        <div className="muted small">{m.company}</div>
                      </td>
                      <td>{m.doc_type}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          ) : (
            <p className="muted">加载中…</p>
          )}
        </div>
      </div>
    </div>
  );
}

