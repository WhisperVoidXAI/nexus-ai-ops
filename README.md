# Nexus AI Ops — Multi-Agent AI Operations Platform

A production-style platform where several AI agents run a company's daily operations: customer support
grounded in company documents, business analytics in plain language, invoice extraction with arithmetic
validation, and AI-written executive reports. Every agent step (routing, tool calls, results) is streamed
live to an Arabic RTL dashboard.

The interface is an editorial "control room" designed in Google Stitch: warm paper background, ink hairlines,
one vermilion accent for live and urgent states, IBM Plex Sans Arabic with IBM Plex Mono for every figure,
and a vertical timeline that shows each agent's steps as they happen. Plain CSS and vanilla JS, no build step.

![Nexus AI Ops control room](docs/screenshot.jpg)

منصة وكلاء ذكاء اصطناعي متعددين تدير عمليات شركة: خدمة عملاء من مستندات الشركة، وتحليل بيانات بالأسئلة العادية،
واستخراج بيانات فواتير الموردين مع التحقق من الحسابات، وتقارير تنفيذية يكتبها الذكاء الاصطناعي، مع عرض مباشر لكل خطوة يقوم بها كل وكيل.

## Architecture

```
            ┌────────────── Dashboard (RTL, live SSE trace) ──────────────┐
            │  chat · KPIs · analytics · tickets · invoices · reports      │
            └───────────────────────────┬──────────────────────────────────┘
                                        │ FastAPI
                               ┌────────▼────────┐
                               │     Router      │  LLM JSON routing + keyword fallback
                               └──┬─────┬─────┬──┘
                  ┌───────────────┘     │     └────────────────┐
          ┌───────▼───────┐    ┌────────▼───────┐    ┌─────────▼────────┐
          │ Support agent │    │ Analyst agent  │    │ Operations agent │
          │ RAG · orders  │    │ text-to-SQL    │    │ invoices·tickets │
          │ tickets       │    │ (read-only)    │    │                  │
          └───────┬───────┘    └────────┬───────┘    └─────────┬────────┘
                  │       tool-calling loop (max steps, errors fed back)
          ┌───────▼───────────────────────────────────────────────▼──────┐
          │ BM25 knowledge base (AR/EN)   SQLite   Documents pipeline     │
          └───────────────────────────────────────────────────────────────┘
```

| Component | What it does |
|---|---|
| **Router** | Picks the specialist agent per message (LLM JSON with a keyword fallback if the model misbehaves). |
| **Support agent** | Answers only from the knowledge base and order data, cites `[file › section]`, opens tickets with policy-correct priority. |
| **Analyst agent** | Writes SQLite queries from questions; self-corrects from SQL errors. |
| **Operations agent** | Reviews extracted invoices and the ticket queue, flags what needs action. |
| **Documents pipeline** | PDF/text → LLM extraction → Pydantic validation → checks (line math, subtotal, tax, duplicates). |
| **Reporter** | KPIs computed in SQL, narrative written by the LLM from those numbers only. |

### Engineering details
- **Model-agnostic**: any OpenAI-compatible endpoint (Gemini, Groq, OpenAI, DeepSeek, local Ollama). Default `gemini-3.1-flash-lite`: a full agent run (routing + tools + answer) takes about 2–7 s. Gemini 3 thought signatures are echoed back so multi-step tool calls work.
- **Safe text-to-SQL**: database opened read-only, a SQLite authorizer allows only reads of whitelisted tables, single statement, row limit.
- **Least privilege**: each agent can call only its own tools; a call outside its role is refused and reported.
- **Resilient tool loop**: tool errors go back to the model as results instead of crashing the run; step limit.
- **Arabic-aware retrieval**: BM25 with Arabic normalization (hamza, taa marbuta, tashkeel) and light stemming.
- **Anti-hallucination guardrail**: if an agent claims a ticket number it never created, the run is stopped and the agent must create the ticket or correct its answer.
- **Observability**: every run is stored with its full step trace and latency (`/api/runs`).
- **Tested offline**: 28 tests run the full agent stack against a scripted LLM, no API key needed, including one that checks the analyst agent and the dashboard compute revenue the same way.

## Run

```bash
python -m venv .venv
.venv/Scripts/activate            # Linux/macOS: source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env              # put your LLM_API_KEY in .env
uvicorn app.main:create_app --factory --port 8000
```

Open http://localhost:8000. The demo company data (28 products, 120 customers, 650 orders, tickets) is
seeded automatically. Try the sample invoices in `samples/` (one of them contains a deliberate line error).

Docker: `docker build -t nexus-ai-ops . && docker run -p 8000:8000 --env-file .env nexus-ai-ops`

Tests: `pytest -q`

## API

| Method | Path | |
|---|---|---|
| POST | `/api/chat` | `{message, session_id?}` → Server-Sent Events: `route`, `tool_call`, `tool_result`, `answer`, `done` |
| POST | `/api/documents` | multipart invoice upload → extracted invoice + warnings |
| GET | `/api/kpis?days=30` | revenue, growth, AOV, return rate, top products, categories, low stock |
| POST | `/api/report` | AI executive report |
| GET | `/api/tickets`, `/api/invoices`, `/api/runs` | data and agent run history |

Interactive docs at `/docs`.
