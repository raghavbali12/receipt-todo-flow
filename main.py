"""Receipt To-Do Flow: prints one to-do ticket per request on the DFR0503 thermal printer."""
import json
import logging
import os
import textwrap
import threading
from datetime import datetime
from pathlib import Path
from typing import Literal

from escpos.printer import Usb
from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field, field_validator

VENDOR_ID = int(os.getenv("PRINTER_VENDOR_ID", "0x0525"), 16)
PRODUCT_ID = int(os.getenv("PRINTER_PRODUCT_ID", "0xA4A7"), 16)
IN_EP = int(os.getenv("PRINTER_IN_EP", "0x81"), 16)
OUT_EP = int(os.getenv("PRINTER_OUT_EP", "0x02"), 16)
TICKET_PREFIX = os.getenv("TICKET_PREFIX", "RB")
MASTHEAD = os.getenv("TICKET_MASTHEAD", "TO-DO TICKET")
COUNTER_FILE = Path(os.getenv("TICKET_COUNTER_FILE", Path(__file__).parent / "ticket_counter.json"))
LOG_FILE = Path(os.getenv("TICKET_LOG_FILE", Path(__file__).parent / "ticket_log.jsonl"))
WIDTH = 32  # characters per line at the normal font on 48 mm of paper

log = logging.getLogger("uvicorn.error")
app = FastAPI(title="Receipt To-Do Flow")
_lock = threading.Lock()  # one job at a time; also guards the ticket counter


class Ticket(BaseModel):
    title: str = Field(..., min_length=1, max_length=100)
    details: str | None = Field(default=None, max_length=600)
    ticket: str | None = Field(default=None, max_length=16, description="Override the auto number, e.g. RB-99")
    priority: Literal["low", "medium", "high"]
    effort: Literal["XS", "S", "M", "L", "XL"] | None = None

    @field_validator("priority", mode="before")
    @classmethod
    def _lowercase_priority(cls, v):
        return v.lower() if isinstance(v, str) else v

    @field_validator("effort", mode="before")
    @classmethod
    def _uppercase_effort(cls, v):
        return v.upper() if isinstance(v, str) else v


def _peek_next() -> int:
    try:
        return json.loads(COUNTER_FILE.read_text())["last"] + 1
    except (FileNotFoundError, KeyError, ValueError):
        return 1


def _commit(n: int) -> None:
    tmp = COUNTER_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"last": n}))
    tmp.replace(COUNTER_FILE)  # atomic swap


def _append_log(t: Ticket, number: str, when: datetime) -> None:
    record = {
        "ticket": number,
        "printed_at": when.isoformat(timespec="seconds"),
        "title": t.title,
        "details": t.details,
        "priority": t.priority,
        "effort": t.effort,
    }
    with LOG_FILE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def _read_log() -> list[dict]:
    try:
        lines = LOG_FILE.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    records = []
    for line in lines:
        try:
            records.append(json.loads(line))
        except ValueError:
            continue  # skip a damaged line rather than failing the whole read
    return records


def _normalize_number(value: str) -> str:
    value = value.strip().upper()
    return f"{TICKET_PREFIX}-{value}" if value.isdigit() else value


def _wrap(text: str) -> str:
    # keep the user's own line breaks, wrap each line to the paper width
    lines = []
    for raw in text.splitlines() or [""]:
        lines.extend(textwrap.wrap(raw, WIDTH) or [""])
    return "\n".join(lines)


def _render(p: Usb, t: Ticket, number: str, when: datetime) -> None:
    rule = "=" * WIDTH
    thin = "-" * WIDTH

    # Masthead
    p.set(align="center", bold=True, normal_textsize=True)
    p.text(rule + "\n")
    p.set(align="center", bold=True, double_height=True, double_width=True)
    p.text(MASTHEAD[:16] + "\n")
    p.set(align="center", bold=True, normal_textsize=True)
    p.text(rule + "\n")

    # Ticket number
    p.set(align="center", bold=True, double_height=True, double_width=True)
    p.text(f"#{number}\n")
    p.set(align="center", bold=True, normal_textsize=True)
    p.text(f"PRIORITY: {t.priority.upper()}\n")
    if t.effort:
        p.text(f"EFFORT: {t.effort}\n")
    p.set(align="left", bold=False, normal_textsize=True)
    p.text(thin + "\n")

    # Task + details
    p.set(align="left", bold=True, double_height=True, normal_textsize=False)
    p.text(_wrap(t.title) + "\n")
    p.set(align="left", bold=False, normal_textsize=True)
    if t.details:
        p.text("\n" + _wrap(t.details) + "\n")

    # Printed date/time
    p.text("\n" + thin + "\n")
    p.set(align="center")
    p.text("PRINTED " + when.strftime("%a %b %d  %I:%M %p") + "\n")
    p.text(rule + "\n")
    p.ln(4)  # feed past the tear bar (no cutter on this model)


@app.get("/health")
def health():
    return {"status": "ok", "next_ticket": f"{TICKET_PREFIX}-{_peek_next()}"}


@app.post("/print")
def print_ticket(t: Ticket):
    with _lock:
        n = _peek_next()
        number = t.ticket or f"{TICKET_PREFIX}-{n}"
        when = datetime.now()
        try:
            p = Usb(VENDOR_ID, PRODUCT_ID, in_ep=IN_EP, out_ep=OUT_EP)
            try:
                _render(p, t, number, when)
            finally:
                p.close()
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"Printer error: {exc}")
        if not t.ticket:  # only consume a number when it was auto-assigned and the print succeeded
            _commit(n)
        try:
            _append_log(t, number, when)
        except OSError:
            # the ticket is already printed, so don't report a failure
            log.exception("Could not record ticket %s in %s", number, LOG_FILE)
    return {"printed": True, "ticket": number}


@app.get("/tickets")
def list_tickets(limit: int = Query(20, ge=1, le=500)):
    """Most recently printed tickets first."""
    return _read_log()[::-1][:limit]


@app.get("/tickets/{number}")
def get_ticket(number: str):
    """Look up a ticket by number, e.g. RB-12 or just 12. If a number was
    reused through the `ticket` override, every print is returned, newest first."""
    wanted = _normalize_number(number)
    matches = [r for r in _read_log() if str(r.get("ticket", "")).upper() == wanted]
    if not matches:
        raise HTTPException(status_code=404, detail=f"No record of ticket {wanted}")
    return matches[::-1]
