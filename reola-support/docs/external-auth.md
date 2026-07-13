# External Auth Bridge (BETA)

Lets you plug visitor identity (name/email) from **your own** existing login
system into the chat widget, instead of relying on what the visitor types
into the widget's contact form.

**Default-off.** Until an admin enables this in **Admin → External Auth**,
nothing changes — visitors identify themselves the same way they always
have. Turning it on only affects visitors for whom your page actually calls
the widget API below; everyone else still falls back to self-reported
name/email.

## How it works

1. Your backend issues a short-lived credential (a signed JWT, or an
   HMAC hash, depending on the mode you pick) that proves who the visitor
   is, the same way you'd prove it to any other embedded third-party widget.
2. Your page passes that credential to the widget via a small JS API.
3. The widget sends it to Reola Support's server on the first chat message.
4. The server verifies it server-side using the mode/secret you configured
   in the admin panel, and uses the verified `name`/`email` instead of
   whatever the visitor typed.
5. If verification fails for any reason (expired, malformed, wrong secret,
   nothing supplied) the chat **does not break** — it silently falls back to
   self-reported identity.

## Widget JS API

Call this **before** the visitor sends their first message — typically right
after the widget script tag, once your page knows who's logged in:

```html
<script src="https://chat.yoursite.com/widget.js"></script>
<script>
  // Option A: you already have a JWT (modes: hmac_secret, public_key, jwks_url, webhook)
  window.ReolaSupport.setAuthToken("eyJhbGciOiJIUzI1NiIs...");

  // Option B: simple hash mode (no JWT library needed)
  window.ReolaSupport.setAuthPayload({
    user_id: "12345",
    name: "Ada Lovelace",
    email: "ada@example.com",
    hash: "f3a1...",   // see "Mode 4" below for how to compute this
  });
</script>
```

If your page can render the credential server-side before the widget script
even loads, you can also set `window.REOLA_SUPPORT_AUTH` (same shape as
`setAuthPayload`'s argument, or `{token: "..."}`) as a plain global **before**
`widget.js` loads — it's read once at init.

Neither call does anything unless an admin has enabled and configured a mode
in **Admin → External Auth**.

## Picking a mode

| Mode | Use when | What you send |
|---|---|---|
| **Shared Secret (HMAC)** | You can sign a JWT server-side with a secret only you and Reola Support know. | `{token}` — a JWT signed HS256/384/512 |
| **Public Key** | You already sign JWTs with your own private key (RS256/ES256) and don't rotate it often. | `{token}` — a JWT, verified against the public key you paste into the admin panel |
| **JWKS URL** | You use Auth0, Clerk, Okta, Keycloak, Firebase, Cognito, or any OIDC provider's own ID tokens (including Google/Apple social login). | `{token}` — your provider's ID token, verified live against your provider's `/.well-known/jwks.json` |
| **Simple Hash** | You don't want to touch a JWT library at all. | `{user_id, name, email, hash}` — `hash = HMAC-SHA256(secret, user_id)` |
| **Webhook** | Your auth is session/cookie-based with no JWT — you'd rather Reola Support ask your backend "is this valid?" | `{token}` — any opaque string your backend understands (a session id, etc.) |

### Mode 1 — Shared Secret (HMAC)

Sign a short-lived JWT server-side, in whatever language your backend uses.
The `sub` claim becomes the visitor's stable identity key; map other claims
to name/email in the admin panel if your claim names differ.

```python
# Python (PyJWT)
import jwt, time
token = jwt.encode(
    {"sub": str(user.id), "name": user.name, "email": user.email,
     "exp": int(time.time()) + 300},
    "YOUR_SHARED_SECRET", algorithm="HS256",
)
```

```js
// Node (jsonwebtoken)
const jwt = require("jsonwebtoken");
const token = jwt.sign(
  { sub: String(user.id), name: user.name, email: user.email },
  "YOUR_SHARED_SECRET",
  { algorithm: "HS256", expiresIn: "5m" }
);
```

Paste the same secret into **Admin → External Auth → Shared Secret (HMAC)**.

### Mode 2 — Public Key

Same idea as Mode 1, but you sign with your own private key (RS256/ES256)
and only ever give Reola Support the **public** half. Paste the PEM-encoded
public key into the admin panel; nothing you configure there can be used to
forge a token.

### Mode 3 — JWKS URL

Point the admin panel at your identity provider's JWKS endpoint (e.g.
`https://YOUR_DOMAIN.auth0.com/.well-known/jwks.json`,
`https://YOUR_PROJECT.clerk.accounts.dev/.well-known/jwks.json`). Pass the ID
token your provider already issues straight through to
`setAuthToken()` — no extra signing step on your side. Key rotation on your
provider's end is handled automatically.

### Mode 4 — Simple Hash

No JWT library needed at all — this mirrors how Intercom/Crisp-style
identity verification works:

```python
import hmac, hashlib
visitor_hash = hmac.new(
    b"YOUR_SHARED_SECRET", str(user.id).encode(), hashlib.sha256
).hexdigest()
```

```js
const crypto = require("crypto");
const visitorHash = crypto
  .createHmac("sha256", "YOUR_SHARED_SECRET")
  .update(String(user.id))
  .digest("hex");
```

Then on the page:

```js
window.ReolaSupport.setAuthPayload({
  user_id: String(user.id), name: user.name, email: user.email,
  hash: visitorHash,
});
```

### Mode 5 — Webhook

Give the admin panel a URL on your own backend, e.g.
`https://api.yoursite.com/internal/verify-chat-session`. Reola Support POSTs
`{"token": "<whatever you passed to setAuthToken>"}` to it and expects:

```json
{"valid": true, "sub": "12345", "name": "Ada Lovelace", "email": "ada@example.com"}
```

or `{"valid": false, "reason": "session expired"}`. The URL must resolve to
a public address (loopback/private/link-local addresses are rejected) and
respond within 8 seconds. Add a static API key as an extra header in
**Webhook Headers (JSON)** if you want to confirm the call really came from
Reola Support.

## Testing your setup

**Admin → External Auth → Test Token** runs a sample token/payload through
the exact same verification code path your live visitors hit, using your
currently-saved config, and shows the decoded `user_id`/`name`/`email` or
the specific error. This is a one-shot static check against the saved
config — it does not exercise your live page's JS integration, so still
test end-to-end in a browser once both sides are wired up.

## Security notes

- Keep tokens short-lived (a few minutes) — they're sent over the same
  WebSocket connection as chat messages, not stored long-term.
- Never put your shared secret or private key in client-side JS. Signing
  always happens on your backend; the browser only ever sees the resulting
  token/hash.
- Disabling External Auth (or never configuring it) leaves the widget's
  original self-reported name/email behavior completely unchanged.
