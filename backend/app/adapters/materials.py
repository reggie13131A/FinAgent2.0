"""材料解析适配器：校验格式、大小、归属与内容；无法解析时保留原因。"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import uuid
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from ..domain.schemas import Evidence, Locator

MAX_BYTES = 10 * 1024 * 1024
ALLOWED_EXTENSIONS = {".txt", ".md", ".csv", ".json", ".pdf"}

CSV_COLUMNS = {
    "metric", "value", "label", "unit", "period", "period_type", "value_type",
    "variable_key", "currency", "segment", "consolidation", "quote",
}


class MaterialRejected(Exception):
    def __init__(self, reason: str, status: str = "rejected"):
        super().__init__(reason)
        self.reason = reason
        self.status = status


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _sanitize_filename(filename: str) -> str:
    name = Path(filename or "upload").name
    name = re.sub(r"[^\w.\-\u4e00-\u9fff]+", "_", name)
    return name[:120] or "upload.txt"


def _decode_text(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise MaterialRejected("文本编码无法识别（支持 UTF-8 / GB18030）")


def _parse_csv(text: str) -> dict[str, Any]:
    reader = csv.DictReader(io.StringIO(text))
    headers = {(h or "").strip().lower() for h in (reader.fieldnames or [])}
    if not headers & CSV_COLUMNS:
        raise MaterialRejected("CSV 缺少可识别的列（至少需要 metric 与 value 列）", status="failed")
    if not {"metric", "value"}.issubset(headers):
        raise MaterialRejected("CSV 表头必须包含 metric 与 value 列", status="failed")
    rows: list[dict[str, Any]] = []
    row_errors: list[str] = []
    for idx, raw in enumerate(reader, start=2):
        row = {(k or "").strip().lower(): (v.strip() if isinstance(v, str) else v) for k, v in raw.items() if k}
        if not row.get("metric") or row.get("value") in (None, ""):
            row_errors.append(f"第 {idx} 行缺少 metric 或 value")
            continue
        try:
            value = Decimal(str(row["value"]).replace(",", ""))
        except (InvalidOperation, ValueError):
            row_errors.append(f"第 {idx} 行 value 不是合法数值：{row.get('value')!r}")
            continue
        rows.append(
            {
                "metric": row["metric"],
                "variable_key": row.get("variable_key") or row["metric"],
                "label": row.get("label") or row["metric"],
                "value": str(value),
                "unit": row.get("unit") or "",
                "period": row.get("period") or None,
                "period_type": row.get("period_type") or "annual",
                "value_type": row.get("value_type") or "actual",
                "currency": row.get("currency") or "CNY",
                "segment": row.get("segment") or None,
                "consolidation": row.get("consolidation") or None,
                "quote": row.get("quote") or "",
            }
        )
    if not rows:
        raise MaterialRejected("CSV 没有可用数据行：" + ("；".join(row_errors[:3]) or "内容为空"), status="failed")
    return {"kind": "table", "rows": rows, "row_errors": row_errors}


def _parse_pdf(data: bytes) -> str:
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        pages = []
        for page in reader.pages:
            pages.append((page.extract_text() or "").replace("\f", "\n"))
        text = "\f".join(pages)
    except Exception as exc:
        raise MaterialRejected(f"PDF 解析失败：{type(exc).__name__}", status="failed") from exc
    if not text.strip():
        raise MaterialRejected("PDF 未提取到文本（可能为扫描件，首版不支持 OCR）", status="failed")
    return text


def parse_material(
    filename: str,
    content: bytes,
    materials_dir: Path,
    content_type: str | None = None,
    case_id: str | None = None,
) -> dict[str, Any]:
    """解析并落盘。返回 material 记录（含 material_id、fingerprint、status、reason 等）。"""
    safe_name = _sanitize_filename(filename)
    ext = Path(safe_name).suffix.lower()
    material_id = f"MAT-{uuid.uuid4().hex[:8].upper()}"
    fingerprint = hashlib.sha256(content).hexdigest()
    base = {
        "material_id": material_id,
        "case_id": case_id,
        "filename": safe_name,
        "fingerprint": fingerprint,
        "mime": content_type or "",
        "size": len(content),
        "created_at": _now(),
    }
    if ext not in ALLOWED_EXTENSIONS:
        return {**base, "status": "rejected", "reason": f"不支持的文件格式 {ext or '(无扩展名)'}；支持：{', '.join(sorted(ALLOWED_EXTENSIONS))}"}
    if len(content) == 0:
        return {**base, "status": "rejected", "reason": "文件内容为空"}
    if len(content) > MAX_BYTES:
        return {**base, "status": "rejected", "reason": f"文件超过大小上限 {MAX_BYTES // (1024 * 1024)}MB"}
    if b"\x00" in content[:4096] and ext != ".pdf":
        return {**base, "status": "rejected", "reason": "文件内容疑似二进制，与扩展名不符"}

    parsed_text: str | None = None
    parsed_json: dict[str, Any] | None = None
    try:
        if ext == ".pdf":
            parsed_text = _parse_pdf(content)
            parsed_json = {"kind": "paged_pdf"}
        elif ext == ".csv":
            text = _decode_text(content)
            parsed_text = text
            parsed_json = _parse_csv(text)
        elif ext == ".json":
            text = _decode_text(content)
            try:
                payload = json.loads(text)
            except json.JSONDecodeError as exc:
                raise MaterialRejected(f"JSON 解析失败：{exc.msg}", status="failed") from exc
            if isinstance(payload, dict) and isinstance(payload.get("rows"), list):
                parsed_json = {"kind": "table", "rows": payload["rows"]}
            else:
                parsed_text = json.dumps(payload, ensure_ascii=False, indent=2)
        else:
            parsed_text = _decode_text(content)
        if not (parsed_text and parsed_text.strip()) and not parsed_json:
            raise MaterialRejected("未解析出任何文本或结构化内容", status="failed")
    except MaterialRejected as exc:
        return {**base, "status": exc.status, "reason": exc.reason}
    except Exception as exc:
        return {**base, "status": "failed", "reason": f"解析失败：{type(exc).__name__}: {exc}"}

    materials_dir.mkdir(parents=True, exist_ok=True)
    stored = materials_dir / f"{material_id}{ext}"
    stored.write_bytes(content)
    return {
        **base,
        "status": "parsed",
        "reason": None,
        "path": str(stored),
        "parsed_text": parsed_text,
        "parsed_json": parsed_json,
    }


def chunks(text, size=700):
    """保留物理页和原文偏移。优先在行尾分块，单行超长时硬切。"""
    offset = 0
    for page, body in enumerate(text.split("\f"), 1):
        pos = 0
        while pos < len(body):
            end = min(pos + size, len(body))
            if end < len(body):
                cut = body.rfind("\n", pos + size // 2, end)
                if cut >= 0:
                    end = cut + 1
            if body[pos:end].strip():
                yield page, offset + pos, offset + end, body[pos:end]
            pos = end
        offset += len(body) + 1


def page_evidence(source, symbol, prefix, text, offset=0, pdf=True):
    for i, (page, start, end, quote) in enumerate(chunks(text), 1):
        yield Evidence(
            evidence_id=f"{prefix}-{i:04d}", source_id=source.source_id,
            company=symbol, quote=quote, available_at=source.disclosed_at,
            locator=Locator(locator_type="pdf_page" if pdf else "text_span",
                            page=page if pdf else None, span=[offset + start, offset + end], quote=quote),
        )
