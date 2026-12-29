"""MCP server exposing the planner's read and draft tools (Model Context Protocol, FastMCP).

Run over stdio for an MCP client:  python -m app.mcp_server
Approval and publishing are deliberately NOT exposed over MCP: only a dispatcher, through the REST
API with X-Approver-Id, can approve or publish a plan. The REST routes and MCP tools call the same
functions in app/tools.py and app/agent.py.
"""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from app import tools as dispatch_tools
from app.agent import DispatchPlanner
from app.config import Settings, get_settings
from app.llm import PlanningModel, build_model
from app.store import Store, build_store

mcp = FastMCP("field-service-dispatch-planner")
_ctx: dict[str, Any] = {}


def bind(store: Store, model: PlanningModel, estimator: Any, settings: Settings) -> None:
    _ctx.update(store=store, model=model, estimator=estimator, settings=settings)


def _ensure() -> None:
    if "store" not in _ctx:
        settings = get_settings()
        bind(build_store(settings.database_url), build_model(settings), dispatch_tools.build_estimator(settings), settings)


def _depot_scope(depot_id: str) -> None:
    _ensure()
    if dispatch_tools.get_depot(_ctx["store"], depot_id) is None:
        raise ValueError("depot is not allowed")


@mcp.tool(name="jobs.list")
def jobs_list(depot_id: str, date: str) -> dict[str, Any]:
    """Technicians with skills and shifts, and the open jobs for a depot and date."""
    _depot_scope(depot_id)
    return dispatch_tools.get_jobs_and_skills(_ctx["store"], depot_id, date)


@mcp.tool(name="travel.estimate")
def travel_estimate(lat_a: float, lon_a: float, lat_b: float, lon_b: float) -> dict[str, Any]:
    """Travel minutes between two points, including the time allowed at a stop."""
    _ensure()
    return {"minutes": dispatch_tools.estimate_travel(_ctx["estimator"], (lat_a, lon_a), (lat_b, lon_b)),
            "estimator": _ctx["estimator"].name}


@mcp.tool(name="plan.draft")
def plan_draft(depot_id: str, date: str) -> dict[str, Any]:
    """Draft a new plan version for a depot and date. Drafts are never published by this tool."""
    _depot_scope(depot_id)
    planner = DispatchPlanner(_ctx["store"], _ctx["model"], _ctx["estimator"], _ctx["settings"])
    result = planner.draft(depot_id, date, reason="mcp draft")
    return {"status": result["status"], "trace": result["trace"], "error": result.get("error")}


@mcp.tool(name="plan.get")
def plan_get(depot_id: str, date: str) -> dict[str, Any] | None:
    """The current (latest) plan version for a depot and date."""
    _depot_scope(depot_id)
    head = _ctx["store"].get("plan_head", f"{depot_id}:{date}")
    if head is None:
        return None
    return dispatch_tools.get_plan_version(_ctx["store"], depot_id, date, head["version"])


if __name__ == "__main__":
    mcp.run()
