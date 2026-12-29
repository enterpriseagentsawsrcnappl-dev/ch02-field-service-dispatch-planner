"""Tools for the dispatch planner. Plain Python: the LangGraph nodes, the REST API and the MCP server
all call these. Each tool declares its permission in TOOL_PERMISSIONS and the graph checks it.

Only publish_plan changes what technicians see, and it refuses any plan without a recorded
dispatcher approval. Approval itself is a REST action only; no MCP tool can approve or publish.
"""

from __future__ import annotations

import math
import re
from typing import Any, Callable

from app.config import Settings
from app.store import Store

TOOL_PERMISSIONS = {
    "get_jobs_and_skills": "dispatch:read",
    "estimate_travel": "dispatch:read",
    "save_plan_draft": "plan:write",
    "publish_plan": "plan:publish",
    "record_job_change": "job:write",
}
ALL_SCOPES = frozenset(TOOL_PERMISSIONS.values())
ROAD_FACTOR = 1.3          # straight-line distance to road distance
AVERAGE_KMH = 35.0
STOP_MINUTES = 5           # time allowed at each job for parking and paperwork
PHONE_RE = re.compile(r"\b\d{3}[-. ]\d{3}[-. ]\d{4}\b")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")

Point = tuple[float, float]


def mask_sensitive(text: str) -> str:
    return PHONE_RE.sub("[phone masked]", EMAIL_RE.sub("[email masked]", text))


def haversine_km(a: Point, b: Point) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(h))


class HaversineEstimator:
    """Offline travel estimate: straight-line distance, road factor and an average speed."""

    name = "haversine-estimate-v1"

    def minutes(self, a: Point, b: Point) -> int:
        km = haversine_km(a, b) * ROAD_FACTOR
        return max(1, round(km / AVERAGE_KMH * 60)) + STOP_MINUTES


class LocationEstimator:
    """Travel time from Amazon Location Service (CalculateRoute). Not used in tests."""

    name = "amazon-location-route"

    def __init__(self, calculator: str, region: str) -> None:
        import boto3

        self._client = boto3.client("location", region_name=region)
        self._calculator = calculator

    def minutes(self, a: Point, b: Point) -> int:
        resp = self._client.calculate_route(CalculatorName=self._calculator,
                                            DeparturePosition=[a[1], a[0]], DestinationPosition=[b[1], b[0]])
        return max(1, round(resp["Summary"]["DurationSeconds"] / 60)) + STOP_MINUTES


def build_estimator(settings: Settings) -> HaversineEstimator | LocationEstimator:
    if settings.location_calculator:
        return LocationEstimator(settings.location_calculator, settings.aws_region)
    return HaversineEstimator()


def get_depot(store: Store, depot_id: str) -> dict[str, Any] | None:
    depot = store.get("depot", depot_id)
    return depot if depot and depot.get("status") == "active" else None


def get_jobs_and_skills(store: Store, depot_id: str, date: str) -> dict[str, Any]:
    """Technicians of the depot with their skills and shift, and the open jobs for the date."""
    depot = get_depot(store, depot_id)
    if depot is None:
        raise PermissionError("depot is not allowed")
    technicians = sorted((t for t in store.list("technician") if t["depot_id"] == depot_id), key=lambda t: t["id"])
    jobs = sorted((j for j in store.list("job") if j["depot_id"] == depot_id and j["date"] == date and j["status"] == "open"),
                  key=lambda j: j["id"])
    return {"depot": {"id": depot_id, "lat": depot["lat"], "lon": depot["lon"]}, "technicians": technicians, "jobs": jobs}


def estimate_travel(estimator: Any, a: Point, b: Point) -> int:
    return estimator.minutes(a, b)


def plan_day(depot: dict[str, Any], technicians: list[dict[str, Any]], jobs: list[dict[str, Any]],
             estimator: Any, order: Callable[[list[dict[str, Any]]], list[tuple[str, str]]]) -> dict[str, Any]:
    """Greedy day plan. Per technician, the model orders feasible skilled jobs; the first one that fits
    the shift is taken. A job no technician can fit is reported as unplanned, never silently dropped."""
    remaining = {j["id"]: j for j in jobs}
    routes: dict[str, list[dict[str, Any]]] = {}
    for tech in sorted(technicians, key=lambda t: t["id"]):
        clock, here, route = 0, (depot["lat"], depot["lon"]), []
        while True:
            candidates = []
            for job in remaining.values():
                if job["required_skill"] not in tech["skills"]:
                    continue
                travel = estimator.minutes(here, (job["lat"], job["lon"]))
                if clock + travel + job["duration_min"] <= tech["shift_minutes"]:
                    candidates.append({"id": job["id"], "priority": job["priority"], "travel_min": travel,
                                       "duration_min": job["duration_min"]})
            if not candidates:
                break
            choice, reason = order(candidates)[0]
            job = remaining.pop(choice)
            travel = estimator.minutes(here, (job["lat"], job["lon"]))
            start = clock + travel
            route.append({"job_id": job["id"], "start_min": start, "end_min": start + job["duration_min"],
                          "travel_min": travel, "reason": reason})
            clock, here = start + job["duration_min"], (job["lat"], job["lon"])
        routes[tech["id"]] = route
    unplanned = [{"job_id": jid, "reason": "no technician with the skill and spare shift time"} for jid in sorted(remaining)]
    return {"routes": routes, "unplanned": unplanned}


