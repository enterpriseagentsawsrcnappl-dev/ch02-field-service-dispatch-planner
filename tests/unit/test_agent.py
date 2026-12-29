import time

import pytest

from app.agent import DispatchPlanner
from app.config import Settings
from app.llm import OfflineModel
from app.seed import DEMO_DATE, DEPOT, generate_jobs, generate_technicians
from app.store import MemoryStore
from app.tools import HaversineEstimator, publish_plan
from app.seed import seed


def _planner(store, scopes=None, target=60.0):
    kwargs = {"scopes": scopes} if scopes is not None else {}
    return DispatchPlanner(store, OfflineModel(), HaversineEstimator(), Settings(replan_timeout_s=target), **kwargs)


def _day_store(offset: int, n: int = 50) -> MemoryStore:
    s = MemoryStore()
    seed(s)
    for t in generate_technicians(10, DEPOT["id"]):
        s.put("technician", t)
    for j in generate_jobs(n, DEPOT["id"], DEMO_DATE, offset=offset):
        s.put("job", j)
    return s


def test_fifty_job_days_need_no_manual_edit_for_at_least_90_percent_of_plans():
    # PRD acceptance: at least 90% of plans need no manual edit. Ten synthetic 50-job days.
    days = 10
    clean = 0
    for k in range(days):
        store = _day_store(offset=k * 50)
        result = _planner(store).draft(DEPOT["id"], DEMO_DATE)
        assert result["status"] == "draft_stored"
        clean += not result["plan"]["needs_manual_edit"]
    assert clean / days >= 0.90, f"{clean}/{days} clean"


def test_replan_after_a_job_change_completes_under_sixty_seconds():
    store = _day_store(offset=0)
    planner = _planner(store)
    assert planner.draft(DEPOT["id"], DEMO_DATE)["status"] == "draft_stored"
    started = time.monotonic()
    result = planner.replan(DEPOT["id"], DEMO_DATE, {"type": "cancelled", "job_id": "G-2026-07-14-001"})
    assert result["status"] == "draft_stored" and time.monotonic() - started < 60
    assert result["within_target"] is True and result["plan"]["version"] == 2
    assert result["plan"]["reason"].startswith("job_changed: cancelled")


def test_no_technician_is_given_a_job_they_lack_the_skill_for():
    for k in range(3):
        store = _day_store(offset=k * 50)
        plan = _planner(store).draft(DEPOT["id"], DEMO_DATE)["plan"]
        techs = {t["id"]: t for t in store.list("technician")}
        jobs = {j["id"]: j for j in store.list("job")}
        for tech_id, route in plan["routes"].items():
            for stop in route:
                assert jobs[stop["job_id"]]["required_skill"] in techs[tech_id]["skills"]


def test_every_plan_version_is_stored_and_can_be_replayed():
    store = _day_store(offset=0)
    planner = _planner(store)
    planner.draft(DEPOT["id"], DEMO_DATE)
    planner.replan(DEPOT["id"], DEMO_DATE, {"type": "cancelled", "job_id": "G-2026-07-14-002"})
    versions = [p for p in store.list("plan") if p["depot_id"] == DEPOT["id"]]
    assert sorted(v["version"] for v in versions) == [1, 2]
    from app.tools import replay_plan
    for v in versions:
        assert replay_plan(v, HaversineEstimator(), OfflineModel().order)["routes"] == v["routes"]


def test_draft_is_stored_as_draft_and_not_published(planner, store):
    result = planner.draft(DEPOT["id"], DEMO_DATE)
    assert result["plan"]["status"] == "draft"
    assert "tool:save_plan_draft" in result["trace"]


def test_publish_without_approval_is_denied_by_the_gate(planner, store):
    planner.draft(DEPOT["id"], DEMO_DATE)
    result = planner.publish(DEPOT["id"], DEMO_DATE, 1)
    assert result["status"] == "denied" and "deny:not_approved" in result["trace"]
    assert store.get("plan", f"{DEPOT['id']}:{DEMO_DATE}:v001")["status"] == "draft"


def test_publish_after_approval_succeeds(planner, store):
    planner.draft(DEPOT["id"], DEMO_DATE)
    from app.tools import approve_plan
    approve_plan(store, DEPOT["id"], DEMO_DATE, 1, "DISP-01")
    assert planner.publish(DEPOT["id"], DEMO_DATE, 1)["status"] == "published"


def test_agent_without_publish_scope_cannot_publish(store):
    read_write = _planner(store, scopes=frozenset({"dispatch:read", "plan:write", "job:write"}))
    read_write.draft(DEPOT["id"], DEMO_DATE)
    from app.tools import approve_plan
    approve_plan(store, DEPOT["id"], DEMO_DATE, 1, "DISP-01")
    result = read_write.publish(DEPOT["id"], DEMO_DATE, 1)
    assert result["status"] == "denied" and "denied:publish_plan" in result["trace"]


def test_agent_without_job_write_scope_cannot_change_jobs(store):
    readonly = _planner(store, scopes=frozenset({"dispatch:read", "plan:write"}))
    result = readonly.replan(DEPOT["id"], DEMO_DATE, {"type": "cancelled", "job_id": "J-001"})
    assert result["status"] == "denied" and "denied:record_job_change" in result["trace"]
    assert store.get("job", "J-001")["status"] == "open"


def test_unknown_depot_is_denied_before_planning(planner):
    result = planner.draft("DEPOT-NOWHERE", DEMO_DATE)
    assert result["status"] == "denied"


def test_invalid_plan_is_never_stored(store):
    from app import agent as agent_module
    original = agent_module.validate_plan
    agent_module.validate_plan = lambda *a, **k: ["skill mismatch: forced for test"]
    try:
        result = _planner(store).draft(DEPOT["id"], DEMO_DATE)
    finally:
        agent_module.validate_plan = original
    assert result["status"] == "invalid" and store.list("plan") == []


def test_job_for_another_depot_is_refused_when_replanning(store):
    store.put("depot", {"id": "DEPOT-SOUTH", "status": "active", "lat": 51.4, "lon": -0.2})
    store.put("job", {"id": "J-SOUTH", "depot_id": "DEPOT-SOUTH", "date": DEMO_DATE, "status": "open",
                      "required_skill": "gas", "priority": 1, "duration_min": 30, "lat": 51.4, "lon": -0.2})
    result = _planner(store).replan(DEPOT["id"], DEMO_DATE, {"type": "cancelled", "job_id": "J-SOUTH"})
    assert result["status"] == "rejected"
