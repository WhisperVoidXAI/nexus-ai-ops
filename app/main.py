"""FastAPI app: chat with a live agent trace (Server-Sent Events), documents, KPIs, reports."""
from __future__ import annotations

import json
import uuid
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from .agents import Orchestrator
from .config import ROOT, Settings, load_settings
from .db import connect, init_db
from .extraction import ExtractionError, process_document
from .llm import LLM, LLMError, OpenAICompatLLM
from .rag import KnowledgeBase
from .reports import compute_kpis, executive_report
from .seed import seed
from .tools import ToolContext

NO_KEY = "LLM_API_KEY is not set. Add it to .env (see .env.example) and restart."
MAX_UPLOAD = 5 * 1024 * 1024


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    session_id: str | None = None


class ReportIn(BaseModel):
    lang: str = "Arabic"


def create_app(settings: Settings | None = None, llm: LLM | None = None) -> FastAPI:
    settings = settings or load_settings()
    init_db(settings.db_path)
    seed(settings.db_path)
    kb = KnowledgeBase.from_dir(settings.knowledge_dir)
    if llm is None and settings.llm_api_key:
        llm = OpenAICompatLLM(settings.llm_api_key, settings.llm_model, settings.llm_base_url,
                              reasoning_effort=settings.llm_reasoning_effort)
    ctx = ToolContext(settings.db_path, kb, settings.sql_row_limit)
    orch = Orchestrator(llm, ctx, settings.max_agent_steps) if llm else None

    app = FastAPI(title="Nexus AI Ops", version="1.0.0",
                  description="Multi-agent AI operations platform: support, analytics, documents, reporting.")

    def need_llm() -> LLM:
        if llm is None:
            raise HTTPException(503, NO_KEY)
        return llm

    @app.get("/api/health")
    def health():
        return {"status": "ok", "llm": bool(llm), "model": settings.llm_model if llm else None,
                "knowledge_chunks": len(kb.chunks)}

    @app.post("/api/chat")
    def chat(body: ChatIn):
        need_llm()
        session_id = body.session_id or uuid.uuid4().hex

        def stream():
            yield f"data: {json.dumps({'type': 'session', 'session_id': session_id})}\n\n"
            for event in orch.handle(session_id, body.message):
                yield f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.post("/api/documents")
    async def upload(file: UploadFile = File(...)):
        model = need_llm()
        data = await file.read(MAX_UPLOAD + 1)
        if len(data) > MAX_UPLOAD:
            raise HTTPException(413, "File too large (max 5 MB)")
        try:
            # LLM extraction blocks for seconds: keep it off the event loop so chat streams stay live
            return await run_in_threadpool(process_document, model, settings.db_path, file.filename or "document", data)
        except ExtractionError as exc:
            raise HTTPException(422, str(exc))
        except LLMError as exc:
            raise HTTPException(502, str(exc))

    @app.get("/api/invoices")
    def invoices():
        with connect(settings.db_path) as conn:
            rows = conn.execute("SELECT * FROM invoices ORDER BY id DESC LIMIT 100").fetchall()
        return [{**dict(r), "line_items": json.loads(r["line_items_json"]),
                 "warnings": json.loads(r["warnings_json"])} for r in rows]

    @app.get("/api/tickets")
    def tickets(status: str = "open"):
        with connect(settings.db_path) as conn:
            rows = conn.execute(
                "SELECT * FROM tickets WHERE status = ? ORDER BY CASE priority WHEN 'urgent' THEN 0 "
                "WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END, created_at DESC LIMIT 100", (status,)
            ).fetchall()
        return [dict(r) for r in rows]

    @app.post("/api/tickets/{ticket_id}/resolve")
    def resolve(ticket_id: int):
        with connect(settings.db_path) as conn:
            cur = conn.execute("UPDATE tickets SET status='resolved' WHERE id=?", (ticket_id,))
        if not cur.rowcount:
            raise HTTPException(404, "Ticket not found")
        return {"id": ticket_id, "status": "resolved"}

    @app.get("/api/kpis")
    def kpis(days: int = 30):
        return compute_kpis(settings.db_path, max(1, min(days, 180)))

    @app.get("/api/runs")
    def runs(limit: int = 20):
        with connect(settings.db_path) as conn:
            rows = conn.execute(
                "SELECT id, session_id, agent, user_message, final_answer, latency_ms, created_at, steps_json "
                "FROM runs ORDER BY id DESC LIMIT ?", (max(1, min(limit, 100)),)).fetchall()
        return [{**dict(r), "steps": json.loads(r["steps_json"])} for r in rows]

    @app.post("/api/report")
    def report(body: ReportIn):
        try:
            return executive_report(need_llm(), settings.db_path, body.lang)
        except LLMError as exc:
            raise HTTPException(502, str(exc))

    static_dir = ROOT / "static"
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(Path(static_dir) / "index.html")

    return app