def validate_plan(plan_routes: dict[str, list[dict[str, Any]]], technicians: list[dict[str, Any]],
                  jobs: list[dict[str, Any]]) -> list[str]:
    """Checks the invariants: skill match, shift limit, each job at most once. Returns problems found."""
    by_tech = {t["id"]: t for t in technicians}
    by_job = {j["id"]: j for j in jobs}
    problems, seen = [], set()
    for tech_id, route in plan_routes.items():
        for stop in route:
            job = by_job[stop["job_id"]]
            if job["required_skill"] not in by_tech[tech_id]["skills"]:
                problems.append(f"skill mismatch: {tech_id} on {job['id']}")
            if stop["end_min"] > by_tech[tech_id]["shift_minutes"]:
                problems.append(f"past shift end: {tech_id} on {job['id']}")
            if stop["job_id"] in seen:
                problems.append(f"job planned twice: {job['id']}")
            seen.add(stop["job_id"])
    return problems


def record_job_change(store: Store, depot_id: str, date: str, change: dict[str, Any]) -> dict[str, Any]:
    """Applies one job change: added, cancelled or moved. Every change is kept in the job_change log."""
    kind = change["type"]
    if kind == "added":
        job = {**change["job"], "depot_id": depot_id, "date": date, "status": "open"}
        store.put("job", job)
        job_id = job["id"]
    else:
        job = store.get("job", change["job_id"])
        if job is None or job["depot_id"] != depot_id or job["date"] != date:
            raise LookupError("job not found for this depot and date")
        if kind == "cancelled":
            job["status"] = "cancelled"
        elif kind == "moved":
            job.update(lat=change["lat"], lon=change["lon"])
        else:
            raise ValueError("change type must be added, cancelled or moved")
        store.put("job", job)
        job_id = job["id"]
    return store.put("job_change", {"id": f"{depot_id}:{date}:{len(store.list('job_change')) + 1:04d}",
                                    "depot_id": depot_id, "date": date, "type": kind, "job_id": job_id})


def save_plan_draft(store: Store, depot_id: str, date: str, plan: dict[str, Any], reason: str) -> dict[str, Any]:
    """Stores a new plan version. Versions are never overwritten, so every plan can be replayed."""
    versions = [p for p in store.list("plan") if p["depot_id"] == depot_id and p["date"] == date]
    number = max((p["version"] for p in versions), default=0) + 1
    record = store.put("plan", {"id": f"{depot_id}:{date}:v{number:03d}", "depot_id": depot_id, "date": date,
                                "version": number, "status": "draft", "reason": reason, "approved_by": None, **plan})
    store.put("plan_head", {"id": f"{depot_id}:{date}", "version": number})
    return record


def get_plan_version(store: Store, depot_id: str, date: str, version: int) -> dict[str, Any] | None:
    return store.get("plan", f"{depot_id}:{date}:v{version:03d}")


def approve_plan(store: Store, depot_id: str, date: str, version: int, approver_id: str) -> dict[str, Any]:
    """Human decision by a dispatcher. Only a draft can be approved."""
    plan = get_plan_version(store, depot_id, date, version)
    if plan is None:
        raise LookupError("plan version not found")
    if plan["status"] != "draft":
        raise ValueError("only a draft plan can be approved")
    plan.update(status="approved", approved_by=approver_id)
    return store.put("plan", plan)


def publish_plan(store: Store, depot_id: str, date: str, version: int) -> dict[str, Any]:
    """Deny by default: publishing needs a recorded dispatcher approval on this exact version."""
    plan = get_plan_version(store, depot_id, date, version)
    if plan is None or plan["status"] != "approved" or not plan.get("approved_by"):
        raise PermissionError("plan is not approved by a dispatcher")
    plan.update(status="published")
    return store.put("plan", plan)


def replay_plan(plan: dict[str, Any], estimator: Any, order: Callable[[list[dict[str, Any]]], list[tuple[str, str]]]) -> dict[str, Any]:
    """Recomputes a stored plan from its input snapshot. A correct version replays to the same routes."""
    snap = plan["input_snapshot"]
    return plan_day(snap["depot"], snap["technicians"], snap["jobs"], estimator, order)
