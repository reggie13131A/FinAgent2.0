"use client";

import RetryTasks from "../../../../components/RetryTasks";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../../../../lib/api";
import "./reader.css";

const MODE_LABEL = { coverage: "基本面分析", verify: "综合分析", refresh: "近期追踪" };
const SECTION_ORDER = ["support", "counter", "unknown", "calc", "risk", "next_check", "note", "summary"];

function buildSections(view) {
  const sections = [];
  const blocks = view.blocks || [];
  const answer = blocks.find((b) => b.kind === "answer" && b.text);
  if (answer) sections.push({ id: "overview", title: answer.title || "结论概览", paras: [answer.text] });

  const chapters = view.chapters_view || [];
  if (chapters.length > 0) {
    for (const ch of chapters) {
      const paras = (ch.blocks || []).flatMap((b) => (b.text || "").split(/\n{2,}/)).filter(Boolean);
      if (paras.length) sections.push({ id: ch.id, title: ch.title, paras });
    }
  } else {
    const grouped = {};
    for (const b of blocks) {
      if (b.kind === "answer" || b.kind === "chapter" || !b.text) continue;
      (grouped[b.kind] = grouped[b.kind] || []).push(b);
    }
    for (const kind of SECTION_ORDER) {
      const items = grouped[kind];
      if (!items || !items.length) continue;
      sections.push({ id: kind, title: items[0].title || kind, paras: items.map((b) => b.text) });
    }
  }

  if (sections.length === 0 && blocks.length) {
    sections.push({ id: "all", title: "正文", paras: blocks.map((b) => b.text).filter(Boolean) });
  }
  return sections;
}

export default function ReadPage() {
  const params = useParams();
  const caseId = params.caseId;
  const [versionId, setVersionId] = useState(null);
  const [view, setView] = useState(null);
  const [error, setError] = useState(null);
  const [index, setIndex] = useState(0);
  const scrollRef = useRef(null);

  useEffect(() => {
    const wanted = new URLSearchParams(window.location.search).get("version");
    api(`/api/cases/${caseId}`)
      .then((d) => {
        const versions = d.versions || [];
        const valid = versions.some((v) => v.version_id === wanted);
        const vid = valid ? wanted : d.current_version_id || (versions[0] && versions[0].version_id);
        if (!vid) throw new Error("该档案还没有可阅读的版本，研究可能还在进行中。");
        setVersionId(vid);
      })
      .catch((e) => setError(e.message));
  }, [caseId]);

  useEffect(() => {
    if (!versionId) return;
    setView(null);
    setIndex(0);
    api(`/api/cases/${caseId}/versions/${versionId}`)
      .then((v) => {
        setView(v);
        setIndex(0);
      })
      .catch((e) => setError(e.message));
  }, [caseId, versionId]);

  const sections = useMemo(() => (view ? buildSections(view) : []), [view]);
  const safeIndex = Math.min(index, Math.max(sections.length - 1, 0));
  const current = sections[safeIndex];

  useEffect(() => {
    if (scrollRef.current) scrollRef.current.scrollTop = 0;
  }, [safeIndex]);

  const backHref = `/cases/${caseId}${versionId ? `?version=${versionId}` : ""}`;

  return (
    <div className="reader-shell">
      <div className="reader-top">
        <Link className="reader-back" href={backHref}>
          ← 返回档案
        </Link>
        <div className="reader-top-mid">
          {view ? (
            <>
              <strong>{view.subject.name}</strong>{" "}
              <span className="mono">{view.subject.market}:{view.subject.ticker}</span>
              {" · "}
              {MODE_LABEL[view.mode] || view.mode} · {view.version_id}
            </>
          ) : (
            "阅读模式"
          )}
        </div>
        <div className="reader-top-count">
          {sections.length > 0 ? `${safeIndex + 1} / ${sections.length}` : "阅读模式"}
        </div>
      </div>

      {sections.length > 0 && (
        <>
          <div className="reader-progress" aria-hidden="true">
            <i style={{ width: `${((safeIndex + 1) / sections.length) * 100}%` }} />
          </div>
          <div className="reader-nav" role="tablist" aria-label="章节导航">
            {sections.map((s, i) => (
              <button
                key={s.id}
                type="button"
                role="tab"
                aria-selected={i === safeIndex}
                className={i === safeIndex ? "active" : ""}
                onClick={() => setIndex(i)}
              >
                {s.title}
              </button>
            ))}
          </div>
        </>
      )}

      <div className="reader-scroll" ref={scrollRef}>
        {error && (
          <div className="alert error" role="alert" style={{ maxWidth: 780, margin: "0 auto" }}>
            {error}
            <div className="row" style={{ marginTop: 10 }}>
              <Link className="btn small" href="/">
                返回工作台
              </Link>
            </div>
          </div>
        )}
        {!error && !view && <p className="muted" style={{ textAlign: "center" }}>正在加载研报…</p>}
        {view && current && (
          <article className="reader-article">
            <h1>{current.title}</h1>
            <div className="reader-meta">
              <span>截止 {String(view.as_of || "").replace("T", " ").slice(0, 16)}</span>
              <span>{view.status_labels?.research || view.research_status}</span>
              <span>版本 {view.version_id}</span>
              <span>已准入证据 {(view.citations || []).length} 条</span>
            </div>
            <RetryTasks view={view} />
            {current.paras.map((text, i) => (
              <p key={i}>{text}</p>
            ))}
            <div className="reader-foot">
              <button
                type="button"
                className="btn ghost small"
                disabled={safeIndex === 0}
                onClick={() => setIndex(safeIndex - 1)}
              >
                ← 上一节
              </button>
              <span className="muted">
                第 {safeIndex + 1} / {sections.length} 节
              </span>
              {safeIndex < sections.length - 1 ? (
                <button type="button" className="btn primary small" onClick={() => setIndex(safeIndex + 1)}>
                  下一节 →
                </button>
              ) : (
                <Link className="btn small" href={backHref}>
                  已读完 · 返回档案
                </Link>
              )}
            </div>
          </article>
        )}
        {view && !current && <p className="muted" style={{ textAlign: "center" }}>该版本没有可显示的正文内容。</p>}
      </div>
    </div>
  );
}
