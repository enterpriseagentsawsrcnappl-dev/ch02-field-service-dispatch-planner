"""Demo data: synthetic depot, technicians and jobs. Addresses and coordinates are invented.

Coordinates sit in a 20 km box around a fictional depot; no real GPS data, no customer data.
"""

from __future__ import annotations

from app.store import Store

SKILLS = ("electrical", "gas", "water")
DEPOT = {"id": "DEPOT-NORTH", "name": "North depot (synthetic)", "status": "active", "lat": 51.500, "lon": -0.120}
DEMO_DATE = "2026-07-14"

TECHNICIANS = [
    {"id": "T-01", "name": "Technician 01", "skills": ["electrical", "gas"], "shift_minutes": 480},
    {"id": "T-02", "name": "Technician 02", "skills": ["gas", "water"], "shift_minutes": 480},
    {"id": "T-03", "name": "Technician 03", "skills": ["water", "electrical"], "shift_minutes": 480},
    {"id": "T-04", "name": "Technician 04", "skills": ["electrical", "gas"], "shift_minutes": 360},
]

JOBS = [
    {"id": "J-001", "title": "Meter exchange", "required_skill": "electrical", "priority": 5, "duration_min": 45, "lat": 51.512, "lon": -0.110, "address": "1 Example Street (fake)"},
    {"id": "J-002", "title": "Leak check", "required_skill": "gas", "priority": 4, "duration_min": 60, "lat": 51.493, "lon": -0.141, "address": "2 Sample Road (fake)"},
    {"id": "J-003", "title": "Boiler service", "required_skill": "gas", "priority": 2, "duration_min": 90, "lat": 51.520, "lon": -0.096, "address": "3 Demo Lane (fake)"},
    {"id": "J-004", "title": "Pressure valve fix", "required_skill": "water", "priority": 3, "duration_min": 40, "lat": 51.505, "lon": -0.150, "address": "4 Test Avenue (fake)"},
    {"id": "J-005", "title": "Socket repair", "required_skill": "electrical", "priority": 1, "duration_min": 30, "lat": 51.530, "lon": -0.125, "address": "5 Mock Crescent (fake)"},
    {"id": "J-006", "title": "Pipe survey", "required_skill": "water", "priority": 4, "duration_min": 55, "lat": 51.488, "lon": -0.105, "address": "6 Dummy Way (fake)"},
]


def seed(store: Store) -> None:
    if store.get("depot", DEPOT["id"]) is not None:
        return
    store.put("depot", DEPOT)
    for tech in TECHNICIANS:
        store.put("technician", {**tech, "depot_id": DEPOT["id"]})
    for job in JOBS:
        store.put("job", {**job, "depot_id": DEPOT["id"], "date": DEMO_DATE, "status": "open"})


def generate_jobs(n: int, depot_id: str, date: str, offset: int = 0) -> list[dict]:
    """Deterministic synthetic day of jobs that are each covered by at least one skilled technician."""
    out = []
    for i in range(offset + 1, offset + n + 1):
        out.append({
            "id": f"G-{date}-{i:03d}", "title": f"Synthetic visit {i}", "required_skill": SKILLS[i % 3],
            "priority": 1 + (i * 7) % 5, "duration_min": 30 + (i * 13) % 50,
            "lat": round(51.48 + ((i * 37) % 60) / 1000, 4), "lon": round(-0.17 + ((i * 53) % 90) / 1000, 4),
            "address": f"{i} Synthetic Street (fake)", "depot_id": depot_id, "date": date, "status": "open",
        })
    return out


def generate_technicians(n: int, depot_id: str) -> list[dict]:
    return [{"id": f"GT-{i:02d}", "name": f"Generated technician {i}",
             "skills": [SKILLS[i % 3], SKILLS[(i + 1) % 3]], "shift_minutes": 480, "depot_id": depot_id}
            for i in range(1, n + 1)]
