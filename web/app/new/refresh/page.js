"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../../../lib/api";
import MarkdownLite from "../../../components/MarkdownLite";
import "./tracking.css";

const CHANNELS = [
  { id: "all", label: "全部" },
  { id: "announcement", label: "公司公告" },
  { id: "preannounce", label: "业绩预告" },
  { id: "intraday", label: "盘中异动" },
  { id: "industry", label: "行业产业" },
  { id: "market", label: "大盘" },
  { id: "policy", label: "政策" },
];

const TIER_CLASS = { L1: "ok", L2: "info", L3: "neutral", L4: "warn", L5: "bad" };
const TIER_LABEL = { L1: "L1 公告", L2: "L2 官方", L3: "L3 行情", L4: "L4 线索", L5: "L5 线索" };

function fmtTime(value) {
  return String(value || "").replace("T", " ").slice(0, 16);
}

function briefWindowText(w) {
  if (!w) return "—";
  return `${w.start} — ${w.end}`;
}

export default function TrackingPage() {
  const [cases, setCases] = useState(null);
  const [caseId, setCaseId] = useState("");
  const [overview, setOverview] = useState(null);
  const [error, setError] = useState("");
  const [channel, setChannel] = useState("all");
  const [primaryOnly, setPrimaryOnly] = useState(false);
  const [briefId, setBriefId] = useState("");
  const [briefDetail, setBriefDetail] = useState(null);
  const [actionBusy, setActionBusy] = useState("");
  const seqRef = useRef(0);
  const briefIdRef = useRef("");

  useEffect(() => {
    briefIdRef.current = briefId;
  }, [briefId]);

  useEffect(() => {
    api("/api/cases")
      .then((d) => {
        const list = (d.cases || []).filter((c) => c.current_version_id);
        setCases(list);
        const wanted = new URLSearchParams(window.location.search).get("case_id");
        const pick = list.find((c) => c.case_id === wanted) || list[0];
        if (pick) setCaseId(pick.case_id);
      })
      .catch((e) => setError(e.message));
  }, []);

  const loadOverview = useCallback(async (cid, { silent = false } = {}) => {
    if (!cid) return;
    const seq = ++seqRef.current;
    try {
      const data = await api(`/api/tracking/${cid}/overview?auto=1`);
      if (seq !== seqRef.current) return;
      setOverview(data);
      if (data.latest_brief && (!briefIdRef.current || briefIdRef.current === data.latest_brief.brief_id)) {
        setBriefId(data.latest_brief.brief_id);
        briefIdRef.current = data.latest_brief.brief_id;
        setBriefDetail(data.latest_brief);
      }
    } catch (err) {
      if (!silent) setError(err.message || "读取近期追踪数据失败");
    }
  }, []);

  useEffect(() => {
    setOverview(null);
    setBriefDetail(null);
    setBriefId("");
    briefIdRef.current = "";
    setChannel("all");
    setPrimaryOnly(false);
    setError("");
    if (caseId) loadOverview(caseId);
  }, [caseId, loadOverview]);

  const collecting = Boolean(overview?.collect?.collecting);
  const briefing = Boolean(overview?.brief_status?.running);

  useEffect(() => {
    if (!caseId) return;
    const ms = collecting || briefing ? 2500 : 30000;
    const timer = setInterval(() => loadOverview(caseId, { silent: true }), ms);
    return () => clearInterval(timer);
  }, [caseId, collecting, briefing, loadOverview]);

  // 从「综合分析 → 追踪近况」跳转过来时（?autostart=1），自动触发一次近期简报生成
  const autoStartRef = useRef(false);
  useEffect(() => {
    if (!caseId || !overview || autoStartRef.current) return;
    const params = new URLSearchParams(window.location.search);
    if (params.get("autostart") !== "1") return;
    if (overview.collect?.collecting || overview.brief_status?.running) return;
    autoStartRef.current = true;
    params.delete("autostart");
    const q = params.toString();
    window.history.replaceState(null, "", `${window.location.pathname}${q ? `?${q}` : ""}`);
    if (overview.llm_enabled) generateBrief();
  }, [caseId, overview]);

  async function refreshFeed(force = true) {
    if (!caseId) return;
    setError("");
    setActionBusy("collect");
    try {
      await api(`/api/tracking/${caseId}/collect`, { method: "POST", body: { days: 14, force } });
      await loadOverview(caseId, { silent: true });
    } catch (err) {
      setError(err.message || "刷新资讯失败");
    } finally {
      setActionBusy("");
    }
  }

  async function generateBrief() {
    if (!caseId) return;
    setError("");
    setActionBusy("brief");
    try {
      await api(`/api/tracking/${caseId}/briefs`, { method: "POST", body: { days: 10 } });
      await loadOverview(caseId, { silent: true });
    } catch (err) {
      setError(err.message || "生成近期简报失败");
    } finally {
      setActionBusy("");
    }
  }

  async function pickBrief(id) {
    setBriefId(id);
    briefIdRef.current = id;
    if (overview?.latest_brief?.brief_id === id) {
      setBriefDetail(overview.latest_brief);
      return;
    }
    try {
      const data = await api(`/api/tracking/${caseId}/briefs/${id}`);
      setBriefDetail(data);
    } catch (err) {
      setError(err.message || "读取简报失败");
    }
  }

  function downloadBrief() {
    if (!briefDetail) return;
    const blob = new Blob([briefDetail.markdown || ""], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${briefDetail.name || "近期简报"}_近期简报_${briefDetail.brief_id}.md`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  }

  const feed = overview?.feed;
  const items = useMemo(() => {
    if (!feed) return [];
    let list = feed.items || [];
    if (channel !== "all") list = list.filter((it) => it.channel === channel);
    if (primaryOnly) list = list.filter((it) => it.primary);
    return list;
  }, [feed, channel, primaryOnly]);

  const counts = feed?.counts;
  const snapshotStock = overview?.snapshot?.stock;
  const llmEnabled = Boolean(overview?.llm_enabled);
  const briefStatus = overview?.brief_status;
  const base = overview?.base;

  return (
    <div className="track-page">
      <header className="track-head">
        <div>
          <span className="track-kicker">RECENT TRACKING · 近期追踪</span>
          <h1>最近 14 天，这只票又出了什么事？</h1>
          <p>
            以已有研报为基准，持续捕捉公司公告、业绩预告、盘中异动、行业产业与政策变化；
            所有资讯带时间戳与原文链接留存，点「生成近期简报」让模型按 skills4.0 整合成券商个股点评式简报，判断原观点要不要动。
          </p>
        </div>
        <Link className="btn ghost small" href="/">
          ← 返回工作台
        </Link>
      </header>

      {error && <div className="alert error" role="alert">{error}</div>}

      {cases !== null && cases.length === 0 && (
        <div className="track-empty">
          <h2>还没有可追踪的研报档案</h2>
          <p>近期追踪以已有基本面研报为基准：先完成一次基本面分析，再回来持续跟踪最近 14 天的资讯并生成简报。</p>
          <Link className="next-btn" href="/new/coverage">去做基本面分析 →</Link>
        </div>
      )}

      {cases !== null && cases.length > 0 && (
        <div className="workspace">
          <aside className="side-card track-side">
            <div className="side-section">
              <div className="side-head">
                <span className="side-label">选择追踪档案</span>
                <span className="side-link" style={{ cursor: "default" }}>{cases.length} 份</span>
              </div>
              <div className="track-archive-list">
                {cases.map((c) => (
                  <button
                    type="button"
                    key={c.case_id}
                    className={`side-option ${c.case_id === caseId ? "active" : ""}`}
                    onClick={() => setCaseId(c.case_id)}
                    style={{ textAlign: "left" }}
                  >
                    <strong>{c.subject.name}</strong>
                    <span>{c.case_id} · {c.subject.ticker} · 基准 {c.current_version_id}</span>
                  </button>
                ))}
              </div>
            </div>

            <div className="side-section">
              <div className="side-head">
                <span className="side-label">监测口径</span>
                <span className="side-link" style={{ cursor: "default" }}>14 天</span>
              </div>
              <div className="track-window-box">
                <strong>最近 14 个自然日</strong>
                <span>约 10 个交易日 · 覆盖周五盘后与周末政策</span>
                {overview && <small>{briefWindowText(overview.window)}</small>}
              </div>
              <p className="side-hint">
                skills2.5 定锚（只引用基准结论）· skills3.0 定方法（三态归因/逻辑三选一）· skills4.0 定发生了什么（六通道一级信源）。
              </p>
            </div>

            {base && base.logic?.length > 0 && (
              <div className="side-section">
                <div className="side-head">
                  <span className="side-label">基准逻辑复核项</span>
                </div>
                <ul className="track-logic-list">
                  {base.logic.map((lg) => (
                    <li key={lg.id}>
                      <strong>{lg.name}</strong>
                      <span>{lg.desc}</span>
                    </li>
                  ))}
                </ul>
                <p className="side-hint">简报会逐条给出「强化 / 中性 / 证伪」结论。</p>
              </div>
            )}

            <div className="side-section">
              <div className="track-actions">
                <button
                  type="button"
                  className="btn small"
                  onClick={() => refreshFeed(true)}
                  disabled={collecting || actionBusy === "collect" || briefing}
                >
                  {collecting ? "正在采集资讯…" : "刷新最近资讯"}
                </button>
                <button
                  type="button"
                  className="next-btn"
                  onClick={generateBrief}
                  disabled={briefing || collecting || actionBusy === "brief" || !llmEnabled || !overview}
                  title={!llmEnabled ? "未配置模型密钥，无法补全简报判断" : ""}
                >
                  {briefing ? "正在生成简报…" : "生成近期简报"}
                </button>
              </div>
              {!llmEnabled && overview && (
                <p className="side-hint track-warn">当前未配置模型密钥，只能采集并查看资讯时间线，无法生成带判断的简报。</p>
              )}
              <p className="side-hint">
                自动监控每 {overview?.auto_monitor?.interval_minutes || 0} 分钟采集一轮；打开本页若超过 10
                分钟未抓取会自动补抓。所有资讯只留原始标题、时间、链接与摘录，不做改写。
              </p>
              {overview && (
                <Link className="track-base-link" href={`/cases/${caseId}?version=${overview.version_id}`}>
                  查看基准研报 {overview.base?.version} →
                </Link>
              )}
            </div>
          </aside>

          <section className="main-card track-main">
            {!overview && <div className="track-loading">正在准备近期追踪（读取基准、资讯库与监测配置）…</div>}

            {overview && (
              <>
                <div className="track-summary">
                  <div className="track-summary-main">
                    <div>
                      <h2 className="track-name">
                        {overview.subject.name}
                        <span className="mono">
                          {overview.subject.market}:{overview.subject.ticker}
                        </span>
                        <span className="pill neutral">基准 {overview.base?.version}</span>
                      </h2>
                      <div className="track-meta-line">
                        数据窗口 {overview.window.start} — {overview.window.end}（14 自然日）
                        <span>·</span> 库内 {counts.total} 条（一级 {counts.primary} / 线索 {counts.clues}）
                        <span>·</span> 最近抓取 {overview.last_fetched_at || "尚未抓取"}
                      </div>
                    </div>
                    {snapshotStock && (
                      <div className="track-quote-box">
                        <div>
                          <strong>{Number(snapshotStock.close).toFixed(2)}</strong>
                          <span className={Number(snapshotStock.pct) >= 0 ? "pf-profit" : "pf-loss"}>
                            {Number(snapshotStock.pct) >= 0 ? "+" : ""}
                            {Number(snapshotStock.pct).toFixed(2)}%
                          </span>
                        </div>
                        <small>
                          {overview.snapshot?.date || "—"} 收盘 · 换手 {snapshotStock.turnover ?? "—"}% · 市值{" "}
                          {snapshotStock.mcap ?? "—"} 亿
                        </small>
                      </div>
                    )}
                  </div>

                  <div className="track-channels">
                    {CHANNELS.map((ch) => {
                      const n = ch.id === "all" ? counts.total : counts.channels[ch.id] || 0;
                      return (
                        <button
                          key={ch.id}
                          type="button"
                          className={`track-chip ${channel === ch.id ? "active" : ""}`}
                          onClick={() => setChannel(ch.id)}
                        >
                          {ch.label}
                          <em>{n}</em>
                        </button>
                      );
                    })}
                  </div>
                </div>

                {collecting && (
                  <div className="track-live">
                    <span className="track-live-dot" />
                    正在后台捕捉最新公告、盘中异动、行业与政策资讯…（完成后自动刷新）
                  </div>
                )}
                {!collecting && overview.collect?.status === "error" && (
                  <div className="alert warn" role="status" style={{ marginBottom: 14 }}>
                    最近一次资讯采集未成功：{overview.collect?.last_error || overview.collect?.stderr || "接口异常"}
                    。已保留上次成功抓取的资讯与行情快照。
                  </div>
                )}

                <div className="track-timeline-card">
                  <div className="track-card-head">
                    <div>
                      <h3>近期资讯时间线</h3>
                      <p>
                        按事件时间倒序展示；资讯库内部按 pub_time 升序 append-only 留存，每条都带链接与原始摘录。
                        L4/L5 仅作线索、不进入简报正文结论。
                      </p>
                    </div>
                    <label className="track-toggle">
                      <input
                        type="checkbox"
                        checked={primaryOnly}
                        onChange={(e) => setPrimaryOnly(e.target.checked)}
                      />
                      仅一级信源
                    </label>
                  </div>

                  {items.length === 0 ? (
                    <div className="track-empty-inline">
                      {collecting ? "正在首次采集最近 14 天资讯…" : "这个筛选条件下暂无资讯；可切换频道、取消「仅一级信源」，或点左侧「刷新最近资讯」。"}
                    </div>
                  ) : (
                    <div className="track-timeline">
                      {items.map((item) => (
                        <article key={item.id} className={`track-item ${item.primary ? "" : "clue"}`}>
                          <div className="track-time">
                            <strong>{String(item.pub_date || "").slice(5)}</strong>
                            <span>{String(item.pub_time || "").slice(11, 16)}</span>
                          </div>
                          <div className={`track-dot ch-${item.channel}`} />
                          <div className="track-body">
                            <div className="track-tags">
                              <span className={`track-badge ch-${item.channel}`}>{item.channel_label}</span>
                              <span className={`pill ${TIER_CLASS[item.tier] || "neutral"}`}>
                                {TIER_LABEL[item.tier] || item.tier}
                              </span>
                              {item.type_label && <span className="track-type">{item.type_label}</span>}
                              {Number(item.severity) >= 3 && <span className="pill bad">重大异动</span>}
                              {!item.primary && <span className="pill warn">线索 · 待交叉</span>}
                            </div>
                            {item.url ? (
                              <a className="track-title" href={item.url} target="_blank" rel="noreferrer">
                                {item.title || "（无标题）"}
                                <span aria-hidden="true"> ↗</span>
                              </a>
                            ) : (
                              <div className="track-title">{item.title}</div>
                            )}
                            {item.summary && <p className="track-summary">{item.summary}</p>}
                            <div className="track-item-meta">
                              <span>{item.source_name}</span>
                              {item.quote && <span className="track-quote">摘录：{item.quote}</span>}
                              {item.url && (
                                <a href={item.url} target="_blank" rel="noreferrer">
                                  查看原文 →
                                </a>
                              )}
                            </div>
                          </div>
                        </article>
                      ))}
                    </div>
                  )}
                </div>

                <div className="track-brief-card">
                  <div className="track-card-head">
                    <div>
                      <h3>近期简报</h3>
                      <p>
                        按 skills4.0 R1 个股点评模板生成（事件 / 投资要点 ▌ / 基本数据 / 盈利预测与估值 / 相关研究 / 信息来源），
                        并逐条通过 R01—R10 门禁。
                      </p>
                    </div>
                    <div className="row">
                      {overview.briefs?.length > 1 && (
                        <select
                          value={briefId}
                          onChange={(e) => pickBrief(e.target.value)}
                          aria-label="历史简报"
                        >
                          {overview.briefs.map((b) => (
                            <option key={b.brief_id} value={b.brief_id}>
                              {b.created_at} · 门禁 {b.gate?.pass ?? 0}/{b.gate?.fail ?? 0}
                            </option>
                          ))}
                        </select>
                      )}
                      {briefDetail && (
                        <button type="button" className="btn small" onClick={downloadBrief}>
                          下载 Markdown
                        </button>
                      )}
                    </div>
                  </div>

                  {briefing && (
                    <div className="track-progress">
                      <span className="track-live-dot" />
                      <div>
                        <strong>正在生成近期简报…</strong>
                        <span>
                          {briefStatus?.stage === "collect" && "检查资讯是否最新"}
                          {briefStatus?.stage === "skeleton" && "按模板生成事实骨架"}
                          {briefStatus?.stage === "llm" && "调用模型补全投资判断（约 1 分钟）"}
                          {briefStatus?.stage === "validate" && "运行 R01—R10 门禁校验"}
                          {briefStatus?.stage === "repair" && "自动修复未通过的门禁项"}
                          {!briefStatus?.stage && "准备中"}
                          {briefStatus?.message ? ` · ${briefStatus.message}` : ""}
                        </span>
                      </div>
                    </div>
                  )}

                  {!briefing && briefStatus?.status === "error" && (
                    <div className="alert error" role="alert" style={{ marginTop: 10 }}>
                      生成失败：{briefStatus.error || "请稍后重试"}
                    </div>
                  )}

                  {!briefing && !briefDetail && briefStatus?.status !== "error" && (
                    <div className="track-brief-empty">
                      <p>
                        还没有生成过近期简报。先确认上方时间线里最近 14 天的资讯已采集，再点左侧「生成近期简报」；
                        生成需要约 1 分钟，完成后会自动显示在这里并留存历史。
                      </p>
                      {llmEnabled && (
                        <button
                          type="button"
                          className="next-btn"
                          onClick={generateBrief}
                          disabled={collecting || actionBusy === "brief"}
                        >
                          立即生成近期简报 →
                        </button>
                      )}
                    </div>
                  )}

                  {briefDetail && (
                    <div className="track-brief-body">
                      <div className="track-brief-meta">
                        <span>生成时间 {briefDetail.created_at}</span>
                        <span>基准 {briefDetail.base_version}</span>
                        <span>模型 {briefDetail.model_config_id || "—"}</span>
                        <span className={`pill ${briefDetail.gate?.summary?.fail ? "bad" : "ok"}`}>
                          门禁 PASS {briefDetail.gate?.summary?.pass ?? 0} / WARN {briefDetail.gate?.summary?.warn ?? 0} / FAIL{" "}
                          {briefDetail.gate?.summary?.fail ?? 0}
                        </span>
                        {briefDetail.draft && <span className="pill warn">未过门禁 · 草稿</span>}
                      </div>

                      {briefDetail.gate?.gates?.length > 0 && (
                        <details className="track-gate-details">
                          <summary>查看 R01—R10 门禁逐条结果</summary>
                          <table className="data">
                            <thead>
                              <tr>
                                <th>门禁</th>
                                <th>状态</th>
                                <th>结论</th>
                                <th>检查项</th>
                              </tr>
                            </thead>
                            <tbody>
                              {briefDetail.gate.gates.map((g) => (
                                <tr key={g.id}>
                                  <td>
                                    <strong>{g.id}</strong> {g.name}
                                  </td>
                                  <td>
                                    <span
                                      className={`pill ${g.status === "PASS" ? "ok" : g.status === "WARN" ? "warn" : "bad"}`}
                                    >
                                      {g.status}
                                    </span>
                                  </td>
                                  <td>{g.verdict}</td>
                                  <td className="muted small">{g.checked_items}</td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </details>
                      )}

                      {briefDetail.draft && (
                        <div className="alert warn" style={{ marginTop: 10 }}>
                          {briefDetail.gate?.fixable_fail?.length > 0 && (
                            <>本版仍有可修复门禁未通过（{briefDetail.gate.fixable_fail.join("、")}），已保留为草稿，可重新生成或按门禁明细修订。</>
                          )}
                          {briefDetail.gate?.fixable_fail?.length === 0 && briefDetail.gate?.data_fail?.length > 0 && (
                            <>
                              本期资讯较少，数据类门禁未过：
                              {briefDetail.gate.data_fail.map((g) => `${g.id} ${g.name}（${g.verdict}）`).join("；")}
                              。正文已按要求声明缺失通道，内容可作为草稿参考。
                            </>
                          )}
                          {!briefDetail.gate?.fixable_fail?.length && !briefDetail.gate?.data_fail?.length && (
                            <>本版仍有门禁未通过项，已保留为草稿，可重新生成或按门禁明细修订。</>
                          )}
                        </div>
                      )}

                      <div className="track-brief-article">
                        <MarkdownLite text={briefDetail.markdown} />
                      </div>
                    </div>
                  )}
                </div>
              </>
            )}
          </section>
        </div>
      )}
    </div>
  );
}
