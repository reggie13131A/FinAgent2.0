from app.research import DemoResearcher
from app.domain.schemas import ClaimDraft, FindingBatch
from conftest import SAMPLE_B_REQUEST, SAMPLE_A_REQUEST


def test_independent_retry_preserves_success_and_other_failures(env):
    calls = []

    class Flaky(DemoResearcher):
        def run(self, tasks, toolbox):
            calls.append([t.task_id for t in tasks])
            if len(calls) == 1:
                self._task_t_business = self._task_t_facts = self.timeout
            return super().run(tasks, toolbox)

        def timeout(self, task, toolbox):
            raise TimeoutError("timeout")

    env.runtime.researcher_factory = lambda *_: (Flaky(), None)
    run = env.submit(dict(SAMPLE_B_REQUEST, mode="coverage", chapters=["company","financials"]))
    case = run["case_id"]
    first = env.version(case, "V1")
    assert len(first["failed_tasks"]) == 2
    before = env.store.get_snapshot(case, "V1")
    assert "超时" in next(b.text_template for b in before.blocks if b.chapter == "company")
    url = f"/api/cases/{case}/versions/"
    assert env.client.post(url+"V1/retry", json={"task_ids":["T-FINANCIALS"]}).status_code == 409
    for version, task in [(1,"T-BUSINESS"), (2,"T-FACTS")]:
        r = env.client.post(url+f"V{version}/retry", json={"task_ids":[task]})
        assert r.status_code == 202, r.text
        result = env.wait_run(r.json()["run_id"])
        assert result["status"] == "succeeded", result
        assert calls[-1] == [task]
        view = env.version(case, f"V{version+1}")
        assert len(view["failed_tasks"]) == 2-version
        assert view["parent_version_id"] == f"V{version}"
    assert env.store.get_snapshot(case,"V1") == before
    assert env.client.post(url+"V1/retry",json={"task_ids":["T-FACTS"]}).status_code == 409


def test_business_uses_verified_disclosure_only(env):
    class Fallback(DemoResearcher):
        def _task_t_business(self, task, toolbox):
            raise TimeoutError("timeout")

        def _task_t_facts(self, task, toolbox):
            ev = next(iter(toolbox.admitted))
            return FindingBatch(task_id=task.task_id, claims=[
                ClaimDraft(text="主要产品披露", support_evidence_ids=[ev]),
                ClaimDraft(text="主要产品预计打开新市场", claim_type="inferred", support_evidence_ids=[ev]),
                ClaimDraft(text="主要产品9999999万元", support_evidence_ids=[ev]),
            ])

    env.runtime.researcher_factory = lambda *_: (Fallback(), None)
    case = env.submit(dict(SAMPLE_A_REQUEST, mode="coverage", chapters=["company"]))["case_id"]
    snap = env.store.get_snapshot(case, "V1")
    block = next(b for b in snap.blocks if b.chapter == "company")
    assert block.meta["reused"] and block.evidence_ids and "超时" in block.text_template
    assert "预计" not in block.text_template and "9999999" not in block.text_template


def test_rejected_business_is_not_shown_as_missing_or_timeout(env):
    class Rejected(DemoResearcher):
        def _task_t_business(self, task, toolbox):
            return FindingBatch(task_id=task.task_id, claims=[
                ClaimDraft(text="主要产品9999999999万元", support_evidence_ids=[next(iter(toolbox.admitted))])
            ])
    env.runtime.researcher_factory = lambda *_: (Rejected(), None)
    case = env.submit(dict(SAMPLE_A_REQUEST, mode="coverage", chapters=["company"]))["case_id"]
    block = next(b for b in env.store.get_snapshot(case, "V1").blocks if b.chapter == "company")
    assert "未通过证据核验" in block.text_template and "证据不足" not in block.text_template
    assert env.version(case,"V1")["failed_tasks"] == []
