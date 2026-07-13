Subscribe an external system to support events — post a message to Slack, Discord, or Telegram, or send raw JSON to your own endpoint, whenever something happens here.

## Creating a webhook

Pick a type — `slack`, `discord`, `telegram`, or `generic` — give it a target URL (for Telegram, also a chat ID), and choose which events it should receive. By default a new webhook is subscribed to `new_conversation`, `new_message`, and `offline_message`.

## Events

- `new_conversation` — a conversation is created, from any channel.
- `new_message` — a new message arrives on an existing conversation.
- `offline_message` — a visitor leaves a message while no agent is online.
- `sla_breach` — a conversation misses its first-response or resolution SLA target.
- `conversation_closed` — a conversation is closed, manually (single or bulk) or via the public API.
- `agent_assigned` — a conversation is assigned to an agent, manually or by an Automation Rule's assign action.
- `rating_submitted` — a visitor submits a post-chat rating.
- `automation_rule` — sent only to one specific webhook you've wired directly into an Automation Rule's "send webhook" action, regardless of that webhook's own subscribed-events list.

Use the **Test webhook** button to send a one-off `test` event to a webhook regardless of its subscribed list — a quick way to confirm the URL and formatting are right before relying on it live.

## Payload format

Slack, Discord, and Telegram destinations get a human-readable formatted message; visitor-controlled text (a chat message, a visitor name) is escaped before it's included so a visitor can't use it to trigger a mass-ping or break your formatting. A `generic` webhook receives raw JSON:

```
{ "event": "new_message", "data": { ... }, "timestamp": "2026-01-01T12:00:00+00:00" }
```

## Verifying delivery (signing secret)

Set a **signing secret** on a webhook (Set Secret / Change Secret button) to have every outgoing POST — Slack/Discord/Telegram formatted messages included — carry an `X-Webhook-Signature: sha256=<hex>` header: an HMAC-SHA256 of the exact raw request body, keyed with your secret. On your receiving end, recompute the same HMAC over the raw bytes you received and compare with a constant-time check (e.g. Python's `hmac.compare_digest`); a mismatch means the request didn't genuinely come from this instance (or was tampered with in transit). Leaving the secret blank sends the request unsigned, exactly as before this existed.

## What to know before relying on this

- **Delivery is best-effort, not guaranteed.** Each event is sent once; if the request fails for any reason, it is logged and not retried. Build your receiving endpoint to tolerate an occasional missed delivery rather than assuming every event always arrives.
- **Signing is opt-in.** Without a secret configured, there is no signature header — don't treat an unsigned payload as authenticated; validate by source IP or treat it as informational instead.
- Every webhook target is checked at send time to make sure it doesn't resolve to your own internal network, so a webhook URL can't be used to reach internal-only services.
