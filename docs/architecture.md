# Architecture: field-service dispatch planner

This diagram shows the components of the dispatch planner and how they relate. The REST routes in `app/main.py` and the MCP server in `app/mcp_server.py` both reach the LangGraph planner in `app/agent.py`, which calls the plain tools in `app/tools.py`. The Amazon Location, Amazon Bedrock and PostgreSQL parts are stand-ins or optional adapters, and the unit tests do not call them.

```mermaid
flowchart LR
  Client["REST client or MCP host"] --> API["app/main.py REST routes"]
  Client --> MCP["app/mcp_server.py FastMCP tools"]
  API --> Planner["app/agent.py DispatchPlanner, LangGraph StateGraph"]
  MCP --> Planner
  API --> Tools["app/tools.py tools and TOOL_PERMISSIONS"]
  Planner --> Tools
  Planner --> Model["app/llm.py PlanningModel"]
  Planner --> Estimator["app/tools.py travel estimator"]
  Tools --> Store["app/store.py Store"]
  Model --> Offline["OfflineModel, local ordering"]
  Model --> Bedrock["BedrockModel, Amazon Bedrock Converse, not called in tests"]
  Estimator --> Haversine["HaversineEstimator, offline default"]
  Estimator --> Location["LocationEstimator, Amazon Location CalculateRoute, optional"]
  Store --> Postgres["PostgresStore, local stand-in for DynamoDB"]
  Store --> Memory["MemoryStore, tests and demo"]
```
