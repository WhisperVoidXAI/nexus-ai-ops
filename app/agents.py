"""Multi-agent orchestration: a router picks a specialist, the specialist runs a
tool-calling loop, and every step is emitted as a trace event for the UI."""
from __future__ import annotations

import json
import re
import time
from datetime import date
from dataclasses import dataclass, field
from typing import Any, Iterator

from .db import connect, schema_description
from .llm import LLM, LLMError, parse_json
from .metrics import ANALYST_RULES
from .tools import TOOLS, ToolContext, call_tool

LANG_RULE = "Always reply in the same language as the user (Arabic or English). Be concise and concrete."


@dataclass
class AgentSpec:
    name: str
    title: str
    title_ar: str
    system: str
    tools: list[str]


def build_agents(db_path) -> dict[str, AgentSpec]:
    return {
        "support": AgentSpec(
            "support", "Customer Support Agent", "وكيل خدمة العملاء",
            "You are the customer support agent of Nova Electronics. Answer only from the knowledge base and "
            "order data you retrieve with tools; never invent policies. Cite sources as [file › section]. "
            "For delivery questions, compare the order date with today's date and the shipping policy, and say "
            "clearly whether the order is late; a late order needs a high priority ticket. "
            "Ticket ids exist only after you call create_ticket: never claim a ticket you did not create. "
            "Before create_ticket, call search_knowledge for the case so the priority follows the policy "
            "(for example a wrong or damaged item is always urgent). "
            "When the customer needs action from a human (refund delay, wrong or damaged item, warranty claim, "
            "complaint), open a ticket with the priority the policy requires and give the customer the ticket id. "
            + LANG_RULE,
            ["search_knowledge", "get_order", "list_customer_orders", "create_ticket"],
        ),
        "analyst": AgentSpec(
            "analyst", "Business Analyst Agent", "وكيل تحليل البيانات",
            "You are the business analyst agent. Answer questions about sales, products, customers and tickets by "
            "writing SQLite SELECT queries with run_sql. Dates are ISO text. If a query fails, read the error "
            "and fix it. Report key numbers clearly (round money to 2 decimals) and add one short insight.\n\n"
            + ANALYST_RULES + "\n\nSchema:\n" + schema_description(db_path) + "\n" + LANG_RULE,
            ["run_sql"],
        ),
        "operations": AgentSpec(
            "operations", "Operations Agent", "وكيل العمليات",
            "You are the operations agent. You track supplier invoices extracted from documents and the support "
            "ticket queue. Flag invoices with warnings and urgent tickets first, and propose next actions. "
            + LANG_RULE,
            ["list_recent_invoices", "list_open_tickets", "run_sql"],
        ),
    }


ROUTER_PROMPT = """You route messages for an AI operations platform. Agents:
- support: customer questions, orders, returns, refunds, shipping, warranty, complaints.
- analyst: business questions about sales, revenue, products, customers, trends, numbers.
- operations: supplier invoices, documents, the internal ticket queue, operational follow-up.
A short follow-up about the matter of the previous turn (its ticket, order, numbers) goes to the agent that
handled that turn, unless the topic clearly changed.
Reply with JSON only: {"agent": "<support|analyst|operations>", "reason": "<one short sentence>"}"""

STEP_LIMIT_PROMPT = ("SYSTEM CHECK: the tool budget for this request is used up. Do not call tools. Write the final "
                     "answer now from what the tools already returned, in the user's language. Mention any ticket "
                     "you created by its id, and say plainly what is still unresolved.")

_KEYWORDS = {
    "analyst": r"revenue|sales|profit|top|trend|how many|average|مبيعات|ايراد|إيراد|أرباح|ارباح|أكثر|اكثر|متوسط|كم عدد",
    "operations": r"invoice|supplier|vendor|ticket queue|فاتور|مورد|التذاكر",
}


def heuristic_route(message: str) -> str:
    for agent, pattern in _KEYWORDS.items():
        if re.search(pattern, message, re.I):
            return agent
    return "support"


GUARD_PROMPT = ("SYSTEM CHECK: your answer mentions a ticket number, but no ticket was created in this "
                "conversation turn. If a ticket is needed, call create_ticket now and use the id it returns. "
                "Otherwise rewrite the answer without any ticket number. Never invent ids.")
_TICKET_ID = re.compile(
    r"(?:ticket|تذكر[ةه])\s*(?:id|no\.?|number|رقم|هو|هي)?\s*:?\s*\**\s*#?\s*(\d{1,7})", re.I)


def claimed_ticket_ids(text: str) -> set[int]:
    """Ticket numbers an answer claims (e.g. 'ticket #19', 'رقم التذكرة: 19', '#19')."""
    return {int(n) for n in _TICKET_ID.findall(text or "")}


def describe_llm_error(exc: Exception) -> str:
    """Turn provider failures into a message an operator can act on."""
    text = str(exc)
    if "429" in text or "RateLimit" in text:
        return ("مزوّد النموذج أوقف الطلبات مؤقتاً لأن حد الطلبات في الدقيقة امتلأ (429). أعد المحاولة بعد دقيقة. "
                "Model provider rate limit reached (429); retry in a minute.")
    if "401" in text or "403" in text or "Authentication" in text or "PermissionDenied" in text:
        return "مفتاح النموذج مرفوض. تحقّق من LLM_API_KEY في ملف .env. The model API key was rejected."
    if "Timeout" in text or "timed out" in text:
        return "انتهت مهلة الاتصال بالنموذج. أعد المحاولة. The model request timed out; retry."
    return f"تعذّر الاتصال بالنموذج. LLM error: {text[:200]}"


def _now_ms(start: float) -> int:
    return int((time.perf_counter() - start) * 1000)


