"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api } from "../../lib/api";

const MODE_LABEL = {
  verify: "综合分析",
  coverage: "基本面分析",
  refresh: "近期追踪",
};

export default function ArchivesPage() {
  const [cases, setCases] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    api("/api/cases")
      .then((data) => setCases(data.cases || []))
      .catch((err) => {
        setError(err.message || "研究档案加载失败");
        setCases([]);
      });
  }, []);

  return (
    <main className="archives-page">
      <div className="page-head">
        <div>
          <div className="eyebrow">RESEARCH ARCHIVES</div>
          <h1>研究档案</h1>
          <p>查看已有公司档案和各版本研究结果。</p>
        </div>
        <Link className="btn primary" href="/new/coverage">开始基本面分析</Link>
      </div>

      {error && <div className="alert error">{error}</div>}
      {cases === null ? (
        <div className="card empty">正在加载研究档案…</div>
      ) : cases.length === 0 ? (
        <div className="card empty">还没有研究档案。完成一次分析后，档案会显示在这里。</div>
      ) : (
        <section className="archives-list" aria-label="已有研究档案">
          {cases.map((item) => {
            const versions = item.versions || [];
            const latest = versions.find((v) => v.version_id === item.current_version_id) || versions[versions.length - 1];
            const mode = MODE_LABEL[latest?.mode] || "研究";
            return (
              <article className="card archives-card" key={item.case_id}>
                <div className="archives-card-main">
                  <div>
                    <h2>{item.subject?.name || "未命名公司"}</h2>
                    <div className="muted small">
                      <span className="mono">{item.subject?.market}:{item.subject?.ticker}</span>
                      <span> · {item.case_id} · {mode}</span>
                    </div>
                  </div>
                  {latest ? (
                    <Link className="btn primary small" href={`/cases/${item.case_id}?version=${latest.version_id}`}>
                      打开当前版本 {latest.version_id}
                    </Link>
                  ) : <span className="pill neutral">尚无已保存版本</span>}
                </div>
                {versions.length > 0 && (
                  <div className="archives-version-row">
                    <span className="muted small">历史版本</span>
                    {versions.map((version) => (
                      <Link className="version-btn" key={version.version_id}
                        href={`/cases/${item.case_id}?version=${version.version_id}`}>
                        {version.version_id}
                      </Link>
                    ))}
                    {latest && (
                      <Link className="archives-read-link small" href={`/cases/${item.case_id}/read?version=${latest.version_id}`}>
                        阅读模式 →
                      </Link>
                    )}
                  </div>
                )}
              </article>
            );
          })}
        </section>
      )}
    </main>
  );
}
