# Agentic flow: the dispatch planner graph

This state diagram shows the two paths through the LangGraph graph built in `DispatchPlanner._build` in `app/agent.py`. The draft path loads, plans, validates and stores a draft, and an invalid plan ends without being stored. The publish path only runs `publish_plan`, which refuses unless the version has been approved.

```mermaid
stateDiagram-v2
  [*] --> Load: mode draft
  [*] --> Publish: mode publish
  Load --> Plan: get_jobs_and_skills granted
  Plan --> Validate: estimate_travel granted, routes planned
  Validate --> StoreDraft: no problems
  Validate --> Invalid: problems found
  StoreDraft --> DraftStored: save_plan_draft granted
  Publish --> Published: approved, publish_plan granted
  Publish --> NotApproved: not approved, refused
  Load --> Denied: scope missing
  Plan --> Denied: scope missing
  StoreDraft --> Denied: scope missing
  Publish --> Denied: scope missing
  DraftStored --> [*]
  Invalid --> [*]
  Published --> [*]
  NotApproved --> [*]
  Denied --> [*]
```
