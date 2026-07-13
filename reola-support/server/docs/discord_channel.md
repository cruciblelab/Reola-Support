Turn your own Discord server into a support channel. You install your own bot into your own server (one guild — this is not a multi-server bot), post a ticket panel with a button, and everything a member types in their private ticket channel lands here as a normal conversation. Your replies post back into Discord under your own name.

## Setup

1. Create an application at discord.com/developers/applications and add a **Bot** to it.
2. On the Bot page, enable **Message Content Intent**. This is the single most common setup mistake — without it, every message the bot receives arrives with empty content, and a valid bot token gives no indication anything is wrong. Discord doesn't reject the connection when this is off, it just silently strips message text.
3. Copy the bot token, Application ID, and Public Key (General Information page) into the Discord settings form here.
4. Set the Interactions Endpoint URL on the General Information page to `https://yourdomain.com/api/discord/interactions`. Save the form here first — Discord verifies your endpoint's signature handling the moment you save theirs.
5. Invite the bot to your server with permission to manage channels, manage webhooks, and send messages.

If messages start arriving blank, the settings page's setup callout turns red automatically — five consecutive empty messages with no attachments is treated as a strong signal the intent is off, and the flag clears itself the moment a real message arrives.

## How a ticket gets created

A member clicks the panel button. If they're blacklisted, they get a private refusal and nothing else happens. Otherwise a modal opens asking for name (required), email (optional), and the issue (optional). On submit:

- A private ticket channel is created, hidden from everyone except the member who opened it.
- A per-channel webhook is created for posting replies. Its avatar is set once, from your brand logo; the **display name** on each message is swapped per-send to match whichever agent is replying, so a member always sees a real name, not a generic bot label.
- The visitor's typed name/email fill in blank Contact fields only — they are never used to merge into an existing contact. A returning Discord member is always matched by their Discord user ID, not by anything they type.
- One open ticket per Discord member at a time — clicking the button again while a ticket is already open reuses it instead of creating a duplicate.

## Slash commands

- `/link code:XXXX-XXXX` — links your Discord account to your agent account here. Get the code from your Profile page ("Link Discord Account"); it expires after 10 minutes and is single-use.
- `/whoami` — shows which panel account (if any) your Discord account is linked to.
- `/ticket-close` — closes the ticket in the current channel. Must be run inside a ticket channel by a linked, active agent.
- `/ticket-assign agent:username` — assigns the current ticket to the named agent, or to yourself if you omit the name.
- `/blacklist add user:@member reason:...` — blocks a Discord member from opening tickets. Requires the `manage_blacklist` permission. If they have an open ticket, it's closed automatically with a note left in-channel.
- `/blacklist remove user:@member` — unblocks them.
- `/blacklist list` — shows the 15 most recently blocked members.

Every command except `/link` requires your Discord account already be linked to an active agent account — the bot proves who's calling by cryptographically verifying every interaction Discord sends, then checks that account's permissions the same way the admin panel would.

## Transcripts

Every time a ticket closes — from the panel, from `/ticket-close`, or from an auto-close via `/blacklist add` — a plain-text transcript is saved: visitor name, channel, every message with timestamp and sender, and attachment markers. Find the last 50 under **Ticket Transcripts** on this page; each is downloadable as a `.txt` file. A ticket that's reopened and closed again produces a second transcript rather than overwriting the first — it's a history, not a snapshot.
