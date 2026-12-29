import pytest
from fastapi.testclient import TestClient

from app import main, mcp_server
from app import tools as dispatch_tools
from app.agent import DispatchPlanner
from app.config import Settings
from app.llm import OfflineModel
from app.seed import DEMO_DATE, DEPOT, generate_jobs, generate_technicians, seed
from app.store import MemoryStore
from app.tools import HaversineEstimator


@pytest.fixture
def settings():
    return Settings(model_provider="offline")


@pytest.fixture
def store():
    s = MemoryStore()
    seed(s)
    return s


@pytest.fixture
def planner(store, settings):
    return DispatchPlanner(store, OfflineModel(), HaversineEstimator(), settings)


@pytest.fixture
def fifty_job_store():
    """A 50-job synthetic day with 10 technicians (fresh store, depot DEPOT-NORTH)."""
    s = MemoryStore()
    seed(s)
    for t in generate_technicians(10, DEPOT["id"]):
        s.put("technician", t)
    for j in generate_jobs(50, DEPOT["id"], DEMO_DATE):
        s.put("job", j)
    return s


@pytest.fixture
def client(store, settings):
    estimator = HaversineEstimator()
    model = OfflineModel()
    main._state.update(store=store, settings=settings, model=model, estimator=estimator)
    mcp_server.bind(store, model, estimator, settings)
    return TestClient(main.app)
