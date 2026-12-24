"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { api } from "../lib/api";

export default function RetryTasks({ view }) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const failed = view?.failed_tasks || [];
  if (!failed.length) return null;

  async function retry(tasks) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const result = await api(`/api/cases/${view.case_id}/versions/${view.version_id}/retry`, {
        method: "POST", body: { task_ids: tasks.map(t => t.task_id) },
      });
      router.push(`/runs/${result.run_id}?case_id=${view.case_id}`);
    } catch (e) {
      setError(e.message);
      setBusy(false);
    }
  }

  return (
    <aside className="alert warn" style={{ margin: "16px 0" }} aria-label="未完成的研究任务">
      <strong>{failed.length} 项分析未完成</strong>
      <div>{view.is_current ? "补跑沿用本版证据，仅调用所选任务，结果另存为新版本。" : "这是历史版本，请查看最新版本的处理结果。"}</div>
      {failed.map(task => (
        <div className="row" key={task.task_id} style={{ marginTop: 8 }}>
          <span>{task.title} · {task.reason}</span>
          {view.is_current && <button className="btn small" disabled={busy} onClick={() => retry([task])}>单独补跑</button>}
        </div>
      ))}
      {view.is_current && failed.length > 1 && (
        <button className="btn primary small" style={{ marginTop: 12 }} disabled={busy} onClick={() => retry(failed)}>
          {busy ? "正在提交…" : "补跑全部失败任务"}
        </button>
      )}
      {error && <div role="alert">{error}</div>}
    </aside>
  );
}
