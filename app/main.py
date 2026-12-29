"""HTTP API for the field service dispatch planner. Swagger UI at /docs, OpenAPI at /openapi.json.

The depot comes from the X-Account-Id header set by the gateway. Plan approval needs X-Approver-Id,
the dispatcher's verified identity; the body never decides who approves.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app import mcp_server
from app import tools as dispatch_tools
from app.agent import DispatchPlanner
from app.config import Settings, get_settings
from app.llm import build_model
from app.seed import seed
from app.store import Store, build_store

app = FastAPI(
    title="Field Service Dispatch Planner (ch02)",
    version="0.1.0",
    description="A planning agent builds a day of technician visits from skills, shifts and travel time, "
                "replans on job changes, and publishes only after dispatcher approval. "
                "PRD: PRD-CH02-FIELD-SERVICE-DISPATCH-PLANNER.",
)

SKILL = Literal["electrical", "gas", "water"]


class ErrorOut(BaseModel):
    code: str
    message: str


class JobIn(BaseModel):
    id: str = Field(min_length=1, max_length=40, examples=["J-100"])
    title: str = Field(min_length=1, max_length=120)
    required_skill: SKILL
    priority: int = Field(ge=1, le=5)
    duration_min: int = Field(ge=5, le=240)
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    address: str = Field(default="(fake address)", max_length=160)


class JobOut(BaseModel):
    id: str
    title: str
    required_skill: str
    priority: int
    duration_min: int
    lat: float
    lon: float
    status: str
    date: str


class TechnicianOut(BaseModel):
    id: str
    name: str
    skills: list[str]
    shift_minutes: int


class JobChangeIn(BaseModel):
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$", examples=["2026-07-14"])
    type: Literal["added", "cancelled", "moved"]
    job_id: str | None = Field(default=None, description="Required for cancelled and moved.")
    job: JobIn | None = Field(default=None, description="Required for added.")
    lat: float | None = Field(default=None, description="Required for moved.")
    lon: float | None = Field(default=None, description="Required for moved.")


class DraftIn(BaseModel):
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$", examples=["2026-07-14"])


class PlanOut(BaseModel):
    id: str
    depot_id: str
    date: str
    version: int
    status: str = Field(description="draft, approved or published")
    reason: str
    approved_by: str | None
    needs_manual_edit: bool
    routes: dict[str, list[dict[str, Any]]] = Field(description="Ordered visits per technician, with the reason for each.")
    unplanned: list[dict[str, Any]]
    model_version: str


class RunOut(BaseModel):
    status: str
    trace: list[str]
    error: str | None = None
    elapsed_s: float | None = None
    within_target: bool | None = None
    plan: PlanOut | None = None


class ReplayOut(BaseModel):
    version: int
    matches_stored_routes: bool


_state: dict[str, Any] = {}


def get_store() -> Store:
    return _state["store"]


def get_depot_id(request: Request) -> str:
    depot_id = request.headers.get("X-Account-Id")
    if not depot_id:
        raise HTTPException(status_code=401, detail={"code": "unauthenticated", "message": "X-Account-Id header is required"})
    if dispatch_tools.get_depot(get_store(), depot_id) is None:
        raise HTTPException(status_code=403, detail={"code": "forbidden", "message": "depot is not allowed"})
    return depot_id


def _plan_out(record: dict[str, Any]) -> PlanOut:
    return PlanOut(id=record["id"], depot_id=record["depot_id"], date=record["date"], version=record["version"],
                   status=record["status"], reason=record["reason"], approved_by=record.get("approved_by"),
                   needs_manual_edit=record["needs_manual_edit"], routes=record["routes"], unplanned=record["unplanned"],
                   model_version=record["model_version"])


def _run_out(result: dict[str, Any]) -> RunOut:
    plan = result.get("plan")
    return RunOut(status=result["status"], trace=result["trace"], error=result.get("error"),
                  elapsed_s=result.get("elapsed_s"), within_target=result.get("within_target"),
                  plan=_plan_out(plan) if plan else None)


def _planner() -> DispatchPlanner:
    return DispatchPlanner(get_store(), _state["model"], _state["estimator"], _state["settings"])


@app.on_event("startup")
def startup() -> None:
    settings = get_settings()
    store = build_store(settings.database_url)
    seed(store)
    model = build_model(settings)
    estimator = dispatch_tools.build_estimator(settings)
    _state.update(store=store, settings=settings, model=model, estimator=estimator)
    mcp_server.bind(store, model, estimator, settings)


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
    detail = exc.detail if isinstance(exc.detail, dict) else {"code": "error", "message": str(exc.detail)}
    return JSONResponse(status_code=exc.status_code, content=detail)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"code": "validation_error", "message": "request body is invalid"})


@app.get("/health/live", tags=["health"], summary="Liveness probe")
def live() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/ready", tags=["health"], summary="Readiness probe")
def ready() -> dict[str, Any]:
    settings = get_settings()
    return {"status": "ok", "model": settings.model_provider, "store": "postgres" if settings.database_url else "memory",
            "travel": _state.get("estimator").name if _state.get("estimator") else None}


@app.get("/v1/technicians", response_model=list[TechnicianOut], tags=["fleet"],
         summary="Technicians of the verified depot", responses={401: {"model": ErrorOut}, 403: {"model": ErrorOut}})
def technicians(depot_id: str = Depends(get_depot_id)) -> list[TechnicianOut]:
    return [TechnicianOut(id=t["id"], name=t["name"], skills=t["skills"], shift_minutes=t["shift_minutes"])
            for t in sorted(get_store().list("technician"), key=lambda t: t["id"]) if t["depot_id"] == depot_id]


@app.get("/v1/jobs", response_model=list[JobOut], tags=["jobs"],
         summary="Open jobs of the verified depot for a date",
         responses={401: {"model": ErrorOut}, 403: {"model": ErrorOut}})
def list_jobs(date: str, depot_id: str = Depends(get_depot_id)) -> list[JobOut]:
    data = dispatch_tools.get_jobs_and_skills(get_store(), depot_id, date)
    return [JobOut(**{k: j[k] for k in JobOut.model_fields}) for j in data["jobs"]]


@app.post("/v1/events/job-changed", response_model=RunOut, tags=["events"],
          summary="Job added, cancelled or moved: record it and replan (target under 60 seconds)",
          responses={401: {"model": ErrorOut}, 403: {"model": ErrorOut}, 422: {"model": ErrorOut}})
def job_changed(body: JobChangeIn, depot_id: str = Depends(get_depot_id)) -> RunOut:
    change = body.model_dump(exclude_none=True)
    if body.type == "added" and body.job is None:
        raise HTTPException(status_code=422, detail={"code": "validation_error", "message": "job is required for added"})
    if body.type == "moved" and (body.lat is None or body.lon is None):
        raise HTTPException(status_code=422, detail={"code": "validation_error", "message": "lat and lon are required for moved"})
    if body.type in ("cancelled", "moved") and not body.job_id:
        raise HTTPException(status_code=422, detail={"code": "validation_error", "message": "job_id is required"})
    if body.type == "added":
        change["job"] = body.job.model_dump()
    result = _planner().replan(depot_id, body.date, change)
    if result["status"] == "rejected":
        raise HTTPException(status_code=422, detail={"code": "change_rejected", "message": result["error"]})
    return _run_out(result)


@app.post("/v1/plans", response_model=RunOut, status_code=201, tags=["plans"],
          summary="Draft a new plan version for a date",
          responses={401: {"model": ErrorOut}, 403: {"model": ErrorOut}, 422: {"model": ErrorOut}})
def draft_plan(body: DraftIn, depot_id: str = Depends(get_depot_id)) -> RunOut:
    result = _planner().draft(depot_id, body.date, reason="api draft")
    if result["status"] == "invalid":
        raise HTTPException(status_code=422, detail={"code": "invalid_plan", "message": result["error"]})
    return _run_out(result)


@app.get("/v1/plans/{date}", response_model=PlanOut, tags=["plans"], summary="The current plan version for a date",
         responses={401: {"model": ErrorOut}, 403: {"model": ErrorOut}, 404: {"model": ErrorOut}})
def current_plan(date: str, depot_id: str = Depends(get_depot_id)) -> PlanOut:
    head = get_store().get("plan_head", f"{depot_id}:{date}")
    if head is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "no plan for this date"})
    return _plan_out(dispatch_tools.get_plan_version(get_store(), depot_id, date, head["version"]))


@app.get("/v1/plans/{date}/versions/{version}", response_model=PlanOut, tags=["plans"],
         summary="A stored plan version (every version is kept)",
         responses={401: {"model": ErrorOut}, 403: {"model": ErrorOut}, 404: {"model": ErrorOut}})
def plan_version(date: str, version: int, depot_id: str = Depends(get_depot_id)) -> PlanOut:
    record = dispatch_tools.get_plan_version(get_store(), depot_id, date, version)
    if record is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "plan version not found"})
    return _plan_out(record)


@app.post("/v1/plans/{date}/versions/{version}/replay", response_model=ReplayOut, tags=["plans"],
          summary="Recompute a stored version from its input snapshot and compare",
          responses={401: {"model": ErrorOut}, 403: {"model": ErrorOut}, 404: {"model": ErrorOut}})
def replay(date: str, version: int, depot_id: str = Depends(get_depot_id)) -> ReplayOut:
    record = dispatch_tools.get_plan_version(get_store(), depot_id, date, version)
    if record is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "plan version not found"})
    again = dispatch_tools.replay_plan(record, _state["estimator"], _state["model"].order)
    return ReplayOut(version=version, matches_stored_routes=again["routes"] == record["routes"])


@app.post("/v1/plans/{date}/versions/{version}/approve", response_model=PlanOut, tags=["plans"],
          summary="Dispatcher approves a draft plan version",
          responses={401: {"model": ErrorOut}, 403: {"model": ErrorOut}, 404: {"model": ErrorOut}, 409: {"model": ErrorOut}})
def approve(date: str, version: int, request: Request, depot_id: str = Depends(get_depot_id)) -> PlanOut:
    approver = request.headers.get("X-Approver-Id")
    if not approver:
        raise HTTPException(status_code=401, detail={"code": "unauthenticated", "message": "X-Approver-Id header is required"})
    try:
        return _plan_out(dispatch_tools.approve_plan(get_store(), depot_id, date, version, approver))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": str(exc)})
    except ValueError as exc:
        raise HTTPException(status_code=409, detail={"code": "conflict", "message": str(exc)})


@app.post("/v1/plans/{date}/versions/{version}/publish", response_model=RunOut, tags=["plans"],
          summary="Publish an approved plan version (refused without dispatcher approval)",
          responses={401: {"model": ErrorOut}, 403: {"model": ErrorOut}})
def publish(date: str, version: int, depot_id: str = Depends(get_depot_id)) -> RunOut:
    result = _planner().publish(depot_id, date, version)
    if result["status"] == "denied":
        raise HTTPException(status_code=403, detail={"code": "not_approved", "message": result.get("error") or "denied"})
    return _run_out(result)
