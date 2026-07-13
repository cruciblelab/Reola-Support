"""Live-chat messaging channel adapters (Telegram, WhatsApp, ...).

Each adapter normalizes one third-party messaging API into the same shape
so routes/chat.py's inbound webhook handling and outbound send dispatch
need exactly one code path regardless of how many channels exist. See
base.py for the contract and registry.py for the channel_key -> instance
lookup every call site goes through.
"""
