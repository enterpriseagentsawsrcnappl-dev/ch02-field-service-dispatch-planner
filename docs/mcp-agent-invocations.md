# MCP and agent tool invocations

This sequence shows how an MCP host reaches the planner through `app/mcp_server.py` and how each agent step checks its tool against `TOOL_PERMISSIONS` in `app/tools.py`. The `plan.draft` tool runs the same LangGraph draft path as the REST route. Approval and publishing are not exposed over MCP, so an MCP host can only read jobs, estimate travel and draft versions.

```mermaid
sequenceDiagram
  participant H as MCP host
  participant MCP as app/mcp_server.py
  participant T as app/tools.py
  participant P as app/agent.py DispatchPlanner
  participant S as app/store.py Store
  H->>MCP: plan.draft(depot_id, date)
  MCP->>T: get_depot scope check
  alt depot not allowed
    MCP-->>H: error depot is not allowed
  else depot allowed
    MCP->>P: draft(depot_id, date, mcp draft)
    loop each graph node tool
      P->>P: _call(tool) against TOOL_PERMISSIONS
      alt permission missing
        P-->>MCP: denied, trace has denied tool
      else permission granted
        P->>T: run tool, for example save_plan_draft
        T->>S: read or write
      end
    end
    P-->>MCP: status, trace, error
    MCP-->>H: result
  end
  H->>MCP: jobs.list or plan.get
  MCP-->>H: read-only result
```
