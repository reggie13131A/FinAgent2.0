"""LangGraph 主图：五个节点 + 一次有界补证条件。

graph.py 只维护节点依赖与路由条件，不做文档解析和提示词拼接。
流程图是运行顺序的唯一真源；State 只放路由所需的小字段和产物引用。
"""
from __future__ import annotations

import sqlite3
from functools import partial
from typing import Any, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from .pipeline import Runtime, _emit, _fail_run, node_collect, node_commit, node_evaluate, node_investigate, node_scope
from .store import VersionConflict


class ResearchState(TypedDict, total=False):
    # 身份
    run_id: str
    case_id: str
    parent_version_id: str | None
    request_id: str | None
    # 本次输入
    brief_id: str
    changed_keys: list[str]
    required_task_ids: list[str]
    # 产物引用
    evidence_set_id: str
    findings_id: str
    evaluation_id: str
    version_id: str
    # 控制
    repair_count: int
    gap_ids: list[str]
    budget_id: str
    execution_errors: list[dict[str, Any]]
    collect_only: bool


def route_after_collect(state: ResearchState) -> str:
    """只采集或完全无材料 → commit；有可用证据 → investigate。"""
    if state.get("collect_only"):
        return "commit"
    if not state.get("evidence_set_id"):
        return "commit"
    return "investigate"


def route_after_evaluate(state: ResearchState) -> str:
    """有明确缺口且允许补证（repair_count 已在 evaluate 中递增为 1）→ collect；否则 commit。"""
    if state.get("gap_ids") and int(state.get("repair_count") or 0) == 1:
        return "collect"
    return "commit"


def build_graph(runtime: Runtime, checkpointer: Any = None) -> Any:
    graph = StateGraph(ResearchState)
    graph.add_node("scope", partial(node_scope, runtime))
    graph.add_node("collect", partial(node_collect, runtime))
    graph.add_node("investigate", partial(node_investigate, runtime))
    graph.add_node("evaluate", partial(node_evaluate, runtime))
    graph.add_node("commit", partial(node_commit, runtime))

    graph.add_edge(START, "scope")
    graph.add_edge("scope", "collect")
    graph.add_conditional_edges("collect", route_after_collect, {"commit": "commit", "investigate": "investigate"})
    graph.add_edge("investigate", "evaluate")
    graph.add_conditional_edges("evaluate", route_after_evaluate, {"collect": "collect", "commit": "commit"})
    graph.add_edge("commit", END)
    return graph.compile(checkpointer=checkpointer)


def _open_checkpointer(runtime: Runtime) -> tuple[SqliteSaver, sqlite3.Connection]:
    path = str(runtime.settings.checkpoint_path)
    runtime.settings.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    saver = SqliteSaver(conn)
    try:
        saver.setup()
    except Exception:
        # 表已存在或版本差异时忽略，首次写入会自动建表
        pass
    return saver, conn


def execute_run(runtime: Runtime, run_id: str) -> None:
    """执行一次运行：每个 run_id 对应独立 thread_id，持久化副作用以幂等键保护。"""
    store = runtime.store
    run = store.get_run(run_id)
    if run is None:
        return
    case_id = run["case_id"]
    store.update_run(run_id, status="running", stage="starting")
    saver, conn = _open_checkpointer(runtime)
    try:
        graph = build_graph(runtime, saver)
        initial: ResearchState = {
            "run_id": run_id,
            "case_id": case_id,
            "request_id": run.get("request_id"),
            "repair_count": 0,
            "gap_ids": [],
            "execution_errors": [],
        }
        config = {"configurable": {"thread_id": run_id}, "recursion_limit": 30}
        graph.invoke(initial, config)
        after = store.get_run(run_id)
        if after and after["status"] not in ("succeeded", "failed"):
            _fail_run(runtime, run_id, case_id, "图执行结束但未保存版本", "graph")
        store.update_run(run_id, usage_json=store.usage_summary(run_id))
    except VersionConflict:
        # commit 节点已记录失败原因（父版本过期 / 并发修改）
        store.update_run(run_id, usage_json=store.usage_summary(run_id))
    except Exception as exc:  # 运营故障：运行失败且不产生新版本
        _fail_run(runtime, run_id, case_id, f"{type(exc).__name__}: {exc}", "graph")
        store.update_run(run_id, usage_json=store.usage_summary(run_id))
    finally:
        conn.close()
