"""Offline tests: the agent stack runs against ScriptedLLM, so no API key is needed."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import ROOT, Settings
from app.db import connect, init_db
from app.extraction import Invoice, LineItem, check_invoice, process_document
from app.llm import LLMReply, ScriptedLLM, ToolCall, parse_json
from app.main import create_app
from app.rag import KnowledgeBase
from app.seed import seed
from app.tools import ToolContext, call_tool


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    return Settings(llm_api_key="", llm_base_url=None, llm_model="scripted",
                    llm_reasoning_effort=None, db_path=tmp_path / "t.db",
                    knowledge_dir=ROOT / "knowledge", max_agent_steps=5, sql_row_limit=20)


@pytest.fixture()
def ctx(settings) -> ToolContext:
    init_db(settings.db_path)
    seed(settings.db_path)
    return ToolContext(settings.db_path, KnowledgeBase.from_dir(settings.knowledge_dir), 20)


# ---------------------------------------------------------------- retrieval

def test_rag_finds_refund_policy_in_arabic_and_english(ctx):
    ar = ctx.kb.search("متى يرجع المبلغ بعد الإرجاع؟")
    en = ctx.kb.search("how long does a refund take")
    assert ar and ar[0]["source"] == "returns.md"
    assert en and en[0]["source"] == "returns.md"


# ---------------------------------------------------------------- SQL guard

@pytest.mark.parametrize("query", [
    "DELETE FROM orders",
    "UPDATE products SET price = 0",
    "SELECT 1; DROP TABLE orders",
    "WITH x AS (SELECT 1) DELETE FROM orders",
    "SELECT * FROM runs",
])
def test_sql_guard_blocks_writes_and_private_tables(ctx, query):
    ok, result = call_tool(ctx, "run_sql", {"query": query})
    assert not ok, result
    with connect(ctx.db_path) as conn:
        assert conn.execute("SELECT count(*) FROM orders").fetchone()[0] > 0


def test_sql_select_works_and_is_limited(ctx):
    ok, result = call_tool(ctx, "run_sql", {"query": "SELECT id, total FROM orders"})
    assert ok
    assert result["row_count"] == 20 and result["truncated"] is True


def test_tool_errors_are_returned_not_raised(ctx):
    ok, result = call_tool(ctx, "get_order", {"order_id": 999999})
    assert not ok and "not found" in result
    ok, result = call_tool(ctx, "get_order", {"wrong": 1})
    assert not ok and "Bad arguments" in result


# ---------------------------------------------------------------- invoices

def test_invoice_checks_catch_arithmetic_errors():
    inv = Invoice(vendor="V", invoice_number="1", invoice_date="2026-01-01", subtotal=100, tax=16, total=120,
                  line_items=[LineItem(description="a", quantity=2, unit_price=30, amount=70)])
    warnings = check_invoice(inv)
    assert any("quantity x unit price" in w for w in warnings)
    assert any("subtotal + tax" in w for w in warnings)
    assert any("line items sum" in w for w in warnings)


def test_process_document_end_to_end(settings, ctx):
    data = (ROOT / "samples" / "invoice_techsupply.txt").read_bytes()
    extracted = {"vendor": "Tech Supply Trading Co.", "invoice_number": "TS-2026-0412", "invoice_date": "2026-12-02",
                 "currency": "JOD", "subtotal": 12300, "tax": 1968, "total": 14268,
                 "line_items": [{"description": "Pulse Buds Pro", "quantity": 50, "unit_price": 120, "amount": 6000},
                                {"description": "Charger", "quantity": 200, "unit_price": 18.5, "amount": 3700},
                                {"description": "Power Bank", "quantity": 100, "unit_price": 26, "amount": 2600}]}
    llm = ScriptedLLM([LLMReply(content="```json\n" + json.dumps(extracted) + "\n```")] * 2)
    first = process_document(llm, settings.db_path, "invoice.txt", data)
    assert first["warnings"] == []
    second = process_document(llm, settings.db_path, "invoice.txt", data)
    assert any("duplicate" in w for w in second["warnings"])


def test_parse_json_tolerates_chatter():
    assert parse_json('Sure! here it is: {"agent": "support"} hope it helps') == {"agent": "support"}


# ---------------------------------------------------------------- agents + API

def _client(settings, replies):
    llm = ScriptedLLM(replies)
    return TestClient(create_app(settings, llm=llm)), llm


def _events(resp):
    return [json.loads(line[6:]) for line in resp.text.split("\n\n") if line.startswith("data: ")]


def test_chat_routes_calls_tools_and_streams_trace(settings):
    replies = [
        LLMReply(content='{"agent": "support", "reason": "wrong item received"}'),
        LLMReply(tool_calls=[ToolCall("c1", "search_knowledge", {"query": "wrong item"})]),
        LLMReply(tool_calls=[ToolCall("c2", "create_ticket", {"subject": "Wrong item", "body": "Got Lite not Pro",
                                                              "priority": "urgent"})]),
        LLMReply(content="Sorry! Ticket opened, pickup within 3 business days [returns.md › Wrong or damaged item]."),
    ]
    client, llm = _client(settings, replies)
    resp = client.post("/api/chat", json={"message": "I received the wrong earbuds"})
    assert resp.status_code == 200
    types = [e["type"] for e in _events(resp)]
    assert types == ["session", "route", "tool_call", "tool_result", "tool_call", "tool_result", "answer", "done"]
    # tool results were fed back to the model
    assert any(m["role"] == "tool" for m in llm.calls[-1])
    tickets = client.get("/api/tickets").json()
    assert tickets[0]["priority"] == "urgent" and tickets[0]["created_by"] == "support"
    runs = client.get("/api/runs").json()
    assert runs[0]["agent"] == "support" and len(runs[0]["steps"]) == 6


def test_agent_cannot_use_tools_outside_its_role(settings):
    replies = [
        LLMReply(content='{"agent": "analyst", "reason": "numbers"}'),
        LLMReply(tool_calls=[ToolCall("c1", "create_ticket", {"subject": "x", "body": "y", "priority": "low"})]),
        LLMReply(content="done"),
    ]
    client, _ = _client(settings, replies)
    events = _events(client.post("/api/chat", json={"message": "revenue?"}))
    result = next(e for e in events if e["type"] == "tool_result")
    assert result["ok"] is False


def test_router_falls_back_to_keywords(settings):
    client, _ = _client(settings, [LLMReply(content="not json"), LLMReply(content="ok")])
    events = _events(client.post("/api/chat", json={"message": "ما إجمالي المبيعات هذا الشهر؟"}))
    assert events[1]["agent"] == "analyst"


def test_kpis_and_health(settings):
    client, _ = _client(settings, [])
    k = client.get("/api/kpis").json()
    assert k["orders"] > 0 and k["revenue"] > 0 and k["top_products"]
    assert client.get("/api/health").json()["knowledge_chunks"] > 10


def test_chat_without_key_returns_503(settings):
    client = TestClient(create_app(settings))
    assert client.post("/api/chat", json={"message": "hi"}).status_code == 503


def test_provider_extra_fields_are_echoed_back():
    """Gemini 3 rejects multi-step tool calls unless thought_signature is sent back."""
    extra = {"extra_content": {"google": {"thought_signature": "sig"}}}
    msg = LLMReply(tool_calls=[ToolCall("c1", "get_order", {"order_id": 1}, extra=extra)]).as_message()
    assert msg["tool_calls"][0]["extra_content"] == extra["extra_content"]
    assert msg["tool_calls"][0]["id"] == "c1"


def test_claimed_ticket_ids():
    from app.agents import claimed_ticket_ids
    assert claimed_ticket_ids("رقم التذكرة هو: **#9284**") == {9284}
    assert claimed_ticket_ids("I opened ticket #19 for you") == {19}
    assert claimed_ticket_ids("طلبك رقم 386 تم شحنه") == set()
    assert claimed_ticket_ids("Ticket opened, pickup within 3 business days") == set()
    assert claimed_ticket_ids("فتحت تذكرة عاجلة (رقم التذكرة: 19) بخصوص الطلب رقم 274") == {19}


def test_guardrail_catches_invented_ticket(settings):
    replies = [
        LLMReply(content='{"agent": "support", "reason": "late"}'),
        LLMReply(content="Your order is late. I opened ticket #9284."),  # invented
        LLMReply(tool_calls=[ToolCall("c1", "create_ticket", {"subject": "Late", "body": "late order",
                                                              "priority": "high"})]),
        LLMReply(content="Your order is late. I opened ticket #19."),
    ]
    client, llm = _client(settings, replies)
    events = _events(client.post("/api/chat", json={"message": "order 386 is late"}))
    types = [e["type"] for e in events]
    assert "guardrail" in types and types[-2] == "answer"
    assert "#19" in events[-2]["content"]


# ---------------------------------------------------------------- one metric definition

def test_analyst_sql_matches_dashboard_kpis(settings, ctx):
    """SQL written by the analyst's rules must give the same numbers as the dashboard."""
    from app.agents import build_agents
    from app.metrics import AS_OF_SQL, REVENUE_STATUS, REVENUE_STATUS_O
    from app.reports import compute_kpis

    prompt = build_agents(settings.db_path)["analyst"].system
    assert REVENUE_STATUS in prompt and AS_OF_SQL in prompt

    kpis = compute_kpis(settings.db_path)
    ok, cats = call_tool(ctx, "run_sql", {"query": (
        "SELECT p.category, round(sum(i.qty*i.unit_price),2) AS revenue FROM order_items i "
        "JOIN orders o ON o.id=i.order_id JOIN products p ON p.id=i.product_id "
        f"WHERE {REVENUE_STATUS_O} AND o.created_at >= datetime({AS_OF_SQL}, '-30 days') "
        "GROUP BY p.category ORDER BY revenue DESC")})
    assert ok, cats
    assert [tuple(r) for r in cats["rows"]] == \
        [(c["category"], c["revenue"]) for c in kpis["revenue_by_category"]]

    ok, total = call_tool(ctx, "run_sql", {"query": (
        f"SELECT round(sum(total),2) FROM orders WHERE {REVENUE_STATUS} "
        f"AND created_at >= datetime({AS_OF_SQL}, '-30 days')")})
    assert ok and total["rows"][0][0] == kpis["revenue"]


