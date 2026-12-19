"""Tools the agents can call. Each tool = JSON schema for the model + a Python function."""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .db import connect, connect_readonly
from .rag import KnowledgeBase


@dataclass
class ToolContext:
    db_path: Path
    kb: KnowledgeBase
    sql_row_limit: int = 50
    agent_name: str = "agent"


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    fn: Callable[..., Any]

    def schema(self) -> dict[str, Any]:
        return {"type": "function",
                "function": {"name": self.name, "description": self.description, "parameters": self.parameters}}


class ToolError(Exception):
    pass


def _obj(props: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": required}


# ---------------------------------------------------------------- tool bodies

def search_knowledge(ctx: ToolContext, query: str, k: int = 4) -> list[dict]:
    return ctx.kb.search(query, k=max(1, min(int(k), 8)))


def get_order(ctx: ToolContext, order_id: int) -> dict:
    with connect(ctx.db_path) as conn:
        row = conn.execute(
            "SELECT o.id, o.status, o.created_at, o.total, c.name AS customer, c.email, c.city "
            "FROM orders o JOIN customers c ON c.id = o.customer_id WHERE o.id = ?", (int(order_id),)
        ).fetchone()
        if not row:
            raise ToolError(f"Order {order_id} not found")
        items = conn.execute(
            "SELECT p.name, p.category, i.qty, i.unit_price FROM order_items i "
            "JOIN products p ON p.id = i.product_id WHERE i.order_id = ?", (int(order_id),)
        ).fetchall()
    return {**dict(row), "items": [dict(i) for i in items]}


def list_customer_orders(ctx: ToolContext, email: str) -> dict:
    with connect(ctx.db_path) as conn:
        cust = conn.execute("SELECT id, name, city FROM customers WHERE lower(email) = lower(?)", (email,)).fetchone()
        if not cust:
            raise ToolError(f"No customer with email {email}")
        orders = conn.execute(
            "SELECT o.id, o.status, o.created_at, o.total, "
            "group_concat(p.name || ' x' || i.qty, '; ') AS items FROM orders o "
            "LEFT JOIN order_items i ON i.order_id = o.id LEFT JOIN products p ON p.id = i.product_id "
            "WHERE o.customer_id = ? GROUP BY o.id ORDER BY o.created_at DESC LIMIT 10",
            (cust["id"],),
        ).fetchall()
    return {"customer": dict(cust), "orders": [dict(o) for o in orders]}


def create_ticket(ctx: ToolContext, subject: str, body: str, priority: str = "medium",
                  customer_email: str | None = None) -> dict:
    if priority not in ("low", "medium", "high", "urgent"):
        priority = "medium"
    with connect(ctx.db_path) as conn:
        cur = conn.execute(
            "INSERT INTO tickets (customer_email, subject, body, priority, created_by) VALUES (?,?,?,?,?)",
            (customer_email, subject[:200], body[:4000], priority, ctx.agent_name),
        )
        tid = cur.lastrowid
    return {"ticket_id": tid, "priority": priority, "status": "open"}


_SQL_START = re.compile(r"^\s*(select|with)\b", re.I)


def run_sql(ctx: ToolContext, query: str) -> dict:
    q = query.strip().rstrip(";").strip()
    if not _SQL_START.match(q):
        raise ToolError("Only SELECT / WITH queries are allowed")
    if ";" in q:
        raise ToolError("Only one statement is allowed")
    conn = connect_readonly(ctx.db_path)
    try:
        cur = conn.execute(q)
        cols = [d[0] for d in cur.description or []]
        rows = cur.fetchmany(ctx.sql_row_limit + 1)
    except sqlite3.DatabaseError as exc:
        raise ToolError(f"SQL error: {exc}") from exc
    finally:
        conn.close()
    truncated = len(rows) > ctx.sql_row_limit
    rows = rows[: ctx.sql_row_limit]
    return {"columns": cols, "rows": [list(r) for r in rows], "row_count": len(rows), "truncated": truncated}


def list_recent_invoices(ctx: ToolContext, limit: int = 10) -> list[dict]:
    with connect(ctx.db_path) as conn:
        rows = conn.execute(
            "SELECT id, vendor, invoice_number, invoice_date, currency, total, warnings_json FROM invoices "
            "ORDER BY id DESC LIMIT ?", (max(1, min(int(limit), 50)),)
        ).fetchall()
    return [{**dict(r), "warnings": json.loads(r["warnings_json"])} for r in rows]


def list_open_tickets(ctx: ToolContext, limit: int = 20) -> list[dict]:
    with connect(ctx.db_path) as conn:
        rows = conn.execute(
            "SELECT id, customer_email, subject, priority, created_at FROM tickets WHERE status = 'open' "
            "ORDER BY CASE priority WHEN 'urgent' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END, "
            "created_at DESC LIMIT ?", (max(1, min(int(limit), 50)),)
        ).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------- registry

TOOLS: dict[str, Tool] = {t.name: t for t in [
    Tool("search_knowledge",
         "Search the company knowledge base (return, shipping, warranty policies, FAQ). Always use it before "
         "answering a policy question, and cite the returned source and section.",
         _obj({"query": {"type": "string", "description": "Search query, Arabic or English"},
               "k": {"type": "integer", "description": "Number of passages (1-8)"}}, ["query"]),
         search_knowledge),
    Tool("get_order", "Get an order by its numeric id, with status, customer and items.",
         _obj({"order_id": {"type": "integer"}}, ["order_id"]), get_order),
    Tool("list_customer_orders", "List the latest orders of a customer by email, with the items in each order.",
         _obj({"email": {"type": "string"}}, ["email"]), list_customer_orders),
    Tool("create_ticket",
         "Open a support ticket for a human team when the issue needs action (refund delay, wrong item, warranty "
         "claim, complaint). Choose priority according to policy.",
         _obj({"subject": {"type": "string"}, "body": {"type": "string"},
               "priority": {"type": "string", "enum": ["low", "medium", "high", "urgent"]},
               "customer_email": {"type": "string"}}, ["subject", "body", "priority"]),
         create_ticket),
    Tool("run_sql", "Run ONE read-only SQLite SELECT query on the business database and get rows back.",
         _obj({"query": {"type": "string", "description": "A single SELECT or WITH statement"}}, ["query"]),
         run_sql),
    Tool("list_recent_invoices", "List the latest supplier invoices extracted by the documents pipeline.",
         _obj({"limit": {"type": "integer"}}, []), list_recent_invoices),
    Tool("list_open_tickets", "List open support tickets sorted by priority.",
         _obj({"limit": {"type": "integer"}}, []), list_open_tickets),
]}


def call_tool(ctx: ToolContext, name: str, args: dict[str, Any]) -> tuple[bool, Any]:
    """Run a tool and never raise: errors go back to the model so it can recover."""
    tool = TOOLS.get(name)
    if not tool:
        return False, f"Unknown tool {name}"
    try:
        return True, tool.fn(ctx, **args)
    except ToolError as exc:
        return False, str(exc)
    except TypeError as exc:
        return False, f"Bad arguments for {name}: {exc}"
