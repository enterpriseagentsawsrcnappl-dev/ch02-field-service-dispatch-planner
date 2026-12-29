# Request flow: drafting a plan version

This sequence follows one `POST /v1/plans` request from the depot header check through the LangGraph draft path to the stored plan version. The planner loads the day's jobs, plans routes, validates them, and stores a draft only when validation finds no problems. The response reports the stored version and the ordered trace of tool calls.

```mermaid
sequenceDiagram
  participant C as Client
  participant API as app/main.py
  participant P as app/agent.py DispatchPlanner
  participant T as app/tools.py
  participant M as app/llm.py PlanningModel
  participant S as app/store.py Store
  C->>API: POST /v1/plans with X-Account-Id and date
  API->>S: get_depot via get_depot_id check
  alt unknown depot
    API-->>C: 403 forbidden
  else known depot
    API->>P: draft(depot_id, date)
    P->>T: get_jobs_and_skills
    T->>S: read depot, technicians, jobs
    P->>T: plan_day with estimator and model.order
    T->>M: order candidate jobs per technician
    P->>T: validate_plan
    alt problems found
      P-->>API: invalid, plan is not stored
      API-->>C: error with problems
    else no problems
      P->>T: save_plan_draft
      T->>S: store new version, never overwritten
      P-->>API: draft_stored with plan and trace
      API-->>C: 201 RunOut
    end
  end
```
