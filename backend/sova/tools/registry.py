"""The one registry (P5 plan §8). `sova/chat` and the MCP server read tools from here
and nowhere else.

NEVER A TOOL, by design and by test (tests/test_tools_registry.py walks every handler):
- allocation bounds (`controls.set_bounds`) and risk limits (`controls.set_risk_limit`):
  they change what the deterministic risk layer refuses, so no agent, chat or MCP client
  may call or propose them;
- users, access and plans (`users.create_user`, `users.update_access`);
- promotion to paper or live, and order entry of any kind;
- the mutations themselves (`controls.pause` / `resume` / `flatten` / `set_target`,
  `theme_views.merge`): a tool may PROPOSE these; only the owner's accept runs them.
"""

from __future__ import annotations

from sova.api.v1.access import Principal
from sova.tools.actions import ACTION_TOOLS
from sova.tools.base import TIERS, Tool, authorize
from sova.tools.read import READ_TOOLS

TOOLS: dict[str, Tool] = {}
for _tool in [*READ_TOOLS, *ACTION_TOOLS]:
    if _tool.name in TOOLS:
        raise RuntimeError(f"duplicate tool name {_tool.name}")
    TOOLS[_tool.name] = _tool


def get(name: str) -> Tool | None:
    tool = TOOLS.get(name)
    return tool if tool is not None and tool.enabled() else None


def tools_for(p: Principal, tiers: tuple[str, ...] = TIERS) -> list[Tool]:
    """The tools this principal may run, in registration order (a stable order keeps a
    model's cached prompt prefix valid from one call to the next)."""
    return [t for t in TOOLS.values() if t.tier in tiers and authorize(t, p) is None]
