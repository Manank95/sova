"""The tool registry: typed tools over the same service functions the REST handlers call
(docs/design/p5-dashboard-plan.md §8). Two front doors use it: the native chat loop
(`sova/chat`) and the MCP server (`sova mcp`, `sova/tools/mcp_server.py`).

Import `sova.tools.registry` for the registry itself; this package module imports
nothing, so either side of the API can load first.
"""
