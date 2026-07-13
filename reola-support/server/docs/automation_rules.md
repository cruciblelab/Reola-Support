Automation Rules add conditional routing on top of the existing bot auto-reply matcher — they don't replace it. A rule is a trigger, an optional condition tree, and one or more actions.

## Triggers

- **New conversation** — evaluated the instant a conversation is created.
- **New message** — evaluated on every incoming message.
- **Time-based** — has no single triggering moment. A background check re-scans every open conversation on an interval, so a rule like "no reply in 30 minutes" fires once it becomes true, and is guaranteed to fire **at most once** per conversation even though the scan keeps checking.

## Conditions

Conditions combine with AND/OR into a tree; a rule with no conditions always matches. Available checks:

- `message_contains` — a substring match against the incoming message text.
- `department_equals`, `priority_equals`, `channel_equals`
- `is_new_conversation`
- `time_of_day_between` — a start/end time window, wraps correctly past midnight.
- `day_of_week_in` — a list of allowed weekdays.
- `time_since_last_message_minutes` — compares minutes since the last message against a threshold, using `>=`, `>`, `<=`, `<`, or `==`.

## Actions

- `auto_reply` — sends a canned reply. Only the first matched rule's auto-reply is used per message, and only if nothing else has already replied.
- `assign_agent`, `assign_team` — team assignment can also auto-pick an available agent within that team.
- `set_department`, `set_priority`, `escalate` (forces high priority), `add_tag`
- `set_sla_policy` — overrides which SLA policy applies to this specific conversation, on top of whatever the department/channel would normally match.
- `send_campaign_email` — emails the conversation's linked contact, but only if that address is both opted in and verified — the same consent chain manual campaign sends already require.
- `send_webhook` — fires one specific configured webhook, regardless of that webhook's own subscribed event list.

## Ordering

Rules run in priority order, highest first. A rule marked "stop further rules" halts evaluation of anything lower-priority the moment it matches — the stopping rule's own actions still run, only rules after it are skipped. Every rule that matches, whether or not its actions actually change anything, has its match count incremented — useful for spotting a rule that never fires and one that fires on every single message.
