import pytest

from app import tools
from app.llm import OfflineModel
from app.seed import DEMO_DATE, DEPOT, JOBS, TECHNICIANS, generate_jobs, generate_technicians
from app.store import MemoryStore
from app.tools import (HaversineEstimator, approve_plan, get_jobs_and_skills, haversine_km, mask_sensitive,
                       plan_day, publish_plan, record_job_change, save_plan_draft, validate_plan)


def test_masking_removes_email_and_phone():
    text = mask_sensitive("call 555-222-3333 or mail tech@example.com")
    assert "555-222-3333" not in text and "tech@example.com" not in text


def test_haversine_distance_is_about_right():
    assert 1.0 < haversine_km((51.5, -0.12), (51.5, -0.10)) < 2.0


def test_travel_estimate_includes_stop_time_and_is_positive():
    minutes = HaversineEstimator().minutes((51.5, -0.12), (51.52, -0.10))
    assert minutes > 5


def test_jobs_and_skills_are_scoped_to_the_depot_and_date(store):
    data = get_jobs_and_skills(store, DEPOT["id"], DEMO_DATE)
    assert [t["id"] for t in data["technicians"]] == [t["id"] for t in TECHNICIANS]
    assert len(data["jobs"]) == len(JOBS)
    assert get_jobs_and_skills(store, DEPOT["id"], "2000-01-01")["jobs"] == []


def test_unknown_depot_is_refused(store):
    with pytest.raises(PermissionError):
        get_jobs_and_skills(store, "DEPOT-NOWHERE", DEMO_DATE)


def test_plan_gives_each_visit_a_reason_and_respects_skills(store):
    data = get_jobs_and_skills(store, DEPOT["id"], DEMO_DATE)
    planned = plan_day(data["depot"], data["technicians"], data["jobs"], HaversineEstimator(), OfflineModel().order)
    assert validate_plan(planned["routes"], data["technicians"], data["jobs"]) == []
    for route in planned["routes"].values():
        for stop in route:
            assert "priority" in stop["reason"]


def test_validate_flags_a_skill_mismatch():
    techs = [{"id": "T", "skills": ["water"], "shift_minutes": 480}]
    jobs = [{"id": "J", "required_skill": "gas"}]
    routes = {"T": [{"job_id": "J", "start_min": 0, "end_min": 30}]}
    assert validate_plan(routes, techs, jobs) == ["skill mismatch: T on J"]


def test_validate_flags_a_job_planned_twice_and_past_shift_end():
    techs = [{"id": "T", "skills": ["gas"], "shift_minutes": 60}]
    jobs = [{"id": "J", "required_skill": "gas"}]
    routes = {"T": [{"job_id": "J", "start_min": 0, "end_min": 90}, {"job_id": "J", "start_min": 90, "end_min": 100}]}
    problems = validate_plan(routes, techs, jobs)
    assert any("past shift end" in p for p in problems) and any("planned twice" in p for p in problems)


def test_job_change_is_logged_and_unknown_job_is_refused(store):
    record = record_job_change(store, DEPOT["id"], DEMO_DATE, {"type": "cancelled", "job_id": "J-001"})
    assert record["type"] == "cancelled"
    assert store.get("job", "J-001")["status"] == "cancelled"
    with pytest.raises(LookupError):
        record_job_change(store, DEPOT["id"], DEMO_DATE, {"type": "cancelled", "job_id": "J-999"})


def test_job_change_type_must_be_known(store):
    with pytest.raises(ValueError):
        record_job_change(store, DEPOT["id"], DEMO_DATE, {"type": "teleported", "job_id": "J-001"})


def test_plan_versions_are_never_overwritten(store):
    first = save_plan_draft(store, DEPOT["id"], DEMO_DATE, {"routes": {}, "unplanned": []}, "first")
    second = save_plan_draft(store, DEPOT["id"], DEMO_DATE, {"routes": {}, "unplanned": []}, "second")
    assert (first["version"], second["version"]) == (1, 2)
    assert store.get("plan", first["id"])["reason"] == "first"


def test_publish_is_refused_without_approval(store):
    v = save_plan_draft(store, DEPOT["id"], DEMO_DATE, {"routes": {}, "unplanned": []}, "draft")
    with pytest.raises(PermissionError):
        publish_plan(store, DEPOT["id"], DEMO_DATE, v["version"])


def test_approval_needs_a_draft_and_publish_follows(store):
    v = save_plan_draft(store, DEPOT["id"], DEMO_DATE, {"routes": {}, "unplanned": []}, "draft")
    approved = approve_plan(store, DEPOT["id"], DEMO_DATE, v["version"], "DISP-01")
    assert approved["approved_by"] == "DISP-01"
    assert publish_plan(store, DEPOT["id"], DEMO_DATE, v["version"])["status"] == "published"
    with pytest.raises(ValueError):
        approve_plan(store, DEPOT["id"], DEMO_DATE, v["version"], "DISP-01")


def test_generated_day_has_the_requested_size():
    assert len(generate_jobs(50, DEPOT["id"], DEMO_DATE)) == 50
    assert len(generate_jobs(10, DEPOT["id"], DEMO_DATE, offset=50)) == 10
    assert len(generate_technicians(10, DEPOT["id"])) == 10
