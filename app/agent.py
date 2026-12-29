"""Dispatch planning agent as a LangGraph StateGraph (plan, act, observe).

The PRD has a workflow and an approval gate, so it is a graph:

  START --(mode=draft)--> load -> plan -> validate --(valid)--> store_draft -> END
                                              |
                                              +--(problems)--> END   (an invalid plan is never stored)
  START --(mode=publish)--> publish -> END                           (publish_plan refuses without approval)

Each node calls its tool through `_call`, which checks the scope this agent was granted.
A replan records the job change first, then drafts a new plan version.
"""

from __future__ import annotations

import time
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from app.config import Settings
from app.llm import PlanningModel
from app.store import Store
from app.tools import (ALL_SCOPES, TOOL_PERMISSIONS, get_jobs_and_skills, plan_day, publish_plan,
                       record_job_change, save_plan_draft, validate_plan)


class PlanState(TypedDict, total=False):
    mode: str                      # "draft" or "publish"
    depot_id: str
    date: str
    reason: str
    version: int
    snapshot: dict[str, Any]
    routes: dict[str, Any]
    unplanned: list[dict[str, Any]]
    problems: list[str]
    trace: list[str]
    result: dict[str, Any]


class ToolDenied(Exception):
    pass


class DispatchPlanner:
    def __init__(self, store: Store, model: PlanningModel, estimator: Any, settings: Settings,
                 scopes: frozenset[str] = ALL_SCOPES) -> None:
        self._store = store
        self._model = model
        self._estimator = estimator
        self._settings = settings
        self._scopes = frozenset(scopes)
        self._graph = self._build()

    def _call(self, tool: str, trace: list[str]) -> None:
        permission = TOOL_PERMISSIONS.get(tool)
        if permission is None or permission not in self._scopes:
            trace.append(f"denied:{tool}")
            raise ToolDenied(tool)
        trace.append(f"tool:{tool}")

    # ---- nodes ----------------------------------------------------------------
    def _load(self, state: PlanState) -> dict[str, Any]:
        trace = list(state.get("trace", []))
        self._call("get_jobs_and_skills", trace)
        return {"snapshot": get_jobs_and_skills(self._store, state["depot_id"], state["date"]), "trace": trace}

    def _plan(self, state: PlanState) -> dict[str, Any]:
        trace = list(state.get("trace", []))
        self._call("estimate_travel", trace)
        snap = state["snapshot"]
        planned = plan_day(snap["depot"], snap["technicians"], snap["jobs"], self._estimator, self._model.order)
        return {"routes": planned["routes"], "unplanned": planned["unplanned"], "trace": trace}

    def _validate(self, state: PlanState) -> dict[str, Any]:
        snap = state["snapshot"]
        return {"problems": validate_plan(state["routes"], snap["technicians"], snap["jobs"])}

    def _store_draft(self, state: PlanState) -> dict[str, Any]:
        trace = list(state.get("trace", []))
        self._call("save_plan_draft", trace)
        plan = {"routes": state["routes"], "unplanned": state["unplanned"],
                "needs_manual_edit": bool(state["unplanned"]), "input_snapshot": state["snapshot"],
                "model_version": self._model.name}
        record = save_plan_draft(self._store, state["depot_id"], state["date"], plan, state.get("reason", "manual draft"))
        return {"result": {"status": "draft_stored", "plan": record}, "trace": trace}

    def _publish(self, state: PlanState) -> dict[str, Any]:
        trace = list(state.get("trace", []))
        self._call("publish_plan", trace)
        try:
            record = publish_plan(self._store, state["depot_id"], state["date"], state["version"])
        except PermissionError as exc:
            return {"result": {"status": "denied", "error": str(exc)}, "trace": trace + ["deny:not_approved"]}
        return {"result": {"status": "published", "plan": record}, "trace": trace}

    @staticmethod
    def _entry(state: PlanState) -> str:
        return "publish" if state.get("mode") == "publish" else "load"

    @staticmethod
    def _after_validate(state: PlanState) -> str:
        return "invalid" if state.get("problems") else "valid"

    def _build(self):
        g = StateGraph(PlanState)
        g.add_node("load", self._load)
        g.add_node("plan", self._plan)
        g.add_node("validate", self._validate)
        g.add_node("store_draft", self._store_draft)
        g.add_node("publish", self._publish)
        g.add_conditional_edges(START, self._entry, {"load": "load", "publish": "publish"})
        g.add_edge("load", "plan")
        g.add_edge("plan", "validate")
        g.add_conditional_edges("validate", self._after_validate, {"valid": "store_draft", "invalid": END})
        g.add_edge("store_draft", END)
        g.add_edge("publish", END)
        return g.compile()

    # ---- public operations ----------------------------------------------------
    def draft(self, depot_id: str, date: str, reason: str = "manual draft") -> dict[str, Any]:
        state: PlanState = {"mode": "draft", "depot_id": depot_id, "date": date, "reason": reason, "trace": []}
        try:
            out = self._graph.invoke(state)
        except ToolDenied as exc:
            return {"status": "denied", "trace": [f"denied:{exc}"], "error": f"tool not granted: {exc}"}
        except (LookupError, PermissionError) as exc:
            return {"status": "denied", "trace": ["deny:depot_or_jobs"], "error": str(exc)}
        if out.get("problems"):
            return {"status": "invalid", "trace": out["trace"], "error": "; ".join(out["problems"])[:300]}
        return {**out["result"], "trace": out["trace"]}

    def replan(self, depot_id: str, date: str, change: dict[str, Any]) -> dict[str, Any]:
        """Records one job change, then drafts a new version. Reports elapsed time against the 60 s target."""
        started = time.monotonic()
        trace: list[str] = []
        try:
            self._call("record_job_change", trace)
            record_job_change(self._store, depot_id, date, change)
        except ToolDenied as exc:
            return {"status": "denied", "trace": trace, "error": f"tool not granted: {exc}"}
        except (LookupError, ValueError) as exc:
            return {"status": "rejected", "trace": trace + ["change_rejected"], "error": str(exc)}
        job_id = change.get("job_id") or change.get("job", {}).get("id")
        result = self.draft(depot_id, date, f"job_changed: {change['type']} {job_id}")
        result["elapsed_s"] = round(time.monotonic() - started, 3)
        result["within_target"] = result["elapsed_s"] < self._settings.replan_timeout_s
        result["trace"] = trace + result["trace"]
        return result

    def publish(self, depot_id: str, date: str, version: int) -> dict[str, Any]:
        state: PlanState = {"mode": "publish", "depot_id": depot_id, "date": date, "version": version, "trace": []}
        try:
            out = self._graph.invoke(state)
        except ToolDenied as exc:
            return {"status": "denied", "trace": [f"denied:{exc}"], "error": f"tool not granted: {exc}"}
        return {**out["result"], "trace": out["trace"]}
