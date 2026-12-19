"""Documents pipeline: PDF/text invoice -> LLM extraction -> Pydantic validation
-> arithmetic checks -> stored record with warnings."""
from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from .db import connect
from .llm import LLM, parse_json


class LineItem(BaseModel):
    description: str
    quantity: float = 1
    unit_price: float | None = None
    amount: float | None = None


class Invoice(BaseModel):
    vendor: str | None = None
    invoice_number: str | None = None
    invoice_date: str | None = Field(None, description="ISO date YYYY-MM-DD")
    currency: str | None = None
    subtotal: float | None = None
    tax: float | None = None
    total: float | None = None
    line_items: list[LineItem] = Field(default_factory=list)


EXTRACT_PROMPT = """Extract the invoice below into JSON with exactly these keys:
vendor, invoice_number, invoice_date (YYYY-MM-DD), currency (ISO code), subtotal, tax, total,
line_items (list of {description, quantity, unit_price, amount}).
Numbers must be plain numbers without currency symbols or thousands separators. Use null when a value is missing.
Reply with the JSON object only.

INVOICE TEXT:
"""


class ExtractionError(Exception):
    pass


def extract_text(filename: str, data: bytes) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix == ".pdf":
        from pypdf import PdfReader

        try:
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                raise ExtractionError("The PDF is password-protected; upload an unlocked copy")
            text = "\n".join(page.extract_text() or "" for page in reader.pages)
        except ExtractionError:
            raise
        except Exception as exc:  # pypdf raises many types for damaged files
            raise ExtractionError(f"Could not read the PDF (damaged or not a PDF): {type(exc).__name__}") from exc
    elif suffix in (".txt", ".md", ".csv"):
        text = data.decode("utf-8", errors="replace")
    else:
        raise ExtractionError("Supported files: .pdf, .txt, .md, .csv")
    if not text.strip():
        raise ExtractionError("No text found in the document (scanned PDFs need OCR first)")
    return text


def check_invoice(inv: Invoice) -> list[str]:
    """Arithmetic and completeness checks, the part LLMs most often get wrong."""
    warnings = []
    for field_name in ("vendor", "invoice_number", "invoice_date", "total"):
        if getattr(inv, field_name) in (None, ""):
            warnings.append(f"missing {field_name}")
    for item in inv.line_items:
        if item.unit_price is not None and item.amount is not None:
            if abs(item.quantity * item.unit_price - item.amount) > 0.01 * max(1, abs(item.amount)):
                warnings.append(f"line '{item.description}': quantity x unit price != amount")
    amounts = [i.amount for i in inv.line_items if i.amount is not None]
    if inv.subtotal is not None and amounts and abs(sum(amounts) - inv.subtotal) > 0.01 * max(1, inv.subtotal):
        warnings.append(f"line items sum {sum(amounts):.2f} != subtotal {inv.subtotal:.2f}")
    if None not in (inv.subtotal, inv.tax, inv.total):
        if abs(inv.subtotal + inv.tax - inv.total) > 0.01 * max(1, inv.total):
            warnings.append(f"subtotal + tax {inv.subtotal + inv.tax:.2f} != total {inv.total:.2f}")
    return warnings


def process_document(llm: LLM, db_path: Path, filename: str, data: bytes) -> dict[str, Any]:
    text = extract_text(filename, data)
    reply = llm.chat([{"role": "user", "content": EXTRACT_PROMPT + text[:12000]}])
    try:
        inv = Invoice.model_validate(parse_json(reply.content))
    except (ValueError, ValidationError) as exc:
        raise ExtractionError(f"Model output was not a valid invoice: {exc}") from exc
    warnings = check_invoice(inv)
    with connect(db_path) as conn:
        dup = conn.execute(
            "SELECT id FROM invoices WHERE invoice_number = ? AND vendor = ?", (inv.invoice_number, inv.vendor)
        ).fetchone()
        if dup and inv.invoice_number:
            warnings.append(f"possible duplicate of invoice record #{dup['id']}")
        cur = conn.execute(
            "INSERT INTO invoices (vendor, invoice_number, invoice_date, currency, subtotal, tax, total, "
            "line_items_json, warnings_json, source_file) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (inv.vendor, inv.invoice_number, inv.invoice_date, inv.currency, inv.subtotal, inv.tax, inv.total,
             json.dumps([i.model_dump() for i in inv.line_items], ensure_ascii=False),
             json.dumps(warnings, ensure_ascii=False), filename),
        )
    return {"id": cur.lastrowid, **inv.model_dump(), "warnings": warnings, "source_file": filename}
