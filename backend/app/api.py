"""HTTP 接口层：组装依赖、校验入图前请求、后台执行、SSE、版本读取与导出。"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict

from .adapters.llm import llm_status
from .adapters.materials import parse_material
from .config import Settings, load_settings
from .domain.admission import garbled_text
from .domain.schemas import Snapshot
from .graph import execute_run
from .investment_view import compose
from .task_retry import execute_retry, prepare_retry, retry_info
from . import tracking
from .disclosures import load_disclosures
from .pipeline import Runtime
from .portfolio import returns_matrix
from .position import simulate_portfolio
from .regime import CST, MarketRegimeService, RegimeError
from .formal_render import to_formal_docx
from .render import ExportCheckError, diff_snapshots, render_snapshot, to_docx
from .risk import PortfolioError
from .skill24 import run_formal_gate, skill24_status
from .skills import list_cards
from .store import CaseDeleteConflict, Store
from .use_cases import (
    USE_CASES,
    NotFoundError,
    RequestConflictError,
    RequestValidationError,
    known_companies,
    load_fixtures,
    validate_run_request,
)


class ExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    format: str = "docx"
    delivery: str = "worksheet"


class QuestionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str


def _request_hash(req: Any) -> str:
    return hashlib.sha256(
        json.dumps(req.model_dump(mode="json"), sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    ).hexdigest()


def _purge_checkpoints(path: Path, run_ids: list[str]) -> None:
    """删除档案时顺带清理 LangGraph 检查点（按 thread_id=run_id）；失败不影响删除结果。"""
    if not run_ids or not path.exists():
        return
    import sqlite3

    try:
        conn = sqlite3.connect(str(path), timeout=10)
        try:
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            marks = ",".join("?" for _ in run_ids)
            for table in ("checkpoints", "writes", "checkpoint_blobs", "checkpoint_writes"):
                if table in tables:
                    conn.execute(f"DELETE FROM {table} WHERE thread_id IN ({marks})", run_ids)
            conn.commit()
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 - 检查点清理失败不阻断删除
        pass


def create_app(
    settings: Settings | None = None,
    runtime: Runtime | None = None,
    market_provider: Any = None,
    regime_service: Any = None,
) -> FastAPI:
    settings = settings or load_settings()
    settings.ensure_dirs()
    if runtime is None:
        store = Store(settings.database_path)
        runtime = Runtime(settings=settings, store=store)
    store = runtime.store
    store.recover_interrupted_runs()
    executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="research-run")

    # 每日收盘后自动更新大盘量化快照（默认北京时间 18:05；失败保留上一版快照）
    market_update_state: dict[str, Any] = {
        "auto": settings.market_auto_update,
        "at": f"{settings.market_update_hour:02d}:{settings.market_update_minute:02d}",
        "last_run": None,
        "last_ok": None,
        "last_day": None,
        "last_error": None,
    }

    def _run_market_update() -> dict[str, Any]:
        from .market_snapshot import SnapshotUpdateError, update_market_snapshot

        try:
            summary = update_market_snapshot(settings)
        except SnapshotUpdateError as exc:
            return {"ok": False, "error": exc.message}
        except Exception as exc:  # noqa: BLE001 - 定时任务不得因单次失败中断
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        return {"ok": True, "day": summary.get("day"), "trend": summary.get("trend")}

    # 近期追踪：对已建档的真实 A 股定期采集资讯（skills4.0 六通道），默认每 30 分钟一轮
    tracking_state: dict[str, Any] = {
        "auto": tracking.MONITOR_INTERVAL_MINUTES > 0,
        "interval_minutes": tracking.MONITOR_INTERVAL_MINUTES,
        "last_run": None,
        "last_ok": None,
        "targets": 0,
        "fetched": [],
        "errors": [],
        "window_days": tracking.DEFAULT_FEED_DAYS,
        "skill_ready": (tracking.SKILLS4_DIR / "SKILL.md").exists(),
    }

    async def _tracking_monitor_loop() -> None:
        await asyncio.sleep(20)
        while True:
            try:
                summary = await asyncio.to_thread(tracking.monitor_sweep, store, settings)
                tracking_state.update(
                    last_run=summary.get("at"),
                    last_ok=True,
                    targets=summary.get("targets", 0),
                    fetched=summary.get("fetched", []),
                    errors=summary.get("errors", []),
                )
            except Exception as exc:  # noqa: BLE001 - 定时任务不得因单次失败中断
                tracking_state.update(
                    last_run=datetime.now(CST).isoformat(timespec="seconds"),
                    last_ok=False,
                    errors=[f"{type(exc).__name__}: {exc}"],
                )
            await asyncio.sleep(max(60, tracking.MONITOR_INTERVAL_MINUTES * 60))

    async def _market_daily_loop() -> None:
        while True:
            now = datetime.now(CST)
            target = now.replace(
                hour=settings.market_update_hour, minute=settings.market_update_minute, second=0, microsecond=0
            )
            if target <= now:
                target += timedelta(days=1)
            await asyncio.sleep(max(30.0, (target - now).total_seconds()))
            if target.weekday() >= 5:
                continue  # 周末不跑，避免重复计算同一交易日
            result = await asyncio.to_thread(_run_market_update)
            market_update_state.update(
                last_run=datetime.now(CST).isoformat(timespec="seconds"),
                last_ok=bool(result.get("ok")),
                last_day=result.get("day"),
                last_error=result.get("error"),
            )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        task = asyncio.create_task(_market_daily_loop()) if settings.market_auto_update else None
        track_task = asyncio.create_task(_tracking_monitor_loop()) if tracking.MONITOR_INTERVAL_MINUTES > 0 else None
        yield
        if task is not None:
            task.cancel()
        if track_task is not None:
            track_task.cancel()
        executor.shutdown(wait=False, cancel_futures=False)

    app = FastAPI(title="投研工作台 V2", version="2.0.0", lifespan=lifespan)
    app.state.runtime = runtime
    # 版本快照是不可变的，验证卡、报告章节和证据索引共用同一份渲染结果。
    # 按 case/version 缓存，避免切换标签时重复构造引用映射和数字白名单。
    version_view_cache: dict[tuple[str, str], dict[str, Any]] = {}
    version_view_cache_lock = threading.Lock()
    app.state.market_provider = market_provider
    app.state.market_regime = regime_service or MarketRegimeService(
        settings.market_snapshot_path, settings.market_baseline_snapshot
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:3000", "http://127.0.0.1:3000", "http://localhost:3001", "http://127.0.0.1:3001"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ------------------------------------------------------------------ meta
    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "service": "投研工作台 V2",
            "llm": llm_status(settings),
            "search": {"enabled": settings.search_enabled, "provider": "bocha"},
            "market_update": market_update_state,
            "tracking": tracking_state,
            "use_cases": {k: {"name": v.name, "description": v.description, "deliverable": v.deliverable} for k, v in USE_CASES.items()},
            "skills": list_cards(),
            "demo_companies": runtime.fixtures.get("companies", {}),
            "demo_materials": [
                {"material_id": m["material_id"], "title": m.get("title"), "company": m.get("company"), "doc_type": m.get("doc_type")}
                for m in runtime.fixtures.get("materials", {}).values()
            ],
            "rules_version": "v2.0",
            "skill24": skill24_status(),
        }

    @app.get("/api/skills")
    def skills() -> dict[str, Any]:
        return {"skills": list_cards()}

    # ------------------------------------------------------------- materials
    @app.post("/api/materials")
    async def upload_material(file: UploadFile = File(...), case_id: str | None = Form(default=None)) -> dict[str, Any]:
        content = await file.read()
        record = parse_material(file.filename or "upload.txt", content, settings.materials_dir, file.content_type, case_id)
        store.add_material(record)
        return {
            "material_id": record["material_id"],
            "filename": record["filename"],
            "fingerprint": record["fingerprint"],
            "size": record["size"],
            "status": record["status"],
            "reason": record.get("reason"),
            "parsed_rows": len((record.get("parsed_json") or {}).get("rows", [])) if record.get("parsed_json") else 0,
        }

    @app.get("/api/materials")
    def materials() -> dict[str, Any]:
        rows = store.list_materials()
        return {
            "materials": [
                {
                    "material_id": m["material_id"],
                    "filename": m["filename"],
                    "fingerprint": m["fingerprint"],
                    "size": m["size"],
                    "status": m["status"],
                    "reason": m.get("reason"),
                    "created_at": m["created_at"],
                }
                for m in rows
            ]
        }

    # ------------------------------------------------------------------ runs
    @app.post("/api/runs", status_code=202)
    async def create_run(request: Request, idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")):
        try:
            payload = await request.json()
        except Exception:
            raise HTTPException(status_code=422, detail=["请求体不是合法 JSON"])
        from .domain.schemas import RunRequest

        try:
            req = RunRequest.model_validate(payload)
        except Exception as exc:
            return JSONResponse(status_code=422, content={"detail": [f"请求校验失败：{exc}"]})

        req_hash = _request_hash(req)
        if idempotency_key:
            existing = store.get_idempotency(idempotency_key)
            if existing is not None:
                if existing["request_hash"] != req_hash:
                    raise HTTPException(status_code=409, detail="相同 Idempotency-Key 但请求内容不同")
                run = store.get_run(existing["run_id"])
                return JSONResponse(
                    status_code=202,
                    content={"case_id": run["case_id"], "run_id": run["run_id"], "status": run["status"], "replay": True},
                )

        context = None
        if req.reference_report:
            from .use_cases import normalize_as_of
            ref = req.reference_report
            original = _snapshot_or_404(ref.case_id, ref.version_id)
            if (req.mode != "verify" or req.subject != original.subject
                    or normalize_as_of(req.as_of) != original.as_of):
                raise HTTPException(status_code=422, detail="综合分析必须匹配原研报的公司及截止时刻")
            context = compose(original, app.state.market_regime)
        try:
            brief, case_id, parent_version_id, request_hash = validate_run_request(req, store, runtime.fixtures, settings)
        except RequestValidationError as exc:
            return JSONResponse(status_code=422, content={"detail": exc.errors})
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except RequestConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc))

        run_id = f"RUN-{len(store.list_runs()) + 1:03d}"
        # 防并发重名
        while store.get_run(run_id) is not None:
            run_id = f"RUN-{int(run_id.split('-')[1]) + 1:03d}"
        if context:
            store.put_scratch(run_id, "investment_view", context)
        store.put_scratch(run_id, "brief", brief.model_dump(mode="json"))
        store.put_scratch(run_id, "request", req.model_dump(mode="json"))
        try:
            store.create_run(
                run_id=run_id,
                case_id=case_id,
                mode=req.mode,
                parent_version_id=parent_version_id,
                request_payload=req.model_dump(mode="json"),
                request_hash=req_hash,
                idempotency_key=idempotency_key,
                request_id=req_hash[:12],
            )
        except Exception as exc:
            raise HTTPException(status_code=409, detail=f"创建运行失败：{exc}")
        store.add_event(run_id, case_id, "api", "queued", f"已创建运行（{req.mode}），进入后台执行", None)
        executor.submit(execute_run, runtime, run_id)
        return JSONResponse(status_code=202, content={"case_id": case_id, "run_id": run_id, "status": "queued", "replay": False})

    @app.get("/api/runs")
    def list_runs(case_id: str | None = None) -> dict[str, Any]:
        runs = store.list_runs(case_id)
        return {
            "runs": [
                {
                    "run_id": r["run_id"],
                    "case_id": r["case_id"],
                    "mode": r["mode"],
                    "status": r["status"],
                    "stage": r["stage"],
                    "research_status": r.get("research_status"),
                    "version_id": r.get("version_id"),
                    "parent_version_id": r.get("parent_version_id"),
                    "error": r.get("error"),
                    "created_at": r["created_at"],
                    "updated_at": r["updated_at"],
                }
                for r in runs
            ]
        }

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: str) -> dict[str, Any]:
        run = store.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="运行不存在")
        events = store.list_events(run_id, 0)
        stage_labels = {
            "queued": "排队中", "starting": "准备中", "scope": "确定范围与计划", "collect": "获取与准入材料",
            "investigate": "自主取证", "evaluate": "计算与审查", "commit": "保存版本与结果", "done": "已完成",
            "interrupted": "服务重启中断", "graph": "图执行", "error": "运行异常",
        }
        return {
            "run_id": run["run_id"],
            "case_id": run["case_id"],
            "mode": run["mode"],
            "parent_version_id": run.get("parent_version_id"),
            "request_id": run.get("request_id"),
            "status": run["status"],
            "stage": run["stage"],
            "stage_label": stage_labels.get(run["stage"], run["stage"]),
            "error": run.get("error"),
            "usage": run.get("usage") or {},
            "research_status": run.get("research_status"),
            "version_id": run.get("version_id"),
            "created_at": run["created_at"],
            "updated_at": run["updated_at"],
            "event_count": len(events),
            "last_event": events[-1] if events else None,
        }

    @app.get("/api/runs/{run_id}/events")
    async def run_events(run_id: str, request: Request, last_event_id: int | None = Query(default=None)):
        run = store.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="运行不存在")
        header_last = request.headers.get("Last-Event-ID") or request.headers.get("last-event-id")
        try:
            after = int(header_last) if header_last else (last_event_id or 0)
        except ValueError:
            after = 0

        async def event_stream():
            nonlocal after
            sent_terminal = False
            idle_ticks = 0
            while True:
                if await request.is_disconnected():
                    break
                events = store.list_events(run_id, after)
                for ev in events:
                    after = ev["id"]
                    data = {
                        "id": ev["id"],
                        "run_id": ev["run_id"],
                        "node": ev["node"],
                        "status": ev["status"],
                        "message": ev["message"],
                        "artifact_id": ev.get("artifact_id"),
                        "time": ev["created_at"],
                    }
                    yield f"id: {ev['id']}\nevent: {ev['node']}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                current = store.get_run(run_id)
                if current and current["status"] in ("succeeded", "failed"):
                    tail = store.list_events(run_id, after)
                    if not tail:
                        done = {
                            "id": after,
                            "run_id": run_id,
                            "node": "stream",
                            "status": "done",
                            "message": "运行已结束" if current["status"] == "succeeded" else f"运行失败：{current.get('error')}",
                            "artifact_id": current.get("version_id"),
                            "time": current["updated_at"],
                        }
                        yield f"event: done\ndata: {json.dumps(done, ensure_ascii=False)}\n\n"
                        break
                idle_ticks += 1
                if idle_ticks > 1200:  # 约 180 秒无变化后关闭，前端回退轮询
                    yield "event: ping\ndata: {\"status\":\"idle\"}\n\n"
                    idle_ticks = 0
                await asyncio.sleep(0.15)

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
        )

    # ----------------------------------------------------------------- cases
    @app.get("/api/cases")
    def list_cases() -> dict[str, Any]:
        cases = store.list_cases()
        out = []
        for c in cases:
            versions = store.list_versions(c["case_id"])
            out.append(
                {
                    "case_id": c["case_id"],
                    "subject": c["subject"],
                    "current_version_id": c["current_version_id"],
                    "created_at": c["created_at"],
                    "updated_at": c["updated_at"],
                    "versions": versions,
                }
            )
        return {"cases": out}

    @app.get("/api/cases/{case_id}")
    def get_case(case_id: str) -> dict[str, Any]:
        case = store.get_case(case_id)
        if case is None:
            raise HTTPException(status_code=404, detail="档案不存在")
        return {
            "case_id": case["case_id"],
            "subject": case["subject"],
            "current_version_id": case["current_version_id"],
            "created_at": case["created_at"],
            "updated_at": case["updated_at"],
            "versions": store.list_versions(case_id),
            "runs": [
                {
                    "run_id": r["run_id"], "mode": r["mode"], "status": r["status"], "stage": r["stage"],
                    "version_id": r.get("version_id"), "created_at": r["created_at"], "error": r.get("error"),
                }
                for r in store.list_runs(case_id)
            ],
        }

    @app.delete("/api/cases/{case_id}")
    def delete_case(case_id: str) -> dict[str, Any]:
        case = store.get_case(case_id)
        if case is None:
            raise HTTPException(status_code=404, detail="档案不存在")
        try:
            deleted = store.delete_case(case_id)
        except CaseDeleteConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if deleted is None:
            raise HTTPException(status_code=404, detail="档案不存在")
        with version_view_cache_lock:
            for key in list(version_view_cache):
                if key[0] == case_id:
                    del version_view_cache[key]
        _purge_checkpoints(settings.checkpoint_path, deleted.pop("run_ids", []))
        try:
            import shutil

            shutil.rmtree(tracking.case_dir(settings, case_id), ignore_errors=True)
        except Exception:  # noqa: BLE001 - 追踪目录清理失败不影响删除结果
            pass
        return {"ok": True, "case_id": case_id, "deleted": deleted}

    def _snapshot_or_404(case_id: str, version_id: str) -> Snapshot:
        case = store.get_case(case_id)
        if case is None:
            raise HTTPException(status_code=404, detail="档案不存在")
        snap = store.get_snapshot(case_id, version_id)
        if snap is None:
            raise HTTPException(status_code=404, detail=f"版本 {version_id} 不存在或不属于档案 {case_id}")
        return snap

    @app.get("/api/cases/{case_id}/versions/{version_id}/investment-view")
    def investment_view(case_id: str, version_id: str):
        return compose(_snapshot_or_404(case_id, version_id), app.state.market_regime)

    retry_lock = threading.Lock()

    @app.post("/api/cases/{case_id}/versions/{version_id}/retry", status_code=202)
    def retry_failed_tasks(case_id: str, version_id: str, body: dict[str, list[str]]) -> dict[str, str]:
        _snapshot_or_404(case_id, version_id)
        try:
            with retry_lock:
                rid = prepare_retry(runtime, case_id, version_id, body.get("task_ids", []))
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        executor.submit(execute_retry, runtime, rid)
        return {"run_id": rid, "case_id": case_id, "status": "queued"}

    @app.get("/api/cases/{case_id}/versions/{version_id}")
    def get_version(case_id: str, version_id: str) -> dict[str, Any]:
        snap = _snapshot_or_404(case_id, version_id)
        cache_key = (case_id, version_id)
        with version_view_cache_lock:
            cached = version_view_cache.get(cache_key)
        if cached is None or cached["audit_status"] != snap.audit_status:
            cached = render_snapshot(snap)
            with version_view_cache_lock:
                version_view_cache[cache_key] = cached
                if len(version_view_cache) > 12:
                    del version_view_cache[next(iter(version_view_cache))]
        view = dict(cached, audit_details=snap.audit_details)
        parent_diff = None
        if snap.parent_version_id:
            parent = store.get_snapshot(case_id, snap.parent_version_id)
            if parent is not None:
                parent_diff = diff_snapshots(parent, snap)
        case = store.get_case(case_id)
        view["is_current"] = bool(case and case["current_version_id"] == version_id)
        info = retry_info(store, case_id, version_id)
        view["failed_tasks"] = info["failed"] if info else []
        view["parent_diff"] = parent_diff
        view["versions"] = store.list_versions(case_id)
        return view

    @app.get("/api/cases/{case_id}/versions/{version_id}/diff")
    def version_diff(case_id: str, version_id: str, against: str = Query(...)) -> dict[str, Any]:
        new = _snapshot_or_404(case_id, version_id)
        old = _snapshot_or_404(case_id, against)
        return diff_snapshots(old, new)

    # -------------------------------------------------------------- evidence
    @app.get("/api/evidence/{evidence_id}")
    def get_evidence(evidence_id: str, case_id: str | None = None) -> dict[str, Any]:
        row = store.get_evidence(evidence_id, case_id=case_id)
        if row is None:
            raise HTTPException(status_code=404, detail="证据不存在或不属于该档案")
        payload = row["payload"]
        saved = store.query_one("SELECT payload_json FROM sources WHERE case_id=? AND source_id=?",
                                (row["case_id"], payload["source_id"]))
        source = json.loads(saved["payload_json"]) if saved else None
        context_text = ""
        if source:
            body = source.pop("text_body", None) or ""
            source["has_text_body"] = bool(body)
            locator = payload.get("locator") or {}
            # 旧快照把多条公告挂在同一来源上，读取时按原记录 ID 还原，避免改写历史版本。
            if source["doc_type"] == "announcement" and source["source_id"].startswith("SRC-AK-ANN-") and not body:
                raw = store.query_one("SELECT payload_json FROM records WHERE record_id=? AND kind='announcement'",
                                      (locator.get("record_key"),))
                if raw:
                    record = json.loads(raw["payload_json"])
                    source.update(url=record.get("url"), title=record["label"], disclosed_at=record.get("disclosed_at"))
                elif source["source_id"] == f"SRC-AK-ANN-{payload.get('company')}":
                    source["url"] = None
            quote = payload.get("quote", "")
            span = locator.get("span")
            idx = span[0] if span and body.startswith(quote, span[0]) else body.find(quote)
            if idx >= 0:
                context_text = body[max(0, idx - 120): idx + len(quote) + 120]
        return {
            "evidence_id": evidence_id,
            "case_id": row["case_id"],
            "run_id": row.get("run_id"),
            "status": row["status"],
            "evidence": payload,
            "source": source,
            "context": context_text,
        }

    # ---------------------------------------------------------------- export
    @app.post("/api/cases/{case_id}/versions/{version_id}/export")
    def export_version(case_id: str, version_id: str, body: ExportRequest) -> Any:
        snap = _snapshot_or_404(case_id, version_id)
        if body.format != "docx":
            raise HTTPException(status_code=422, detail=f"仅支持 docx 导出，收到 format={body.format}")
        if body.delivery == "formal":
            gate_dir = settings.data_dir / "exports" / case_id / f"{version_id}-gate"
            gate_docx = gate_dir / f"{case_id}-{version_id}-formal-check.docx"
            try:
                to_formal_docx(snap, gate_docx)
            except ExportCheckError as exc:
                reason = f"正式报告回读校验失败：{exc}"
                details = [
                    {
                        "skill": "yanbao-writer",
                        "skill_version": "2.4",
                        "validator": "validate_report.py",
                        "checked_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
                        "status": "blocked",
                        "blocker_count": 1,
                        "warn_count": 0,
                        "reasons": [reason],
                        "blockers": [{"code": "DOCX-CHECK", "msg": str(exc)}],
                        "warnings": [],
                    }
                ]
                store.update_snapshot_audit(case_id, version_id, "blocked", details)
                return JSONResponse(
                    status_code=409,
                    content={
                        "error": "正式交付被阻断：生成的文档未通过回读校验",
                        "audit_status": "blocked",
                        "reasons": [reason],
                        "warnings": [],
                        "note": "可继续查看已验证卡片；请修正后重试",
                    },
                )
            gate = run_formal_gate(snap, gate_docx, gate_dir)
            status = "passed" if gate["status"] == "passed" else "blocked"
            store.update_snapshot_audit(case_id, version_id, status, [gate])
            if status == "passed":
                return FileResponse(
                    path=str(gate_docx),
                    media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    filename=f"{case_id}-{version_id}-正式报告.docx",
                    headers={"X-Export-Delivery": "formal", "X-Export-Version": version_id, "X-Audit-Status": "passed"},
                )
            return JSONResponse(
                status_code=409,
                content={
                    "error": f"正式交付被阻断：Skill {gate['skill_version']} 门禁未通过（BLOCKER {gate['blocker_count']} 项）",
                    "audit_status": "blocked",
                    "reasons": gate["reasons"],
                    "warnings": gate.get("warn_lines", []),
                    "gate": {
                        "skill": gate["skill"],
                        "skill_version": gate["skill_version"],
                        "validator": gate["validator"],
                        "checked_at": gate["checked_at"],
                        "blocker_count": gate["blocker_count"],
                        "warn_count": gate["warn_count"],
                        "artifacts": gate["artifacts"],
                    },
                    "note": "正式交付需 Skill 2.4 门禁 BLOCKER 清零（含 B28 三表模型留痕）；工作底稿仍可导出",
                },
            )
        if body.delivery == "draft":
            draft_dir = settings.data_dir / "exports" / case_id / f"{version_id}-draft"
            draft_docx = draft_dir / f"{case_id}-{version_id}-broker-draft.docx"
            try:
                to_formal_docx(snap, draft_docx)
            except ExportCheckError as exc:
                return JSONResponse(
                    status_code=409,
                    content={
                        "error": "券商格式底稿回读校验失败，拒绝导出残缺文件",
                        "problems": str(exc).split("；"),
                        "note": "DRAFT 底稿不执行正式交付门禁，但仍须通过正文、引用、图表和链接回读校验",
                    },
                )
            return FileResponse(
                path=str(draft_docx),
                media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                filename=f"{case_id}-{version_id}-券商格式底稿-DRAFT.docx",
                headers={"X-Export-Delivery": "draft", "X-Export-Version": version_id, "X-Draft-Status": "draft"},
            )
        if body.delivery != "worksheet":
            raise HTTPException(status_code=422, detail="delivery 只能是 worksheet、draft 或 formal")
        out_path = settings.data_dir / "exports" / case_id / f"{case_id}-{version_id}-worksheet.docx"
        try:
            to_docx(snap, out_path)
        except ExportCheckError as exc:
            return JSONResponse(
                status_code=409,
                content={
                    "error": "正文与引用检查失败，拒绝导出残缺文件",
                    "problems": str(exc).split("；"),
                    "note": "可继续查看已验证卡片；请修正后重试",
                },
            )
        filename = f"{case_id}-{version_id}-工作底稿.docx"
        return FileResponse(
            path=str(out_path),
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            filename=filename,
            headers={"X-Export-Delivery": "worksheet", "X-Export-Version": version_id},
        )

    # ------------------------------------------------------------- questions
    @app.post("/api/cases/{case_id}/versions/{version_id}/questions")
    def ask_question(case_id: str, version_id: str, body: QuestionRequest) -> dict[str, Any]:
        snap = _snapshot_or_404(case_id, version_id)
        question = body.question.strip()
        if len(question) < 2:
            raise HTTPException(status_code=422, detail="问题过短")
        view = render_snapshot(snap)
        raw_tokens = [t for t in re.split(r"[\s,，。、？?！!；;：:]+", question) if len(t) >= 2]
        tokens: set[str] = set(raw_tokens)
        for tok in raw_tokens:
            # 中文长句补充二元切分，便于匹配证据原文
            for i in range(len(tok) - 1):
                tokens.add(tok[i : i + 2])
        tokens = {t for t in tokens if len(t) >= 2}
        scored: list[tuple[int, dict[str, Any]]] = []
        for cit in view["citations"]:
            if garbled_text(cit["quote"]):
                continue
            haystack = " ".join(filter(None, [cit["quote"], cit["source_title"], cit.get("metric") or "", cit.get("period") or ""]))
            score = sum(1 for t in tokens if t in haystack)
            if score > 0:
                scored.append((score, cit))
        scored.sort(key=lambda x: (-x[0], x[1]["marker"]))
        picked = [c for _, c in scored[:4]]
        if picked:
            parts = [f"根据已保存版本 {version_id} 的已准入证据："]
            for c in picked:
                parts.append(f"[{c['marker']}] {c['quote']}（{c['source_title']}，{c['locator'].get('locator_type')}"
                             + (f"，第 {c['locator'].get('page')} 页" if c["locator"].get("page") else "") + "）")
            answer = " ".join(parts)
        else:
            answer = f"当前版本 {version_id} 中没有与该问题直接相关的已准入证据；以下缺口可能相关：" + (
                "；".join(g["description"] for g in view["gaps"][:3]) if view["gaps"] else "未登记缺口"
            )
        if view["gaps"]:
            answer += " 已登记的缺口：" + "；".join(g["description"] for g in view["gaps"][:3]) + "。"
        return {
            "version_id": version_id,
            "question": question,
            "answer": answer,
            "citations": [{"marker": c["marker"], "evidence_id": c["evidence_id"], "quote": c["quote"], "source_title": c["source_title"]} for c in picked],
            "read_only": True,
            "note": "只读追问：在当前快照上检索并带来源答复，不修改版本",
        }

    # ------------------------------------------------------------ market regime
    @app.get("/api/market/regime")
    def market_regime(as_of: str | None = Query(default=None)) -> Any:
        """沪深300 大盘量化历史回放（只读）。

        交付包语义原样保留：status=ok/stale/no_data，actual_as_of 为实际可用日。
        调用方必须展示 actual_as_of；stale 与 no_data 不得继续当期解读。
        """
        service = getattr(app.state, "market_regime", None)
        if service is None:
            return JSONResponse(
                status_code=503,
                content={"code": "DATA_UNAVAILABLE", "message": "大盘量化服务未配置"},
            )
        try:
            return service.get(as_of)
        except RegimeError as exc:
            return JSONResponse(status_code=exc.status_code, content={"code": exc.code, "message": exc.message})

    @app.get("/api/market/regime/history")
    def market_regime_history(
        as_of: str | None = Query(default=None),
        window: int = Query(default=250),
    ) -> Any:
        """沪深300 历史走势与当前值分位（只读）。

        分位表示当前位置在窗口内的排名，不是预测；返回 points 供前端绘图。
        """
        service = getattr(app.state, "market_regime", None)
        if service is None:
            return JSONResponse(
                status_code=503,
                content={"code": "DATA_UNAVAILABLE", "message": "大盘量化服务未配置"},
            )
        try:
            return service.history(as_of, window)
        except RegimeError as exc:
            return JSONResponse(status_code=exc.status_code, content={"code": exc.code, "message": exc.message})

    # -------------------------------------------------------------- portfolio
    @app.post("/api/portfolio/simulate")
    async def portfolio_simulate(request: Request) -> Any:
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse(
                status_code=422,
                content={"code": "INVALID_INPUT", "message": "请求格式不对"},
            )
        provider = getattr(app.state, "market_provider", None)
        try:
            return await asyncio.to_thread(
                simulate_portfolio, payload, provider=provider, environment=settings.app_env
            )
        except PortfolioError as exc:
            content = {"code": exc.code, "message": exc.message}
            content.update(exc.extra)
            return JSONResponse(status_code=exc.status_code, content=content)

    @app.post("/api/portfolio/returns")
    async def portfolio_returns(request: Request) -> Any:
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse(
                status_code=422,
                content={"code": "INVALID_INPUT", "message": "请求格式不对"},
            )
        provider = getattr(app.state, "market_provider", None)
        try:
            return await asyncio.to_thread(
                returns_matrix, payload, provider=provider, environment=settings.app_env
            )
        except PortfolioError as exc:
            content = {"code": exc.code, "message": exc.message}
            content.update(exc.extra)
            return JSONResponse(status_code=exc.status_code, content=content)

    @app.post("/api/portfolio/disclosures")
    async def portfolio_disclosures(request: Request) -> Any:
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse(
                status_code=422,
                content={"code": "INVALID_INPUT", "message": "请求格式不对"},
            )
        if not isinstance(payload, dict):
            return JSONResponse(
                status_code=422,
                content={"code": "INVALID_INPUT", "message": "请求格式不对"},
            )
        provider = getattr(app.state, "market_provider", None)
        try:
            return await asyncio.to_thread(
                load_disclosures,
                payload.get("etf_codes"),
                payload.get("as_of"),
                provider=provider,
            )
        except PortfolioError as exc:
            content = {"code": exc.code, "message": exc.message}
            content.update(exc.extra)
            return JSONResponse(status_code=exc.status_code, content=content)

    # ---------------------------------------------------------------- tracking
    def _tracking_snapshot(case_id: str, version_id: str | None = None) -> Snapshot:
        case = store.get_case(case_id)
        if case is None:
            raise HTTPException(status_code=404, detail="档案不存在")
        vid = version_id or case.get("current_version_id")
        if not vid:
            raise HTTPException(status_code=409, detail="该档案还没有可用版本，无法近期追踪")
        snap = store.get_snapshot(case_id, vid)
        if snap is None:
            raise HTTPException(status_code=404, detail=f"版本 {vid} 不存在")
        return snap

    def _tracking_error(exc: tracking.TrackingError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"code": exc.code, "message": exc.message})

    @app.get("/api/tracking/{case_id}/overview")
    def tracking_overview(
        case_id: str,
        version: str | None = None,
        days: int = Query(default=tracking.DEFAULT_FEED_DAYS, ge=1, le=60),
        auto: int = 1,
    ) -> Any:
        snap = _tracking_snapshot(case_id, version)
        try:
            return tracking.overview(settings, case_id, snap, days=days, auto=bool(auto))
        except tracking.TrackingError as exc:
            return _tracking_error(exc)

    @app.post("/api/tracking/{case_id}/collect")
    async def tracking_collect(case_id: str, request: Request) -> Any:
        try:
            payload = await request.json()
            if not isinstance(payload, dict):
                payload = {}
        except Exception:
            payload = {}
        snap = _tracking_snapshot(case_id, payload.get("version"))
        days = int(payload.get("days") or tracking.DEFAULT_FEED_DAYS)
        try:
            if payload.get("sync"):
                status = await asyncio.to_thread(tracking.fetch_ticker, settings, case_id, snap, days)
                return {"status": status.get("status"), "collect": status}
            res = tracking.start_collect(settings, case_id, snap, days, force=bool(payload.get("force", True)))
            return {"status": "running" if res.get("started") else ("fresh" if res.get("fresh") else "running"), **res}
        except tracking.TrackingError as exc:
            return _tracking_error(exc)

    @app.post("/api/tracking/{case_id}/briefs")
    async def tracking_create_brief(case_id: str, request: Request) -> Any:
        try:
            payload = await request.json()
            if not isinstance(payload, dict):
                payload = {}
        except Exception:
            payload = {}
        snap = _tracking_snapshot(case_id, payload.get("version"))
        days = int(payload.get("days") or tracking.DEFAULT_BRIEF_TRADING_DAYS)
        try:
            if payload.get("sync"):
                record = await asyncio.to_thread(tracking.generate_brief, settings, case_id, snap, days)
                return {"status": "ok", "brief": record}
            res = tracking.start_brief(settings, case_id, snap, days)
            return {"status": "running", **res}
        except tracking.TrackingError as exc:
            return _tracking_error(exc)

    @app.get("/api/tracking/{case_id}/briefs")
    def tracking_list_briefs(case_id: str) -> Any:
        if store.get_case(case_id) is None:
            raise HTTPException(status_code=404, detail="档案不存在")
        return {"briefs": tracking.list_briefs(settings, case_id)}

    @app.get("/api/tracking/{case_id}/briefs/{brief_id}")
    def tracking_get_brief(case_id: str, brief_id: str) -> Any:
        if store.get_case(case_id) is None:
            raise HTTPException(status_code=404, detail="档案不存在")
        rec = tracking.get_brief(settings, case_id, brief_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="简报不存在")
        return rec

    return app
