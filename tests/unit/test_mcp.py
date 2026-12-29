import asyncio

import pytest

from app import mcp_server
from app.seed import DEMO_DATE, DEPOT


def _call(name, args):
    return asyncio.run(mcp_server.mcp.call_tool(name, args))


def test_mcp_exposes_read_and_draft_tools_but_not_approve_or_publish():
    names = {t.name for t in asyncio.run(mcp_server.mcp.list_tools())}
    assert names == {"jobs.list", "travel.estimate", "plan.draft", "plan.get"}


def test_mcp_draft_uses_the_bound_store(store, settings):
    from app.llm import OfflineModel
    from app.tools import HaversineEstimator
    mcp_server.bind(store, OfflineModel(), HaversineEstimator(), settings)
    assert "draft_stored" in str(_call("plan.draft", {"depot_id": DEPOT["id"], "date": DEMO_DATE}))


def test_mcp_travel_estimate_returns_minutes(store, settings):
    from app.llm import OfflineModel
    from app.tools import HaversineEstimator
    mcp_server.bind(store, OfflineModel(), HaversineEstimator(), settings)
    assert "minutes" in str(_call("travel.estimate", {"lat_a": 51.5, "lon_a": -0.12, "lat_b": 51.52, "lon_b": -0.1}))


def test_mcp_refuses_an_unknown_depot(store, settings):
    from app.llm import OfflineModel
    from app.tools import HaversineEstimator
    mcp_server.bind(store, OfflineModel(), HaversineEstimator(), settings)
    with pytest.raises(Exception):
        _call("jobs.list", {"depot_id": "DEPOT-NOWHERE", "date": DEMO_DATE})
