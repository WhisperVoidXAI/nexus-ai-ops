"""KPIs straight from SQL, and an executive report written by the reporter agent."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .db import connect
from .llm import LLM

REPORT_PROMPT = """You are the reporting agent of Nova Electronics. Write a short executive report in {lang}
from the KPI JSON below. Use markdown with these sections: Summary (3 bullets), Sales, Customers & Support,
Risks, Recommended actions (3 numbered, concrete). Use only the numbers given; do not invent data.

KPIs:
{kpis}"""


def compute_kpis(db_path: Path, days: int = 30) -> dict[str, Any]:
    window = f"-{int(days)} days"
    with connect(db_path) as conn:
        def one(sql, *args):
            return conn.execute(sql, args).fetchone()

        anchor = one("SELECT max(created_at) AS m FROM orders")["m"] or "now"
        cur = one(
            "SELECT count(*) n, coalesce(sum(total),0) rev FROM orders WHERE status NOT IN ('cancelled','returned') "
            "AND created_at >= datetime(?, ?)", anchor, window)
        prev = one(
            "SELECT coalesce(sum(total),0) rev FROM orders WHERE status NOT IN ('cancelled','returned') "
            "AND created_at >= datetime(?, ?) AND created_at < datetime(?, ?)",
            anchor, f"-{2 * int(days)} days", anchor, window)
        by_day = conn.execute(
            "SELECT date(created_at) d, round(sum(total),2) rev, count(*) n FROM orders "
            "WHERE status NOT IN ('cancelled','returned') AND created_at >= datetime(?, ?) GROUP BY d ORDER BY d",
            (anchor, window)).fetchall()
        top = conn.execute(
            "SELECT p.name, sum(i.qty) units, round(sum(i.qty*i.unit_price),2) revenue FROM order_items i "
            "JOIN orders o ON o.id=i.order_id JOIN products p ON p.id=i.product_id "
            "WHERE o.status NOT IN ('cancelled','returned') AND o.created_at >= datetime(?, ?) "
            "GROUP BY p.id ORDER BY revenue DESC LIMIT 5", (anchor, window)).fetchall()
        cats = conn.execute(
            "SELECT p.category, round(sum(i.qty*i.unit_price),2) revenue FROM order_items i "
            "JOIN orders o ON o.id=i.order_id JOIN products p ON p.id=i.product_id "
            "WHERE o.status NOT IN ('cancelled','returned') AND o.created_at >= datetime(?, ?) "
            "GROUP BY p.category ORDER BY revenue DESC", (anchor, window)).fetchall()
        tickets = conn.execute(
            "SELECT priority, count(*) n FROM tickets WHERE status='open' GROUP BY priority").fetchall()
        returns = one(
            "SELECT round(100.0*sum(status='returned')/max(count(*),1),1) r FROM orders "
            "WHERE created_at >= datetime(?, ?)", anchor, window)["r"]
        low_stock = conn.execute("SELECT name, stock FROM products WHERE stock < 10 ORDER BY stock").fetchall()
        inv = one("SELECT count(*) n, sum(warnings_json != '[]') flagged FROM invoices")
        runs = one("SELECT count(*) n, round(avg(latency_ms)) avg_ms FROM runs")

    revenue = round(cur["rev"], 2)
    growth = round(100 * (cur["rev"] - prev["rev"]) / prev["rev"], 1) if prev["rev"] else None
    return {
        "period_days": days,
        "revenue": revenue,
        "revenue_growth_pct": growth,
        "orders": cur["n"],
        "avg_order_value": round(cur["rev"] / cur["n"], 2) if cur["n"] else 0,
        "return_rate_pct": returns or 0,
        "revenue_by_day": [dict(r) for r in by_day],
        "top_products": [dict(r) for r in top],
        "revenue_by_category": [dict(r) for r in cats],
        "open_tickets": {r["priority"]: r["n"] for r in tickets},
        "low_stock": [dict(r) for r in low_stock],
        "invoices": {"total": inv["n"], "flagged": inv["flagged"] or 0},
        "agent_runs": {"total": runs["n"], "avg_latency_ms": runs["avg_ms"]},
    }


def executive_report(llm: LLM, db_path: Path, lang: str = "Arabic") -> dict[str, Any]:
    kpis = compute_kpis(db_path)
    slim = {k: v for k, v in kpis.items() if k != "revenue_by_day"}
    reply = llm.chat([{"role": "user", "content": REPORT_PROMPT.format(
        lang=lang, kpis=json.dumps(slim, ensure_ascii=False, indent=1))}])
    return {"markdown": (reply.content or "").strip(), "kpis": kpis}
