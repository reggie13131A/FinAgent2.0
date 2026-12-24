"""SQLite 业务存储。

六张业务表：cases、runs、sources、evidence、snapshots、events。
其余运行辅助表：materials、idempotency_keys、budgets、usage_log、run_scratch、side_effects。
暂存记录按 run_id 隔离；LangGraph 检查点使用独立数据库。
"""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .domain.schemas import Snapshot


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10].upper()}"


class VersionConflict(Exception):
    """父版本过期：期望的父版本与当前版本不一致。"""


class IdempotencyConflict(Exception):
    """相同幂等键但请求内容不同。"""


class CaseDeleteConflict(Exception):
    """档案仍有运行中的任务，暂不能删除。"""


SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
    case_id TEXT PRIMARY KEY,
    market TEXT NOT NULL,
    ticker TEXT NOT NULL,
    name TEXT NOT NULL,
    subject_json TEXT NOT NULL,
    current_version_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL,
    mode TEXT NOT NULL,
    parent_version_id TEXT,
    request_id TEXT,
    idempotency_key TEXT,
    request_hash TEXT,
    status TEXT NOT NULL,
    stage TEXT NOT NULL,
    research_status TEXT,
    version_id TEXT,
    error TEXT,
    usage_json TEXT,
    request_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sources (
    source_id TEXT NOT NULL,
    case_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (case_id, source_id)
);
CREATE TABLE IF NOT EXISTS evidence (
    evidence_id TEXT NOT NULL,
    case_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    run_id TEXT,
    status TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (case_id, evidence_id)
);
CREATE INDEX IF NOT EXISTS idx_evidence_case ON evidence(case_id, evidence_id);
CREATE TABLE IF NOT EXISTS snapshots (
    version_id TEXT NOT NULL,
    case_id TEXT NOT NULL,
    parent_version_id TEXT,
    schema_version TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (case_id, version_id)
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    case_id TEXT NOT NULL,
    node TEXT NOT NULL,
    status TEXT NOT NULL,
    message TEXT NOT NULL,
    artifact_id TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_run ON events(run_id, id);
CREATE TABLE IF NOT EXISTS materials (
    material_id TEXT PRIMARY KEY,
    case_id TEXT,
    filename TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    mime TEXT,
    size INTEGER,
    status TEXT NOT NULL,
    reason TEXT,
    path TEXT,
    parsed_text TEXT,
    parsed_json TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS idempotency_keys (
    key TEXT PRIMARY KEY,
    request_hash TEXT NOT NULL,
    run_id TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS budgets (
    budget_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    max_model_calls INTEGER NOT NULL,
    max_retrieval_calls INTEGER NOT NULL,
    used_model_calls INTEGER NOT NULL DEFAULT 0,
    used_retrieval_calls INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS usage_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    node TEXT NOT NULL,
    kind TEXT NOT NULL,
    input_fingerprint TEXT,
    amount INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'ok',
    detail TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS run_scratch (
    run_id TEXT NOT NULL,
    key TEXT NOT NULL,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (run_id, key)
);
CREATE TABLE IF NOT EXISTS side_effects (
    effect_key TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    result_json TEXT,
    created_at TEXT NOT NULL
);
-- 数据层：外部数据源标准化记录与抓取留痕
CREATE TABLE IF NOT EXISTS datasets (
    dataset TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    schema_version TEXT NOT NULL,
    description TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS records (
    record_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    symbol TEXT NOT NULL,
    params_key TEXT NOT NULL,
    period TEXT,
    metric TEXT,
    raw_hash TEXT,
    payload_json TEXT NOT NULL,
    fetched_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_records_lookup ON records(kind, symbol, params_key);
-- 同一标准记录可属于多个查询参数集合；成员关系与记录本体分离，避免重叠区间互相覆盖缓存
CREATE TABLE IF NOT EXISTS record_cache (
    kind TEXT NOT NULL,
    symbol TEXT NOT NULL,
    params_key TEXT NOT NULL,
    record_id TEXT NOT NULL,
    PRIMARY KEY (kind, symbol, params_key, record_id)
);
-- 旧版本没有独立成员关系；首次访问会重新抓取并建立完整缓存，避免信任已被覆盖的旧 params_key
CREATE TABLE IF NOT EXISTS fetch_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    symbol TEXT NOT NULL,
    params_key TEXT NOT NULL,
    status TEXT NOT NULL,
    error TEXT,
    record_count INTEGER NOT NULL DEFAULT 0,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_fetch_log_lookup ON fetch_log(kind, symbol, params_key, id);
"""


class Store:
    def __init__(self, db_path: str | Path):
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        # executescript 会隐式提交，必须在事务外执行
        self._conn().executescript(SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.db_path, timeout=30, isolation_level=None, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=30000")
            conn.execute("PRAGMA foreign_keys=ON")
            self._local.conn = conn
        return conn

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        conn = self._conn()
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        return list(self._conn().execute(sql, params).fetchall())

    def query_one(self, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Row | None:
        return self._conn().execute(sql, params).fetchone()

    # ---------------------------------------------------------------- 数据层
    def save_records(self, kind: str, provider: str, symbol: str, params_key: str, records: list[Any], schema_version: str) -> None:
        """保存标准化数据记录（按 record_id 幂等覆盖），并登记数据集元信息。"""
        ts = now_iso()
        with self.tx() as conn:
            conn.execute(
                "INSERT INTO datasets(dataset, provider, schema_version, description, created_at) VALUES (?,?,?,?,?)"
                " ON CONFLICT(dataset) DO UPDATE SET provider=excluded.provider, schema_version=excluded.schema_version",
                (kind, provider, schema_version, f"{provider} {kind}", ts),
            )
            # 刷新只替换本次查询的成员。保留历史 records 供旧证据按 ID 回查。
            conn.execute("DELETE FROM record_cache WHERE kind=? AND symbol=? AND params_key=?",
                         (kind, symbol, params_key))
            for rec in records:
                payload = rec.model_dump(mode="json") if hasattr(rec, "model_dump") else dict(rec)
                conn.execute(
                    "INSERT INTO records(record_id, kind, symbol, params_key, period, metric, raw_hash, payload_json, fetched_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?)"
                    " ON CONFLICT(record_id) DO UPDATE SET payload_json=excluded.payload_json,"
                    " params_key=excluded.params_key, fetched_at=excluded.fetched_at",
                    (
                        payload["record_id"], kind, symbol, params_key, payload.get("period"), payload.get("metric"),
                        payload.get("raw_hash"), json.dumps(payload, ensure_ascii=False), payload.get("fetched_at") or ts,
                    ),
                )
                conn.execute(
                    "INSERT OR IGNORE INTO record_cache(kind, symbol, params_key, record_id) VALUES (?,?,?,?)",
                    (kind, symbol, params_key, payload["record_id"]),
                )

    def list_records(self, kind: str, symbol: str, params_key: str) -> list[Any]:
        from .data_layer import DataRecord  # 延迟导入，避免循环依赖

        rows = self.query(
            "SELECT r.payload_json FROM record_cache c JOIN records r ON r.record_id=c.record_id"
            " WHERE c.kind=? AND c.symbol=? AND c.params_key=? ORDER BY r.period DESC, r.metric",
            (kind, symbol, params_key),
        )
        return [DataRecord.model_validate(json.loads(r["payload_json"])) for r in rows]

    def log_fetch(self, kind: str, symbol: str, params_key: str, status: str, error: str = "", record_count: int = 0, duration_ms: int = 0) -> None:
        with self.tx() as conn:
            conn.execute(
                "INSERT INTO fetch_log(kind, symbol, params_key, status, error, record_count, duration_ms, created_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (kind, symbol, params_key, status, error, record_count, duration_ms, now_iso()),
            )

    def last_fetch(self, kind: str, symbol: str, params_key: str) -> str | None:
        row = self.query_one(
            "SELECT created_at FROM fetch_log WHERE kind=? AND symbol=? AND params_key=? AND status='ok' ORDER BY id DESC LIMIT 1",
            (kind, symbol, params_key),
        )
        return row["created_at"] if row else None

    # ------------------------------------------------------------------ cases
    def create_case(self, subject: dict[str, Any]) -> str:
        with self.tx() as conn:
            # 按现有最大编号递增，避免历史删除/失败留下空档时与已有 case_id 冲突
            max_n = 0
            for row in conn.execute("SELECT case_id FROM cases").fetchall():
                suffix = str(row["case_id"]).rsplit("-", 1)[-1]
                if suffix.isdigit():
                    max_n = max(max_n, int(suffix))
            case_id = f"CASE-{max_n + 1:03d}"
            ts = now_iso()
            conn.execute(
                "INSERT INTO cases(case_id, market, ticker, name, subject_json, current_version_id, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (case_id, subject["market"], subject["ticker"], subject["name"], json.dumps(subject, ensure_ascii=False), None, ts, ts),
            )
            return case_id

    def get_case(self, case_id: str) -> dict[str, Any] | None:
        row = self.query_one("SELECT * FROM cases WHERE case_id=?", (case_id,))
        if not row:
            return None
        data = dict(row)
        data["subject"] = json.loads(data.pop("subject_json"))
        return data

    def list_cases(self) -> list[dict[str, Any]]:
        rows = self.query("SELECT * FROM cases ORDER BY created_at DESC")
        result = []
        for row in rows:
            data = dict(row)
            data["subject"] = json.loads(data.pop("subject_json"))
            result.append(data)
        return result

    def delete_case(self, case_id: str) -> dict[str, Any] | None:
        """删除档案及其版本、运行、证据与来源；返回删除统计，档案不存在返回 None。

        运行中的档案拒绝删除（CaseDeleteConflict），避免后台执行中的任务写入已删除档案。
        """
        with self.tx() as conn:
            row = conn.execute("SELECT case_id FROM cases WHERE case_id=?", (case_id,)).fetchone()
            if row is None:
                return None
            active = conn.execute(
                "SELECT COUNT(*) AS n FROM runs WHERE case_id=? AND status IN ('queued','running')", (case_id,)
            ).fetchone()["n"]
            if active:
                raise CaseDeleteConflict(f"档案 {case_id} 还有 {active} 个运行中的任务，请等待结束后再删除")
            run_rows = conn.execute("SELECT run_id FROM runs WHERE case_id=?", (case_id,)).fetchall()
            run_ids = [r["run_id"] for r in run_rows]

            def _delete(sql_prefix: str) -> int:
                return conn.execute(sql_prefix, (case_id,)).rowcount

            deleted = {
                "versions": _delete("DELETE FROM snapshots WHERE case_id=?"),
                "runs": _delete("DELETE FROM runs WHERE case_id=?"),
                "evidence": _delete("DELETE FROM evidence WHERE case_id=?"),
                "sources": _delete("DELETE FROM sources WHERE case_id=?"),
                "events": _delete("DELETE FROM events WHERE case_id=?"),
            }
            if run_ids:
                marks = ",".join("?" for _ in run_ids)
                for table, column in (
                    ("run_scratch", "run_id"),
                    ("usage_log", "run_id"),
                    ("side_effects", "run_id"),
                    ("idempotency_keys", "run_id"),
                    ("budgets", "run_id"),
                ):
                    conn.execute(f"DELETE FROM {table} WHERE {column} IN ({marks})", run_ids)
            conn.execute("DELETE FROM budgets WHERE budget_id=?", (f"BUD-{case_id}",))
            conn.execute("DELETE FROM cases WHERE case_id=?", (case_id,))
        return {"run_ids": run_ids, **deleted}

    # ------------------------------------------------------------------- runs
    def create_run(
        self,
        run_id: str,
        case_id: str,
        mode: str,
        parent_version_id: str | None,
        request_payload: dict[str, Any],
        request_hash: str,
        idempotency_key: str | None,
        request_id: str | None = None,
    ) -> None:
        ts = now_iso()
        with self.tx() as conn:
            conn.execute(
                "INSERT INTO runs(run_id, case_id, mode, parent_version_id, request_id, idempotency_key, request_hash,"
                " status, stage, created_at, updated_at, request_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    run_id, case_id, mode, parent_version_id, request_id, idempotency_key, request_hash,
                    "queued", "queued", ts, ts, json.dumps(request_payload, ensure_ascii=False, default=str),
                ),
            )
            if idempotency_key:
                conn.execute(
                    "INSERT INTO idempotency_keys(key, request_hash, run_id, created_at) VALUES (?,?,?,?)",
                    (idempotency_key, request_hash, run_id, ts),
                )

    def get_idempotency(self, key: str) -> dict[str, Any] | None:
        row = self.query_one("SELECT * FROM idempotency_keys WHERE key=?", (key,))
        return dict(row) if row else None

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        row = self.query_one("SELECT * FROM runs WHERE run_id=?", (run_id,))
        if not row:
            return None
        data = dict(row)
        data["usage"] = json.loads(data["usage_json"]) if data.get("usage_json") else {}
        data["request"] = json.loads(data["request_json"]) if data.get("request_json") else {}
        return data

    def list_runs(self, case_id: str | None = None) -> list[dict[str, Any]]:
        if case_id:
            rows = self.query("SELECT * FROM runs WHERE case_id=? ORDER BY created_at DESC", (case_id,))
        else:
            rows = self.query("SELECT * FROM runs ORDER BY created_at DESC")
        out = []
        for row in rows:
            data = dict(row)
            data["usage"] = json.loads(data["usage_json"]) if data.get("usage_json") else {}
            out.append(data)
        return out

    def update_run(self, run_id: str, **fields: Any) -> None:
        if not fields:
            return
        allowed = {"status", "stage", "research_status", "version_id", "error", "usage_json"}
        sets, params = [], []
        for key, value in fields.items():
            if key not in allowed:
                raise ValueError(f"不允许更新字段 {key}")
            sets.append(f"{key}=?")
            params.append(json.dumps(value, ensure_ascii=False) if key == "usage_json" else value)
        sets.append("updated_at=?")
        params.append(now_iso())
        params.append(run_id)
        with self.tx() as conn:
            conn.execute(f"UPDATE runs SET {', '.join(sets)} WHERE run_id=?", tuple(params))

    def recover_interrupted_runs(self) -> int:
        """进程启动时扫描中断运行：标记为 failed，保留原因，不产生版本。"""
        with self.tx() as conn:
            cur = conn.execute(
                "UPDATE runs SET status='failed', stage='interrupted', error=?, updated_at=?"
                " WHERE status IN ('queued','running')",
                ("服务重启导致运行中断；可凭原 run_id 续看事件或重新发起运行", now_iso()),
            )
            return cur.rowcount

    # ---------------------------------------------------------------- sources
    def upsert_source(self, case_id: str, source: dict[str, Any]) -> None:
        with self.tx() as conn:
            conn.execute(
                "INSERT INTO sources(source_id, case_id, payload_json, created_at) VALUES (?,?,?,?)"
                " ON CONFLICT(case_id, source_id) DO UPDATE SET payload_json=excluded.payload_json",
                (source["source_id"], case_id, json.dumps(source, ensure_ascii=False), now_iso()),
            )

    def list_sources(self, case_id: str) -> list[dict[str, Any]]:
        rows = self.query("SELECT payload_json FROM sources WHERE case_id=? ORDER BY created_at", (case_id,))
        return [json.loads(r["payload_json"]) for r in rows]

    # --------------------------------------------------------------- evidence
    def upsert_evidence(self, case_id: str, run_id: str | None, evidence: dict[str, Any]) -> None:
        self.save_evidence_batch(case_id, run_id, [evidence])

    def save_evidence_batch(self, case_id, run_id, records):
        timestamp = now_iso()
        with self.tx() as conn:
            conn.executemany(
                "INSERT INTO evidence(evidence_id, case_id, source_id, run_id, status, payload_json, created_at)"
                " VALUES (?,?,?,?,?,?,?) ON CONFLICT(case_id, evidence_id) DO UPDATE SET status=excluded.status,"
                " source_id=excluded.source_id, payload_json=excluded.payload_json, run_id=excluded.run_id",
                ((e["evidence_id"], case_id, e["source_id"], run_id, e.get("admission_status", "pending"),
                  json.dumps(e, ensure_ascii=False), timestamp) for e in records),
            )

    def get_evidence(self, evidence_id: str, case_id: str | None = None) -> dict[str, Any] | None:
        if case_id:
            row = self.query_one("SELECT * FROM evidence WHERE case_id=? AND evidence_id=?", (case_id, evidence_id))
        else:
            row = self.query_one(
                "SELECT * FROM evidence WHERE evidence_id=? ORDER BY created_at DESC LIMIT 1", (evidence_id,)
            )
        if not row:
            return None
        data = dict(row)
        data["payload"] = json.loads(data["payload_json"])
        return data

    def list_evidence(self, case_id: str) -> list[dict[str, Any]]:
        rows = self.query("SELECT payload_json FROM evidence WHERE case_id=? ORDER BY evidence_id", (case_id,))
        return [json.loads(r["payload_json"]) for r in rows]

    # -------------------------------------------------------------- snapshots
    def save_snapshot(self, snapshot: Snapshot, expected_parent_id: str | None) -> None:
        """在事务中比较预期父版本与当前版本；全部写入通过后才推进当前版本指针。"""
        payload = snapshot.model_dump_json()
        ts = now_iso()
        with self.tx() as conn:
            case_row = conn.execute("SELECT current_version_id FROM cases WHERE case_id=?", (snapshot.case_id,)).fetchone()
            if case_row is None:
                raise VersionConflict(f"档案 {snapshot.case_id} 不存在")
            current = case_row["current_version_id"]
            if current != expected_parent_id:
                raise VersionConflict(
                    f"父版本过期：期望 {expected_parent_id or '无'}，当前版本为 {current or '无'}"
                )
            conn.execute(
                "INSERT INTO snapshots(version_id, case_id, parent_version_id, schema_version, payload_json, created_at)"
                " VALUES (?,?,?,?,?,?)",
                (snapshot.version_id, snapshot.case_id, snapshot.parent_version_id, snapshot.schema_version, payload, ts),
            )
            cur = conn.execute(
                "UPDATE cases SET current_version_id=?, updated_at=? WHERE case_id=? AND current_version_id IS ?",
                (snapshot.version_id, ts, snapshot.case_id, current),
            )
            if cur.rowcount != 1:
                raise VersionConflict("版本指针已被并发修改")

    def get_snapshot(self, case_id: str, version_id: str) -> Snapshot | None:
        row = self.query_one(
            "SELECT payload_json FROM snapshots WHERE case_id=? AND version_id=?", (case_id, version_id)
        )
        if not row:
            return None
        return Snapshot.model_validate_json(row["payload_json"])

    def update_snapshot_audit(
        self, case_id: str, version_id: str, audit_status: str, audit_details: list[dict[str, Any]]
    ) -> Snapshot | None:
        """回写正式交付门禁结果（不改变版本内容与当前版本指针）。"""
        with self.tx() as conn:
            row = conn.execute(
                "SELECT payload_json FROM snapshots WHERE case_id=? AND version_id=?", (case_id, version_id)
            ).fetchone()
            if row is None:
                return None
            data = json.loads(row["payload_json"])
            data["audit_status"] = audit_status
            data["audit_details"] = audit_details
            conn.execute(
                "UPDATE snapshots SET payload_json=? WHERE case_id=? AND version_id=?",
                (json.dumps(data, ensure_ascii=False), case_id, version_id),
            )
        return Snapshot.model_validate(data)

    def get_current_snapshot(self, case_id: str) -> Snapshot | None:
        case = self.get_case(case_id)
        if not case or not case["current_version_id"]:
            return None
        return self.get_snapshot(case_id, case["current_version_id"])

    def list_versions(self, case_id: str) -> list[dict[str, Any]]:
        rows = self.query(
            "SELECT version_id, parent_version_id, created_at, payload_json FROM snapshots WHERE case_id=?"
            " ORDER BY created_at, version_id",
            (case_id,),
        )
        out = []
        for row in rows:
            snap = json.loads(row["payload_json"])
            out.append(
                {
                    "version_id": row["version_id"],
                    "parent_version_id": row["parent_version_id"],
                    "created_at": row["created_at"],
                    "research_status": snap.get("research_status"),
                    "audit_status": snap.get("audit_status"),
                    "check_status": snap.get("check_status"),
                    "mode": snap.get("mode"),
                    "question": snap.get("question"),
                    "as_of": snap.get("as_of"),
                }
            )
        return out

    def next_version_id(self, case_id: str) -> str:
        rows = self.query("SELECT version_id FROM snapshots WHERE case_id=?", (case_id,))
        max_n = 0
        for row in rows:
            vid = row["version_id"]
            if vid.startswith("V") and vid[1:].isdigit():
                max_n = max(max_n, int(vid[1:]))
        return f"V{max_n + 1}"

    # ----------------------------------------------------------------- events
    def add_event(self, run_id: str, case_id: str, node: str, status: str, message: str, artifact_id: str | None = None) -> int:
        with self.tx() as conn:
            cur = conn.execute(
                "INSERT INTO events(run_id, case_id, node, status, message, artifact_id, created_at) VALUES (?,?,?,?,?,?,?)",
                (run_id, case_id, node, status, message, artifact_id, now_iso()),
            )
            return int(cur.lastrowid)

    def list_events(self, run_id: str, after_id: int = 0) -> list[dict[str, Any]]:
        rows = self.query(
            "SELECT * FROM events WHERE run_id=? AND id>? ORDER BY id", (run_id, after_id)
        )
        return [dict(r) for r in rows]

    # -------------------------------------------------------------- materials
    def add_material(self, material: dict[str, Any]) -> None:
        with self.tx() as conn:
            conn.execute(
                "INSERT INTO materials(material_id, case_id, filename, fingerprint, mime, size, status, reason, path,"
                " parsed_text, parsed_json, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    material["material_id"], material.get("case_id"), material["filename"], material["fingerprint"],
                    material.get("mime"), material.get("size"), material["status"], material.get("reason"),
                    material.get("path"), material.get("parsed_text"),
                    json.dumps(material.get("parsed_json"), ensure_ascii=False) if material.get("parsed_json") else None,
                    now_iso(),
                ),
            )

    def get_material(self, material_id: str) -> dict[str, Any] | None:
        row = self.query_one("SELECT * FROM materials WHERE material_id=?", (material_id,))
        if not row:
            return None
        data = dict(row)
        if data.get("parsed_json"):
            data["parsed_json"] = json.loads(data["parsed_json"])
        return data

    def list_materials(self) -> list[dict[str, Any]]:
        rows = self.query("SELECT * FROM materials ORDER BY created_at DESC")
        out = []
        for row in rows:
            data = dict(row)
            if data.get("parsed_json"):
                data["parsed_json"] = json.loads(data["parsed_json"])
            out.append(data)
        return out

    # ---------------------------------------------------------------- budgets
    def create_budget(self, budget_id: str, run_id: str, max_model_calls: int, max_retrieval_calls: int) -> None:
        with self.tx() as conn:
            conn.execute(
                "INSERT INTO budgets(budget_id, run_id, max_model_calls, max_retrieval_calls) VALUES (?,?,?,?)",
                (budget_id, run_id, max_model_calls, max_retrieval_calls),
            )

    def get_budget(self, budget_id: str) -> dict[str, Any] | None:
        row = self.query_one("SELECT * FROM budgets WHERE budget_id=?", (budget_id,))
        return dict(row) if row else None

    def reserve_budget(self, budget_id: str, kind: str, amount: int = 1) -> bool:
        """原子预留：先预留再调用，重试和补证均计入。"""
        if kind not in {"model", "retrieval"}:
            raise ValueError(kind)
        col_used = f"used_{kind}_calls"
        col_max = f"max_{kind}_calls"
        with self.tx() as conn:
            cur = conn.execute(
                f"UPDATE budgets SET {col_used}={col_used}+? WHERE budget_id=? AND {col_used}+? <= {col_max}",
                (amount, budget_id, amount),
            )
            return cur.rowcount == 1

    def refund_budget(self, budget_id: str, kind: str, amount: int = 1) -> None:
        col_used = f"used_{kind}_calls"
        with self.tx() as conn:
            conn.execute(f"UPDATE budgets SET {col_used}=MAX({col_used}-?,0) WHERE budget_id=?", (amount, budget_id))

    def log_usage(self, run_id: str, node: str, kind: str, input_fingerprint: str = "", amount: int = 1,
                  status: str = "ok", detail: str = "") -> None:
        with self.tx() as conn:
            conn.execute(
                "INSERT INTO usage_log(run_id, node, kind, input_fingerprint, amount, status, detail, created_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (run_id, node, kind, input_fingerprint, amount, status, detail, now_iso()),
            )

    def usage_summary(self, run_id: str) -> dict[str, Any]:
        rows = self.query(
            "SELECT kind, status, COUNT(*) AS calls, COALESCE(SUM(amount),0) AS amount FROM usage_log"
            " WHERE run_id=? GROUP BY kind, status",
            (run_id,),
        )
        summary: dict[str, Any] = {"by_kind": {}, "total_model_calls": 0, "total_retrieval_calls": 0, "unknown_billing": 0}
        for row in rows:
            kind = row["kind"]
            entry = summary["by_kind"].setdefault(kind, {"calls": 0, "amount": 0, "by_status": {}})
            entry["calls"] += int(row["calls"])
            entry["amount"] += int(row["amount"])
            entry["by_status"][row["status"]] = int(row["calls"])
            if kind == "model":
                summary["total_model_calls"] += int(row["amount"])
            if kind == "retrieval":
                summary["total_retrieval_calls"] += int(row["amount"])
        summary["unknown_billing"] = summary["by_kind"].get("model", {}).get("by_status", {}).get("unknown", 0)
        return summary

    # ----------------------------------------------------------------- scratch
    def put_scratch(self, run_id: str, key: str, value: Any) -> None:
        with self.tx() as conn:
            conn.execute(
                "INSERT INTO run_scratch(run_id, key, value_json, updated_at) VALUES (?,?,?,?)"
                " ON CONFLICT(run_id, key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                (run_id, key, json.dumps(value, ensure_ascii=False, default=str), now_iso()),
            )

    def get_scratch(self, run_id: str, key: str) -> Any | None:
        row = self.query_one("SELECT value_json FROM run_scratch WHERE run_id=? AND key=?", (run_id, key))
        return json.loads(row["value_json"]) if row else None

    # ----------------------------------------------------------- side effects
    def run_side_effect_once(self, effect_key: str, run_id: str, fn: Any) -> Any:
        """幂等副作用：同一 (运行, 节点, 输入指纹, 尝试轮次) 只执行一次。"""
        row = self.query_one("SELECT result_json FROM side_effects WHERE effect_key=?", (effect_key,))
        if row:
            return json.loads(row["result_json"]) if row["result_json"] else None
        result = fn()
        with self.tx() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO side_effects(effect_key, run_id, result_json, created_at) VALUES (?,?,?,?)",
                (effect_key, run_id, json.dumps(result, ensure_ascii=False, default=str), now_iso()),
            )
        return result
