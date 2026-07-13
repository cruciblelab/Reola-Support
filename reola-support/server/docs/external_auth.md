By default, a visitor's identity is whatever they type into the chat widget — a self-reported name and email, same as any support widget. The External Auth Bridge lets you replace that with real, cryptographically verified identity from your own login system. When it's disabled (the default), nothing about visitor identity changes at all.

## The five modes

Pick whichever matches how your own backend already issues identity:

1. **Shared Secret (HMAC)** — you sign a JWT with a secret both sides know, using HS256, HS384, or HS512. Simplest to set up if your backend can sign a token server-side.
2. **Static Public Key** — you sign with your own private key; paste the matching public key here (RS256 or ES256). Nothing secret is ever stored on this side.
3. **JWKS URL** — points at your identity provider's live key endpoint (RS256 or ES256), so key rotation on your side never breaks verification here. This is the mode to use for Auth0, Clerk, Okta, Keycloak, Firebase, Cognito, or any standard OIDC-style provider, without needing a dedicated integration for each one.
4. **Simple HMAC User Hash** — the Intercom/Crisp-style approach: a single `HMAC-SHA256(secret, user_id)` value, no JWT library required on your end at all.
5. **Webhook / Token Introspection** — instead of verifying a token locally, this instance calls a URL you provide with the token and trusts whatever valid/invalid answer comes back. Useful if your session tokens are opaque and only your own backend can check them.

## What gets verified

Every mode ultimately resolves to a user ID, name, and email, using field names you configure to match whatever your tokens actually call them (defaults: `sub`, `name`, `email`). The Simple Hash mode is the exception — since there's no token to read claims from, you pass user_id/name/email directly alongside the hash.

## Secrets

Shared secrets, hash secrets, and any extra webhook headers you configure are encrypted at rest. A pasted public key is not encrypted — it's public key material by definition, safe to store in the clear.

## Testing your setup

Use the **Test Token** tool on this page before relying on it live: paste a real token from your system and see exactly what it resolves to, or exactly why it's rejected. Live chat sessions never see that rejection detail — a bad or missing token there silently falls back to the visitor typing their own name, so a misconfigured bridge degrades gracefully instead of breaking chat.
