// 仓位方案会话草稿：切页或刷新后恢复上次填写的标的与参数，只在当前浏览器会话生效。
const KEY = "finagent-portfolio-draft";

export function readPortfolioDraft() {
  if (typeof window === "undefined") return {};
  try {
    const raw = window.sessionStorage.getItem(KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch {
    return {};
  }
}

export function writePortfolioDraft(patch) {
  if (typeof window === "undefined") return;
  try {
    const current = readPortfolioDraft();
    window.sessionStorage.setItem(KEY, JSON.stringify({ ...current, ...patch }));
  } catch {
    // 存储不可用时忽略，不影响当前页面使用
  }
}