@pytest.mark.parametrize("name,data", [
    ("bad.pdf", b"not a pdf at all"),
    ("truncated.pdf", b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog"),
    ("empty.txt", b""),
    ("photo.png", b"\x89PNG\r\n"),
])
def test_bad_uploads_return_422_not_500(settings, name, data):
    llm = ScriptedLLM([])
    client = TestClient(create_app(settings, llm))
    res = client.post("/api/documents", files={"file": (name, data)})
    assert res.status_code == 422, res.text
    assert res.json()["detail"]


def test_router_sees_previous_agent_on_follow_up(settings):
    replies = [
        LLMReply(content='{"agent": "support", "reason": "late order"}'),
        LLMReply(content="Your order is late."),
        LLMReply(content='{"agent": "support", "reason": "follow-up on the same order"}'),
        LLMReply(content="Here it is."),
    ]
    client, llm = _client(settings, replies)
    first = _events(client.post("/api/chat", json={"message": "where is order 386?"}))
    sid = first[0]["session_id"]
    _events(client.post("/api/chat", json={"message": "and the ticket number?", "session_id": sid}))
    router_input = llm.calls[2][-1]["content"]
    assert "Previous turn handled by: support" in router_input and "and the ticket number?" in router_input


def test_step_limit_forces_a_final_answer(settings):
    loop = [LLMReply(tool_calls=[ToolCall(f"c{i}", "get_order", {"order_id": 1})]) for i in range(5)]
    replies = [LLMReply(content='{"agent": "support", "reason": "order"}'), *loop,
               LLMReply(content="الطلب 1 قيد الشحن.")]
    client, llm = _client(settings, replies)   # settings.max_agent_steps == 5
    events = _events(client.post("/api/chat", json={"message": "order 1?"}))
    answer = next(e for e in events if e["type"] == "answer")
    assert answer["content"] == "الطلب 1 قيد الشحن."
    assert "tool budget" in llm.calls[-1][-1]["content"]


def test_rate_limit_error_is_readable():
    from app.agents import describe_llm_error
    msg = describe_llm_error(Exception("RateLimitError: Error code: 429"))
    assert "429" in msg and "دقيقة" in msg


def test_customer_orders_include_items(ctx):
    with connect(ctx.db_path) as conn:
        email = conn.execute("SELECT c.email FROM customers c JOIN orders o ON o.customer_id=c.id LIMIT 1").fetchone()[0]
    ok, res = call_tool(ctx, "list_customer_orders", {"email": email})
    assert ok and res["orders"] and all(o["items"] for o in res["orders"])


def test_ticket_requires_policy_lookup_first(settings):
    replies = [
        LLMReply(content='{"agent": "support", "reason": "wrong item"}'),
        LLMReply(tool_calls=[ToolCall("c1", "create_ticket", {"subject": "Wrong item", "body": "x", "priority": "medium"})]),
        LLMReply(tool_calls=[ToolCall("c2", "search_knowledge", {"query": "wrong item"})]),
        LLMReply(tool_calls=[ToolCall("c3", "create_ticket", {"subject": "Wrong item", "body": "x", "priority": "urgent"})]),
        LLMReply(content="Ticket opened."),
    ]
    client, _ = _client(settings, replies)
    results = [e for e in _events(client.post("/api/chat", json={"message": "wrong item"})) if e["type"] == "tool_result"]
    assert [r["ok"] for r in results] == [False, True, True]
    assert "search_knowledge" in results[0]["preview"]
    tickets = client.get("/api/tickets").json()
    assert tickets[0]["priority"] == "urgent" and not any(t["priority"] == "medium" and t["subject"] == "Wrong item" for t in tickets)
