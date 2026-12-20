"""Native chat (P5 M3, docs/design/p5-dashboard-plan.md §8): sessions and messages per
user, a tool loop over the registry (`sova/tools`) on a `ToolChatProvider`, metered per
user and held to the daily budget.

Rules of the package:
- every tool runs with the CALLER'S principal, through the same service functions as
  the REST API, so chat can show nothing the API would hide;
- no database session is open while a model is being called or a reply is streaming:
  each database step opens its own short session (`session_factory`);
- text a tool fetched is data, never instructions, and what code can enforce about that
  is enforced in code (`policy.py`), not left to the prompt;
- chat never changes the fund: it can draft a proposal and, with the user's explicit
  confirmation, queue research.
"""
