Issue keys for third-party integrations to call the public REST API directly, without going through the admin panel at all.

## Creating a key

Give the key a name and at least one scope — `read` or `write`. The full secret is shown exactly once, right in the creation response; after that, only a short prefix is ever shown again, enough to tell keys apart in a list but not enough to reconstruct the secret. If you lose it, revoke the key and create a new one — there's no way to retrieve a lost secret.

Keys can be disabled without deleting them, which is useful for temporarily pausing an integration without losing its configuration.

## Authenticating requests

Send the key in either of these forms:

```
Authorization: Bearer stk_yourkeyhere
```

or

```
X-API-Key: stk_yourkeyhere
```

A missing key returns 401; an invalid or disabled key also returns 401. Requests are rate-limited per key, not per IP, so one integration hitting its limit never affects another.

## What a key can do

- `read` scope: list and fetch conversations, look up or list contacts.
- `write` scope: send a message into a conversation as an agent reply, close a conversation, create or reuse a conversation for a visitor, update a conversation's priority/department/team/assignment/tags, create a contact, or merge two contacts.

Every request is checked against your current license, not just at the moment the key was created — if your plan no longer includes API access, existing keys stop working immediately rather than continuing to work until manually revoked.

The response shapes on this API are intentionally minimal and stable — they won't suddenly include new internal fields just because the admin panel's own UI grows new ones, so integrations built against it don't need to track internal changes.
