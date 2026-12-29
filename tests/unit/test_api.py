from app.seed import DEMO_DATE, generate_jobs

H = {"X-Account-Id": "DEPOT-NORTH"}
A = {"X-Account-Id": "DEPOT-NORTH", "X-Approver-Id": "DISP-01"}


def test_health_live(client):
    assert client.get("/health/live").json() == {"status": "ok"}


def test_missing_depot_header_is_unauthenticated(client):
    r = client.get("/v1/technicians")
    assert r.status_code == 401 and r.json()["code"] == "unauthenticated"


def test_unknown_depot_is_forbidden(client):
    r = client.get("/v1/technicians", headers={"X-Account-Id": "DEPOT-NOWHERE"})
    assert r.status_code == 403 and r.json()["code"] == "forbidden"


def test_technicians_and_jobs_are_listed(client):
    assert len(client.get("/v1/technicians", headers=H).json()) == 4
    jobs = client.get(f"/v1/jobs?date={DEMO_DATE}", headers=H).json()
    assert len(jobs) == 6 and {"required_skill", "priority", "duration_min"} <= set(jobs[0])


def test_job_with_bad_skill_is_rejected_with_error_envelope(client):
    body = {"date": DEMO_DATE, "type": "added",
            "job": {"id": "J-X", "title": "x", "required_skill": "plumbing", "priority": 3, "duration_min": 30, "lat": 51.5, "lon": -0.1}}
    r = client.post("/v1/events/job-changed", json=body, headers=H)
    assert r.status_code == 422 and set(r.json()) == {"code", "message"}


def test_moved_job_needs_coordinates(client):
    r = client.post("/v1/events/job-changed", json={"date": DEMO_DATE, "type": "moved", "job_id": "J-001"}, headers=H)
    assert r.status_code == 422


def test_draft_plan_then_current_plan_and_versions(client):
    r = client.post("/v1/plans", json={"date": DEMO_DATE}, headers=H)
    assert r.status_code == 201 and r.json()["plan"]["status"] == "draft"
    current = client.get(f"/v1/plans/{DEMO_DATE}", headers=H).json()
    assert current["version"] == 1
    assert client.get(f"/v1/plans/{DEMO_DATE}/versions/1", headers=H).json()["id"] == current["id"]
    assert client.get(f"/v1/plans/{DEMO_DATE}/versions/9", headers=H).status_code == 404


def test_replan_on_job_change_creates_a_new_version(client):
    client.post("/v1/plans", json={"date": DEMO_DATE}, headers=H)
    r = client.post("/v1/events/job-changed", json={"date": DEMO_DATE, "type": "cancelled", "job_id": "J-002"}, headers=H)
    body = r.json()
    assert r.status_code == 200 and body["status"] == "draft_stored" and body["plan"]["version"] == 2
    assert body["within_target"] is True


def test_publish_is_refused_until_dispatcher_approves(client):
    client.post("/v1/plans", json={"date": DEMO_DATE}, headers=H)
    r = client.post(f"/v1/plans/{DEMO_DATE}/versions/1/publish", headers=H)
    assert r.status_code == 403 and r.json()["code"] == "not_approved"


def test_approval_needs_approver_header_then_publish_works(client):
    client.post("/v1/plans", json={"date": DEMO_DATE}, headers=H)
    assert client.post(f"/v1/plans/{DEMO_DATE}/versions/1/approve", headers=H).status_code == 401
    approved = client.post(f"/v1/plans/{DEMO_DATE}/versions/1/approve", headers=A)
    assert approved.status_code == 200 and approved.json()["approved_by"] == "DISP-01"
    assert client.post(f"/v1/plans/{DEMO_DATE}/versions/1/publish", headers=A).json()["status"] == "published"


def test_approving_twice_is_a_conflict(client):
    client.post("/v1/plans", json={"date": DEMO_DATE}, headers=H)
    client.post(f"/v1/plans/{DEMO_DATE}/versions/1/approve", headers=A)
    assert client.post(f"/v1/plans/{DEMO_DATE}/versions/1/approve", headers=A).status_code == 409


def test_replay_matches_stored_routes(client):
    client.post("/v1/plans", json={"date": DEMO_DATE}, headers=H)
    r = client.post(f"/v1/plans/{DEMO_DATE}/versions/1/replay", headers=H)
    assert r.json() == {"version": 1, "matches_stored_routes": True}


def test_plan_of_unknown_date_is_not_found(client):
    assert client.get("/v1/plans/2000-01-01", headers=H).status_code == 404


def test_openapi_documents_every_route(client):
    spec = client.get("/openapi.json").json()
    for path in ("/v1/technicians", "/v1/jobs", "/v1/events/job-changed", "/v1/plans",
                 "/v1/plans/{date}/versions/{version}/approve", "/v1/plans/{date}/versions/{version}/publish"):
        operation = next(iter(spec["paths"][path].values()))
        assert "summary" in operation and operation.get("tags")
