"""巨潮公告目录筛选、原文下载与分页取证。"""
from __future__ import annotations

import hashlib
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import requests

from .materials import _parse_pdf
from ..data_layer import CN_TZ

REPORT = re.compile(r"(半年度|年度|第一季度|第三季度|一季度|三季度)报告(?:[（(](?:修订|更新|更正).*?[)）])?$")
MAX_PDF = 40 * 1024 * 1024


def select_announcements(records, as_of):
    cutoff = as_of.astimezone(CN_TZ)
    chosen, reports = {}, set()
    for r in sorted(records, key=lambda r: r.available_at, reverse=True):
        if not r.disclosed_at or max(r.available_at, r.disclosed_at) > cutoff:
            continue
        match = REPORT.search(r.label)
        if match:
            kind = match[1].removeprefix("第")
            if kind in reports:
                continue
            reports.add(kind)
        elif r.available_at < cutoff - timedelta(days=90):
            continue
        chosen[r.record_id] = r
    return sorted(chosen.values(), key=lambda r: not REPORT.search(r.label))


def pdf_url(record):
    parsed = urlsplit(record.url or "")
    query = parse_qs(parsed.query)
    ident = query.get("announcementId", [""])[0]
    if (parsed.hostname != "www.cninfo.com.cn" or not re.fullmatch(r"[0-9]+", ident)
            or query.get("stockCode", [record.symbol])[0] != record.symbol
            or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", record.period or "")):
        raise ValueError("巨潮题录缺少有效公告标识或证券代码不匹配")
    return f"https://static.cninfo.com.cn/finalpage/{record.period}/{ident}.PDF"


def download(url):
    data = bytearray()
    with requests.get(url, stream=True, timeout=(5, 18), allow_redirects=False) as response:
        if response.status_code != 200:
            raise ValueError(f"巨潮返回 HTTP {response.status_code}")
        for chunk in response.iter_content(65536):
            data.extend(chunk)
            if len(data) > MAX_PDF:
                raise ValueError("公告超过 40 MB")
            if len(data) >= 5 and not data.startswith(b"%PDF-"):
                raise ValueError("返回内容不是 PDF")
    return bytes(data)


def load_document(record, directory):
    url = pdf_url(record)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / url.rsplit("/", 1)[1]
    cached = path.exists()
    data = path.read_bytes() if cached else download(url)
    digest = hashlib.sha256(data).hexdigest()
    extracted = directory / f"{digest}.v1.txt"
    if cached and extracted.exists():
        text = extracted.read_bytes().decode("utf-8")
    else:
        text = _parse_pdf(data)
        tmp_text = extracted.with_suffix(f".{uuid4().hex}.tmp")
        try:
            tmp_text.write_bytes(text.encode("utf-8"))
            tmp_text.replace(extracted)
        finally:
            tmp_text.unlink(missing_ok=True)
    if not cached:
        tmp = path.with_suffix(f".{uuid4().hex}.tmp")
        try:
            tmp.write_bytes(data)
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
    return url, digest, text, cached


def fetch_documents(records, store, workers=3):
    directory = Path(store.db_path).parent / "cninfo"
    def fetch(record):
        started = time.monotonic()
        try:
            result = load_document(record, directory)
            error = ""
        except Exception as exc:
            result, error = None, str(exc)[:240]
        store.log_fetch("announcement_pdf", record.symbol, record.record_id,
                        ("cached" if result[3] else "ok") if result else "error",
                        error=error, record_count=int(bool(result)),
                        duration_ms=int((time.monotonic() - started) * 1000))
        return record.record_id, result, error

    with ThreadPoolExecutor(max_workers=max(1, min(workers, 5))) as pool:
        yield from pool.map(fetch, records)
