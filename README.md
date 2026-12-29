# Field Service Dispatch Planner (ch02)

A planning agent for a utilities field-service depot. It builds a day of technician visits from skills,
shifts, job priority and travel time, explains the order it chose for each visit, replans when a job is
added, cancelled or moved, and publishes a plan only after a dispatcher approves it.

All jobs, technicians and addresses are synthetic. No GPS data is used.

## Architecture and flow diagrams

Full diagrams, each with a short description, are in `docs/`: [architecture](docs/architecture.md), [request flow](docs/request-flow.md), [agentic flow](docs/agentic-flow.md), [MCP and agent invocations](docs/mcp-agent-invocations.md).

```mermaid
flowchart LR
  API["REST API app/main.py"] --> Planner["DispatchPlanner app/agent.py LangGraph"]
  MCP["MCP server app/mcp_server.py"] --> Planner
  Planner --> Tools["app/tools.py"]
  Tools --> Store["app/store.py Store"]
  Planner --> Model["app/llm.py PlanningModel"]
```

```mermaid
sequenceDiagram
  participant C as Client
  participant API as app/main.py
  participant P as DispatchPlanner
  C->>API: POST /v1/plans with X-Account-Id and date
  API->>P: draft(depot_id, date)
  P-->>API: draft_stored or invalid
  API-->>C: RunOut with trace
```

```mermaid
stateDiagram-v2
  [*] --> Load
  Load --> Plan
  Plan --> Validate
  Validate --> StoreDraft: no problems
  Validate --> Invalid: problems
  StoreDraft --> [*]
  Invalid --> [*]
```

```mermaid
sequenceDiagram
  participant H as MCP host
  participant MCP as app/mcp_server.py
  participant P as DispatchPlanner
  H->>MCP: plan.draft(depot_id, date)
  MCP->>P: draft, each tool checked against TOOL_PERMISSIONS
  P-->>MCP: status and trace
  MCP-->>H: result
```

## Architecture

```
REST / MCP  ->  tools.py (plain functions, TOOL_PERMISSIONS per tool)
                  get_jobs_and_skills, plan_day, validate_plan, record_job_change,
                  save_plan_draft (versioned, never overwritten), approve_plan, publish_plan (refuses unless approved),
                  replay_plan (recomputes a version from its stored input snapshot)
                       ^
agent.py  DispatchPlanner: a LangGraph StateGraph (it has a workflow and an approval gate)

  START --(mode=draft)--> load -> plan -> validate --(valid)--> store_draft -> END
                                              +--(problems)--> END         (invalid plan is never stored)
  START --(mode=publish)--> publish -> END                                  (refused without dispatcher approval)
```

- Planning: per technician, the model (`llm.py`) orders the skilled, shift-feasible jobs by priority and
  travel; the first one that fits is taken. A job nobody can fit is reported as `unplanned`, never dropped.
- Travel: `HaversineEstimator` (straight line x 1.3 road factor at 35 km/h, plus 5 minutes per stop).
  `LocationEstimator` (Amazon Location `CalculateRoute`) is used only when `DISPATCH_LOCATION_CALCULATOR` is set.
- Replan: `POST /v1/events/job-changed` records the change, then drafts a new version and reports elapsed time.
- Approval: `X-Approver-Id` names the dispatcher on the approve route. Nothing in MCP can approve or publish.

## Endpoints

Swagger UI: `http://localhost:19002/docs`. OpenAPI: `/openapi.json`. The depot comes from `X-Account-Id`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/health/live`, `/health/ready` | Health probes |
| GET | `/v1/technicians` | Technicians with skills and shifts |
| GET | `/v1/jobs?date=` | Open jobs for a day |
| POST | `/v1/events/job-changed` | Job added, cancelled or moved: record and replan (200, or 422 if rejected) |
| POST | `/v1/plans` | Draft a new plan version for a date (201) |
| GET | `/v1/plans/{date}` | Current plan version |
| GET | `/v1/plans/{date}/versions/{version}` | Any stored version |
| POST | `/v1/plans/{date}/versions/{version}/replay` | Recompute from the snapshot and compare |
| POST | `/v1/plans/{date}/versions/{version}/approve` | Dispatcher approves a draft (needs `X-Approver-Id`) |
| POST | `/v1/plans/{date}/versions/{version}/publish` | Publish; 403 `not_approved` until approved |

## MCP tools

`python -m app.mcp_server`: `jobs.list`, `travel.estimate`, `plan.draft`, `plan.get`.
Approval and publishing are deliberately not exposed over MCP.

## Run with Docker Compose

```
docker compose up --build
curl -s -H "X-Account-Id: DEPOT-NORTH" "http://localhost:19002/v1/jobs?date=2026-07-14"
curl -s -X POST -H "X-Account-Id: DEPOT-NORTH" -H "Content-Type: application/json" -d '{"date":"2026-07-14"}' http://localhost:19002/v1/plans
docker compose down
```

Ports: API `19002`, PostgreSQL (pgvector) `25002`.

## Tests

```
python -m pytest -q tests/unit --cov=app --cov-report=term
```

Measured: **44 passed**. Coverage of `app/`: **89%** in total; **91%** with `app/store.py` left out.
The Bedrock and Amazon Location branches are counted, so the figure is conservative.

Acceptance criteria turned into tests:

- 90% of 50-job plans need no manual edit: `test_fifty_job_days_need_no_manual_edit_for_at_least_90_percent_of_plans`
  (ten synthetic 50-job days; measured 10 of 10 clean). **Caveat:** the generator is deterministic and
  every job is coverable by design, so this checks the planner, not real demand.
- A replan completes in under 60 seconds: `test_replan_after_a_job_change_completes_under_sixty_seconds`.
- No technician gets a job they lack the skill for: `test_no_technician_is_given_a_job_they_lack_the_skill_for`,
  plus `test_validate_flags_a_skill_mismatch` for the validator itself.
- Every plan version is stored and can be replayed: `test_every_plan_version_is_stored_and_can_be_replayed`.

Safety rules as tests: publish refused without approval, at the graph gate and at the tool
(`test_publish_without_approval_is_denied_by_the_gate`, `test_publish_is_refused_without_approval`);
an agent without `plan:publish` cannot publish; an agent without `job:write` cannot change jobs; an unknown
depot is denied before planning; an invalid plan is never stored; a job from another depot is rejected;
plan versions are never overwritten.

## Verified with Docker Compose

Run on this machine: `/health/live` and `/health/ready` returned 200 (ready reports `travel: haversine-estimate-v1`).
`GET /v1/jobs` returned the six seeded jobs. `POST /v1/plans` returned a `draft_stored` version 1 with
trace `get_jobs_and_skills, estimate_travel, save_plan_draft`. Approval by `DISP-01` set `approved`, and the
publish call then returned `published`.

## Not exercised

- Amazon Bedrock Agents: Bedrock Agents is an AWS option for planning. This project uses LangGraph and a
  local ordering model. `BedrockModel` (Converse) is code only and was not called.
- AWS Lambda (action group), Amazon EventBridge (job-change events arrive at the REST route, not EventBridge),
  Amazon DynamoDB (PostgreSQL stands in).
- Amazon Location Service: `LocationEstimator` is code only; the offline run uses the haversine estimate.
- The replan timing is measured on a 50-job day offline, not on AWS.
- Real GPS tracking is out of scope.
- The AWS deployment and the acceptance runs in an AWS account.
- Production readiness is not claimed.
