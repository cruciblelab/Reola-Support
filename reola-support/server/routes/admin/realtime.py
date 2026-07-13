"""Admin real-time endpoints.

NOTE: The agent WebSocket handler is NOT in this file.
Real handler: server/routes/chat.py → @router.websocket("/ws/agent/{token}")
The admin panel (app.core.js line 185) connects directly to /ws/agent/{token}.

A second, non-functional agent_ws at /api/admin/ws/{token} previously lived
here. The admin panel never connected to that URL, so it never ran in
production. Unlike the chat.py version, it also lacked the
broadcast_to_visitors logic for agent online/offline events. Removed to
prevent confusion.

Future admin-specific real-time endpoints (SSE, push notifications, etc.)
can be added here.
"""