@dataclass
class Orchestrator:
    llm: LLM
    ctx: ToolContext
    max_steps: int = 8
    history_window: int = 10
    sessions: dict[str, list[dict[str, str]]] = field(default_factory=dict)
    last_agent: dict[str, str] = field(default_factory=dict)

    def __post_init__(self):
        self.agents = build_agents(self.ctx.db_path)

    def route(self, message: str, history: list[dict[str, str]] | None = None,
              previous: str | None = None) -> tuple[str, str]:
        content = message
        if previous and history:
            recent = "\n".join(f"{m['role']}: {m['content'][:300]}" for m in history[-4:])
            content = (f"Previous turn handled by: {previous}\nRecent conversation:\n{recent}\n\n"
                       f"New message: {message}")
        try:
            reply = self.llm.chat([{"role": "system", "content": ROUTER_PROMPT},
                                   {"role": "user", "content": content}])
            data = parse_json(reply.content)
            agent = str(data.get("agent", "")).strip().lower()
            if agent in self.agents:
                return agent, str(data.get("reason", ""))
        except (ValueError, AttributeError):
            pass
        return heuristic_route(message), "keyword fallback"

    def handle(self, session_id: str, message: str) -> Iterator[dict[str, Any]]:
        start = time.perf_counter()
        steps: list[dict[str, Any]] = []

        def emit(event: dict[str, Any]) -> dict[str, Any]:
            event["t_ms"] = _now_ms(start)
            steps.append(event)
            return event

        history = self.sessions.setdefault(session_id, [])
        agent_name, answer = "router", None
        try:
            agent_name, reason = self.route(message, history, self.last_agent.get(session_id))
            spec = self.agents[agent_name]
            yield emit({"type": "route", "agent": agent_name, "title": spec.title, "title_ar": spec.title_ar,
                        "reason": reason})
            answer = yield from self._run(spec, history, message, emit)
        except LLMError as exc:
            answer = None
            yield emit({"type": "error", "message": describe_llm_error(exc)})
        if answer:
            self.last_agent[session_id] = agent_name
            history.extend([{"role": "user", "content": message}, {"role": "assistant", "content": answer}])
            del history[: max(0, len(history) - self.history_window)]
        latency = _now_ms(start)
        with connect(self.ctx.db_path) as conn:
            conn.execute(
                "INSERT INTO runs (session_id, agent, user_message, final_answer, steps_json, latency_ms) "
                "VALUES (?,?,?,?,?,?)",
                (session_id, agent_name, message, answer, json.dumps(steps, ensure_ascii=False, default=str), latency),
            )
        yield {"type": "done", "latency_ms": latency, "t_ms": latency}

    def _run(self, spec: AgentSpec, history, message, emit):
        ctx = ToolContext(self.ctx.db_path, self.ctx.kb, self.ctx.sql_row_limit, agent_name=spec.name)
        schemas = [TOOLS[n].schema() for n in spec.tools]
        system = f"Today's date: {date.today().isoformat()}.\n{spec.system}"
        messages: list[dict[str, Any]] = [{"role": "system", "content": system}, *history,
                                          {"role": "user", "content": message}]
        tickets_created: set[int] = set()
        policy_checked = False
        guard_used = False
        for _ in range(self.max_steps):
            reply = self.llm.chat(messages, schemas)
            if not reply.tool_calls:
                answer = (reply.content or "").strip()
                claimed = claimed_ticket_ids(answer)
                if "create_ticket" in spec.tools and claimed - tickets_created and not guard_used:
                    # Guardrail: the model claimed a ticket it never created. Make it act or correct itself.
                    guard_used = True
                    yield emit({"type": "guardrail", "agent": spec.name,
                                "message": f"Answer cites ticket(s) {sorted(claimed - tickets_created)} that were "
                                           "never created; asking the agent to fix it."})
                    messages.append({"role": "assistant", "content": answer})
                    messages.append({"role": "user", "content": GUARD_PROMPT})
                    continue
                yield emit({"type": "answer", "agent": spec.name, "content": answer})
                return answer
            messages.append(reply.as_message())
            for tc in reply.tool_calls:
                yield emit({"type": "tool_call", "agent": spec.name, "tool": tc.name, "args": tc.arguments})
                if tc.name not in spec.tools:
                    ok, result = False, f"Tool {tc.name} is not available to this agent"
                elif tc.name == "create_ticket" and "search_knowledge" in spec.tools and not policy_checked:
                    # Priority must come from the policy, not the model's guess.
                    ok, result = False, ("Check the policy first: call search_knowledge for this case, then "
                                         "create the ticket with the priority the policy requires.")
                else:
                    if tc.name == "search_knowledge":
                        policy_checked = True
                    ok, result = call_tool(ctx, tc.name, tc.arguments)
                    if ok and tc.name == "create_ticket":
                        tickets_created.add(int(result["ticket_id"]))
                payload = json.dumps(result, ensure_ascii=False, default=str)
                yield emit({"type": "tool_result", "agent": spec.name, "tool": tc.name, "ok": ok,
                            "preview": payload[:400]})
                messages.append({"role": "tool", "tool_call_id": tc.id, "content": payload[:8000]})
        messages.append({"role": "user", "content": STEP_LIMIT_PROMPT})
        answer = (self.llm.chat(messages).content or "").strip()
        if not answer:
            answer = ("لم أتمكن من إكمال الطلب ضمن حد الخطوات، وسيتابع معك أحد الموظفين. "
                      "I could not finish this request within the step limit; a human will follow up.")
            if tickets_created:
                answer += f" Ticket(s): {', '.join(f'#{t}' for t in sorted(tickets_created))}"
        yield emit({"type": "answer", "agent": spec.name, "content": answer})
        return answer
