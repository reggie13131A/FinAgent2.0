"""公开网页检索适配器：博查（Bocha）Web Search。

定位是「线索来源」，不是事实证据：
- 只返回标题、链接、摘要、站点与发布日期，不抓取正文；
- 结果一律标注为 clue，研究员不得把网页摘要写进论断引用；
- 未配置 Key、网络失败或返回异常时抛 WebSearchUnavailable，由上层登记缺口，不返回编造结果。
"""
from __future__ import annotations

from typing import Any

import requests

DEFAULT_ENDPOINT = "https://api.bochaai.com/v1/web-search"


class WebSearchUnavailable(Exception):
    """检索不可用（未配置、网络失败或返回异常）。"""


class BochaSearch:
    source = "bocha"

    def __init__(self, api_key: str, endpoint: str = DEFAULT_ENDPOINT, timeout: int = 20) -> None:
        self.api_key = api_key
        self.endpoint = endpoint
        self.timeout = timeout

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def search(self, query: str, count: int = 8, freshness: str = "noLimit") -> list[dict[str, Any]]:
        text = str(query or "").strip()
        if not text:
            raise WebSearchUnavailable("检索关键词为空")
        if not self.configured:
            raise WebSearchUnavailable("未配置 BOCHA_API_KEY，公开检索不可用")
        try:
            response = requests.post(
                self.endpoint,
                json={"query": text, "summary": True, "count": max(1, min(count, 20)), "freshness": freshness},
                headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                timeout=self.timeout,
            )
        except Exception as exc:  # noqa: BLE001 - 网络异常统一转业务错误
            raise WebSearchUnavailable(f"检索请求失败：{type(exc).__name__}: {exc}") from exc
        if response.status_code != 200:
            raise WebSearchUnavailable(f"检索接口返回 {response.status_code}")
        try:
            body = response.json()
        except ValueError as exc:
            raise WebSearchUnavailable("检索返回不是合法 JSON") from exc
        pages = (((body or {}).get("data") or {}).get("webPages") or {}).get("value") or []
        results: list[dict[str, Any]] = []
        for item in pages:
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or "").strip()
            title = str(item.get("name") or "").strip()
            if not url or not title:
                continue
            snippet = str(item.get("summary") or item.get("snippet") or "").strip()
            results.append(
                {
                    "title": title,
                    "url": url,
                    "snippet": snippet[:600],
                    "site": str(item.get("siteName") or "").strip(),
                    "published_at": str(item.get("datePublished") or "").strip()[:10] or None,
                    "kind": "clue",
                }
            )
        return results[:count]


__all__ = ["BochaSearch", "WebSearchUnavailable", "DEFAULT_ENDPOINT"]
