"""One definition of the business metrics, shared by the KPI dashboard and the analyst agent.

Without this, the dashboard and the agent can both be "right" and still disagree: the dashboard
excluded cancelled and returned orders from revenue while the agent's ad-hoc SQL counted them.
"""
from __future__ import annotations

EXCLUDED_STATUSES = ("cancelled", "returned")

# SQL fragments. `o` is the orders alias used when joining order_items.
REVENUE_STATUS = "status NOT IN ('cancelled','returned')"
REVENUE_STATUS_O = "o.status NOT IN ('cancelled','returned')"

# Reporting periods end at the latest order in the data, not the wall clock, so a dataset
# that was seeded earlier still reports full periods.
AS_OF_SQL = "(SELECT max(created_at) FROM orders)"

ANALYST_RULES = f"""Business definitions (the dashboard uses exactly these; follow them so numbers match):
- Revenue / sales / orders counted as sales: only orders with {REVENUE_STATUS}.
  Order revenue = orders.total. Product or category revenue = sum(order_items.qty * order_items.unit_price).
- "Last N days" means created_at >= datetime({AS_OF_SQL}, '-N days').
  "This month vs last month" means the last 30 days vs the 30 days before that, on the same anchor.
- Return rate = returned orders / all orders in the period (all statuses), as a percentage.
- Mention when a number includes cancelled or returned orders, if a user explicitly asks for them."""
