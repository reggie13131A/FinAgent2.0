export const API_BASE = process.env.NEXT_PUBLIC_API_BASE || "http://127.0.0.1:8000";

export class ApiError extends Error {
  constructor(status, payload) {
    const detail = payload && payload.detail !== undefined ? payload.detail : payload;
    let message = `请求失败（${status}）`;
    if (Array.isArray(detail)) message = detail.join("；");
    else if (typeof detail === "string") message = detail;
    else if (detail && detail.error) message = detail.error;
    super(message);
    this.status = status;
    this.payload = payload;
  }
}

export async function api(path, options = {}) {
  const { method = "GET", body, headers = {}, raw = false } = options;
  const init = { method, headers: { ...headers } };
  if (body instanceof FormData) {
    init.body = body;
  } else if (body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(`${API_BASE}${path}`, init);
  } catch (err) {
    throw new ApiError(0, `无法连接后端服务（${API_BASE}），请确认后端已启动`);
  }
  if (raw) {
    if (!res.ok) {
      let payload = null;
      try {
        payload = await res.json();
      } catch (e) {
        payload = { detail: await res.text() };
      }
      throw new ApiError(res.status, payload);
    }
    return res;
  }
  let payload = null;
  const text = await res.text();
  try {
    payload = text ? JSON.parse(text) : null;
  } catch (e) {
    payload = { detail: text };
  }
  if (!res.ok) throw new ApiError(res.status, payload);
  return payload;
}

export async function uploadMaterial(file) {
  const form = new FormData();
  form.append("file", file);
  return api("/api/materials", { method: "POST", body: form });
}

export async function downloadExport(caseId, versionId, delivery) {
  const res = await fetch(`${API_BASE}/api/cases/${caseId}/versions/${versionId}/export`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ format: "docx", delivery }),
  });
  if (!res.ok) {
    let payload = null;
    try {
      payload = await res.json();
    } catch (e) {
      payload = { detail: await res.text() };
    }
    throw new ApiError(res.status, payload);
  }
  const blob = await res.blob();
  return blob;
}

/**
 * 读取 SSE 事件流（支持 Last-Event-ID 续看）。返回中止函数。
 */
export function streamRunEvents(runId, { onEvent, onDone, onError, lastEventId = 0 }) {
  const controller = new AbortController();
  const run = async () => {
    try {
      const res = await fetch(`${API_BASE}/api/runs/${runId}/events`, {
        headers: { Accept: "text/event-stream", "Last-Event-ID": String(lastEventId || 0) },
        signal: controller.signal,
      });
      if (!res.ok || !res.body) {
        throw new Error(`事件流连接失败（${res.status}）`);
      }
      const reader = res.body.getReader();
      const decoder = new TextDecoder("utf-8");
      let buffer = "";
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let idx;
        while ((idx = buffer.indexOf("\n\n")) >= 0) {
          const raw = buffer.slice(0, idx);
          buffer = buffer.slice(idx + 2);
          let eventName = "message";
          let data = null;
          let id = null;
          for (const line of raw.split("\n")) {
            if (line.startsWith("event:")) eventName = line.slice(6).trim();
            else if (line.startsWith("data:")) {
              const payload = line.slice(5).trim();
              try {
                data = JSON.parse(payload);
              } catch (e) {
                data = payload;
              }
            } else if (line.startsWith("id:")) id = Number(line.slice(3).trim());
          }
          if (data && eventName === "done") {
            onDone && onDone(data);
          } else if (data) {
            onEvent && onEvent(data, eventName, id);
          }
        }
      }
    } catch (err) {
      if (err.name !== "AbortError") {
        onError && onError(err);
      }
    }
  };
  run();
  return () => controller.abort();
}
