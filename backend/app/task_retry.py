"""在冻结的证据集上补跑指定失败任务，独立保存版本。"""
from uuid import uuid4

from .pipeline import TASKS, node_investigate, node_evaluate, node_commit, _fail_run


def retry_info(store, case_id, version_id):
    runs = store.list_runs(case_id)
    run = next((r for r in runs if r["version_id"] == version_id and r["status"] == "succeeded"), None)
    if not run or run["mode"] != "coverage":
        return None
    rid = run["run_id"]
    f = store.get_scratch(rid, "findings") or {}
    brief = store.get_scratch(rid, "brief") or {}
    errors = {d["task_id"]: d["error"] for d in f.get("diagnostics", []) if d.get("task_id") and d.get("error")}
    if f.get("service_limited"):
        errors.update(dict.fromkeys(brief.get("required_task_ids", []), "service_limited"))
    for tid in brief.get("required_task_ids", []):
        result = store.get_scratch(rid, "task_result:" + tid) or {}
        batch = result.get("batch") or {}
        if result.get("status") == "succeeded" and not any(v for k, v in batch.items() if k != "task_id"):
            errors[tid] = "empty_batch"
    failed = []
    for tid in brief.get("required_task_ids", []):
        if tid in errors and tid in TASKS:
            reason = "请求超时" if "timeout" in errors[tid].lower() else "任务执行失败"
            failed.append(dict(task_id=tid, title=TASKS[tid].title, reason="模型返回空结果" if errors[tid] == "empty_batch" else reason))
    return {"run_id": rid, "failed": failed}


def prepare_retry(rt, case_id, version_id, selected):
    store = rt.store
    info = retry_info(store, case_id, version_id)
    if not info or not selected or not set(selected) <= {t["task_id"] for t in info["failed"]}:
        raise ValueError("只能补跑当前报告中执行失败的任务")
    if store.get_case(case_id)["current_version_id"] != version_id:
        raise ValueError("请切换到最新版本再补跑")
    if any(r["status"] in ("queued", "running") for r in store.list_runs(case_id)):
        raise ValueError("该报告已有任务在运行")
    old = info["run_id"]
    brief = store.get_scratch(old, "brief")
    collect = store.get_scratch(old, "collect")
    if not collect or not collect.get("admitted"):
        raise ValueError("缺少原始证据集，无法补跑")
    rid = "RUN-" + uuid4().hex[:12]
    tasks = list(dict.fromkeys(selected))
    retry = dict(version_id=version_id, task_ids=tasks, source_run=old)
    budget = "BUD-" + rid
    brief.update(budget_id=budget, parent_version_id=version_id)
    request = store.get_scratch(old, "request") or {}
    store.create_run(rid, case_id, "coverage", version_id, request, rid, None, rid)
    store.create_budget(budget, rid, 2 * len(tasks), 0)
    for key, value in (("retry", retry), ("brief", brief), ("request", request), ("collect", collect),
                       ("metric_dictionary", store.get_scratch(old, "metric_dictionary"))):
        store.put_scratch(rid, key, value)
    store.add_event(rid, case_id, "api", "queued", "仅补跑 " + "、".join(tasks))
    return rid


def investigate_retry(rt, rid):
    run = rt.store.get_run(rid)
    rt.store.update_run(rid, status="running")
    node_investigate(rt, {"run_id": rid, "case_id": run["case_id"]})


def merge_findings(old, new, selected, rid):
    """合并补跑结果。失败任务保留原内容，并把本次失败作为新缺口提交。"""
    failed = {d.get("task_id") for d in new["diagnostics"] if d.get("error")}
    if not set(selected) <= set(new.get("task_ids", [])):
        raise RuntimeError("补跑结果不完整，原版本已保留")
    # 即使全部补跑任务失败，也继续生成一个新版本。原版本的有效论断
    # 保持不变，失败原因通过 diagnostics/gaps 暴露，用户可以继续重试。
    merged = dict(old)
    merged.pop("service_limited", None)
    merged["diagnostics"] = [d for d in old["diagnostics"] if d.get("task_id") not in selected] + new["diagnostics"]
    merged["task_ids"] = list(dict.fromkeys(old.get("task_ids", []) + new["task_ids"]))
    if new.get("service_limited"):
        merged["service_limited"] = new["service_limited"]
    gaps = []
    for gap in old.get("gaps", []):
        if gap["kind"] in ("service_limited", "tool_failure") and set(gap["affected"]) & set(selected):
            remaining = [t for t in gap["affected"] if t not in selected]
            if not remaining:
                continue
            gap = dict(gap, affected=remaining)
            merged["diagnostics"].extend({"task_id": t, "error": "service_limited"} for t in remaining
                                         if not any(d.get("task_id") == t for d in merged["diagnostics"]))
        gaps.append(gap)
    for key, ident in (("gaps", "gap_id"), ("hypotheses", "hypothesis_id"), ("next_checks", "check_id")):
        previous = gaps if key == "gaps" else list(old.get(key, []))
        known = {row[ident] for row in previous}
        for row in new.get(key, []):
            if row[ident] in known:
                row = {**row, ident: row[ident] + "-" + rid}
            known.add(row[ident])
            previous.append(row)
        merged[key] = previous
    for key in ("claims", "candidate_variables", "counter_queries"):
        previous = list(old.get(key, []))
        merged[key] = previous + [item for item in new.get(key, []) if item not in previous]
    return merged


def finish_retry(rt, rid):
    store = rt.store
    run = store.get_run(rid)
    retry = store.get_scratch(rid, "retry")
    old = store.get_scratch(retry["source_run"], "findings")
    new = store.get_scratch(rid, "retry_result") or store.get_scratch(rid, "findings")
    store.put_scratch(rid, "retry_result", new)
    info = retry_info(store, run["case_id"], retry["version_id"])
    for t in info["failed"]:
        if not any(d.get("task_id") == t["task_id"] for d in old["diagnostics"]):
            old["diagnostics"].append({"task_id": t["task_id"], "error": t["reason"]})
    merged = merge_findings(old, new, retry["task_ids"], rid)
    store.put_scratch(rid, "findings", merged)
    state = dict(run_id=rid, case_id=run["case_id"], repair_count=1)
    node_evaluate(rt, state)
    return node_commit(rt, state)


def execute_retry(rt, rid):
    try:
        investigate_retry(rt, rid)
        finish_retry(rt, rid)
    except Exception as exc:
        run = rt.store.get_run(rid)
        if run["status"] != "failed":
            _fail_run(rt, rid, run["case_id"], str(exc), run["stage"])
