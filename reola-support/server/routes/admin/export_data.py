"""Conversation CSV/XLSX export."""
from __future__ import annotations
import csv
import io
from datetime import timedelta
from fastapi import Depends, HTTPException
from fastapi.responses import StreamingResponse

try:
    import openpyxl
    _HAS_OPENPYXL = True
except ImportError:
    _HAS_OPENPYXL = False

from ...clock import utcnow
from ...database import Agent, Conversation, Message
from ...auth import require_permission
from ._base import router, _csv_safe


_MAX_EXPORT_DAYS = 3650  # 10 years — generous but keeps datetime/CSV size bounded


@router.get("/conversations/export")
def export_all_conversations(
    days: int = 30,
    agent: Agent = Depends(require_permission("export_data")),
):
    days = max(1, min(days, _MAX_EXPORT_DAYS))
    cutoff = utcnow() - timedelta(days=days)
    convs = Conversation.select().where(Conversation.created_at >= cutoff).order_by(Conversation.created_at.desc())
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["conv_id", "visitor_name", "visitor_email", "status", "page_url", "created_at", "closed_at", "sender_type", "sender_name", "content", "created_at_msg"])
    for conv in convs:
        msgs = list(Message.select().where(Message.conversation == conv).order_by(Message.created_at))
        if not msgs:
            writer.writerow([conv.id, _csv_safe(conv.visitor_name), _csv_safe(conv.visitor_email), conv.status, _csv_safe(conv.page_url), conv.created_at.isoformat(), conv.closed_at.isoformat() if conv.closed_at else "", "", "", "", ""])
        for msg in msgs:
            writer.writerow([conv.id, _csv_safe(conv.visitor_name), _csv_safe(conv.visitor_email), conv.status, _csv_safe(conv.page_url), conv.created_at.isoformat(), conv.closed_at.isoformat() if conv.closed_at else "", msg.sender_type, _csv_safe(msg.sender_name), _csv_safe(msg.content), msg.created_at.isoformat()])
    output.seek(0)
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=conversations_{days}days.csv"}
    )


@router.get("/conversations/export-xlsx")
def export_xlsx(days: int = 30, agent: Agent = Depends(require_permission("export_data"))):
    if not _HAS_OPENPYXL:
        raise HTTPException(501, "openpyxl is not installed — use CSV export instead")
    days = max(1, min(days, _MAX_EXPORT_DAYS))
    cutoff = utcnow() - timedelta(days=days)
    convs = Conversation.select().where(Conversation.created_at >= cutoff).order_by(Conversation.created_at.desc())
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Conversations"
    headers = ["ID", "Visitor", "Email", "Status", "Priority", "IP", "Country", "City", "Language", "Page", "Created At", "Closed At", "Sender", "Message Content", "Message Time"]
    ws.append(headers)
    for conv in convs:
        msgs = list(Message.select().where(Message.conversation == conv).order_by(Message.created_at))
        if not msgs:
            ws.append([
                conv.id, _csv_safe(conv.visitor_name), _csv_safe(conv.visitor_email), conv.status,
                getattr(conv, "priority", "normal"),
                getattr(conv, "ip_address", ""), _csv_safe(getattr(conv, "country", "")),
                _csv_safe(getattr(conv, "city", "")), getattr(conv, "language", ""),
                _csv_safe(conv.page_url), conv.created_at.isoformat(),
                conv.closed_at.isoformat() if conv.closed_at else "", "", "", ""
            ])
        for msg in msgs:
            ws.append([
                conv.id, _csv_safe(conv.visitor_name), _csv_safe(conv.visitor_email), conv.status,
                getattr(conv, "priority", "normal"),
                getattr(conv, "ip_address", ""), _csv_safe(getattr(conv, "country", "")),
                _csv_safe(getattr(conv, "city", "")), getattr(conv, "language", ""),
                _csv_safe(conv.page_url), conv.created_at.isoformat(),
                conv.closed_at.isoformat() if conv.closed_at else "",
                _csv_safe(msg.sender_name), _csv_safe(msg.content), msg.created_at.isoformat()
            ])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=conversations_{days}days.xlsx"}
    )
