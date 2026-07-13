"""
Encryption key rotation for data at rest.

Re-encrypts every encrypted field (visitor names/emails, message bodies,
notes, ratings) from an old data key to a new one, in place. After a clean
run, point DATA_ENCRYPTION_KEY at the new secret and restart; keep the old
secret in DATA_ENCRYPTION_KEYS_OLD until you've confirmed everything reads,
then drop it.

Idempotent and resumable: a value already readable under the new key is left
untouched, so an interrupted run can simply be re-run. Driven from the
operator console (`python -m server.console rotate-key`) or directly:

    DATA_ENCRYPTION_KEY_OLD=... DATA_ENCRYPTION_KEY_NEW=... \
        python -m server.key_rotation
"""
from __future__ import annotations
import json
import os
import sys
from pathlib import Path

from cryptography.fernet import InvalidToken

from .crypto import derive_fernet, _PREFIX
from .database import database

# (table, primary_key_column, [encrypted_columns]) — must match the set of
# EncryptedCharField / EncryptedTextField columns in database.py.
ENCRYPTED_COLUMNS = [
    ("conversations",            "id", ["visitor_name", "visitor_email", "discord_webhook_token"]),
    ("messages",                 "id", ["content"]),
    ("notes",                    "id", ["content"]),
    ("offline_messages",         "id", ["visitor_name", "visitor_email", "message"]),
    ("ratings",                  "id", ["comment"]),
    ("agents",                   "id", ["totp_secret"]),
    ("contacts",                 "id", ["name", "email", "phone", "notes"]),
    ("email_settings",           "id", ["smtp_password"]),
    ("deleted_visitor_archives", "id", ["payload_json"]),
    ("cookie_consent_logs",      "id", ["choices_json"]),
    ("webhook_configs",          "id", ["secret"]),
]

# The generic `settings` table (key/value, no row id worth tracking) holds
# mostly plaintext config alongside a handful of channel credentials that are
# encrypted in place via crypto.encrypt/decrypt directly (see
# telegram_channel.py, channels/whatsapp.py) rather than through an
# EncryptedCharField — so it can't share the row-scan loop above, which keys
# off a numeric primary key. Re-encrypted by `key`, not by id.
ENCRYPTED_SETTING_KEYS = [
    "telegram_bot_token",
    "telegram_webhook_secret",
    "whatsapp_access_token",
    "whatsapp_app_secret",
    "whatsapp_verify_token",
    "messenger_page_access_token",
    "messenger_app_secret",
    "messenger_verify_token",
    "instagram_access_token",
    "instagram_app_secret",
    "instagram_verify_token",
    "line_channel_access_token",
    "line_channel_secret",
    "email_channel_password",
    "discord_bot_token",
    "webpush_vapid_private_key",
]

# Setting rows whose value is a JSON blob with encrypted fields INSIDE it
# rather than the whole value being one ciphertext. Each entry maps the
# settings key to the blob fields that carry "enc:v1:" values (must match
# the owning module's _ENCRYPTED_FIELDS — see external_auth.py).
ENCRYPTED_SETTING_BLOBS = {
    "external_auth_config": ("hmac_secret", "simple_hash_secret", "webhook_headers_json"),
}


def _reencrypt_value(value, old_f, new_f) -> str | None:
    """Return the new-key ciphertext for one stored value, or None if it needs
    no change (empty, plaintext, or already readable under the new key)."""
    if value in (None, ""):
        return None
    if not isinstance(value, str) or not value.startswith(_PREFIX):
        return None  # legacy plaintext — leave migrate_encrypt.py to handle it
    token = value[len(_PREFIX):].encode("ascii")
    # Already under the new key? Then this row was done on a prior run.
    try:
        new_f.decrypt(token)
        return None
    except InvalidToken:
        pass
    plaintext = old_f.decrypt(token)  # raises InvalidToken if old key is wrong
    return _PREFIX + new_f.encrypt(plaintext).decode("ascii")


def rotate(old_secret: str, new_secret: str, *, dry_run: bool = False) -> dict:
    """Re-encrypt all encrypted columns from old_secret to new_secret.

    Returns {"reencrypted": int, "scanned": int, "errors": [..]}. Raises
    ValueError if the keys are missing or identical."""
    if not old_secret or not new_secret:
        raise ValueError("both old and new keys are required")
    if old_secret == new_secret:
        raise ValueError("old and new keys are identical — nothing to rotate")

    old_f = derive_fernet(old_secret)
    new_f = derive_fernet(new_secret)
    reencrypted = 0
    scanned = 0
    errors: list[str] = []

    database.connect(reuse_if_open=True)
    with database.atomic():
        for table, pk, columns in ENCRYPTED_COLUMNS:
            for col in columns:
                try:
                    rows = database.execute_sql(
                        f"SELECT {pk}, {col} FROM {table}"
                    ).fetchall()
                except Exception as e:
                    errors.append(f"{table}.{col}: {e}")
                    continue
                for row_id, value in rows:
                    scanned += 1
                    try:
                        new_value = _reencrypt_value(value, old_f, new_f)
                    except InvalidToken:
                        errors.append(f"{table}.{col}#{row_id}: old key cannot decrypt")
                        continue
                    if new_value is None:
                        continue
                    if not dry_run:
                        database.execute_sql(
                            f"UPDATE {table} SET {col} = ? WHERE {pk} = ?",
                            (new_value, row_id),
                        )
                    reencrypted += 1

        for key in ENCRYPTED_SETTING_KEYS:
            try:
                rows = database.execute_sql(
                    "SELECT value FROM settings WHERE key = ?", (key,)
                ).fetchall()
            except Exception as e:
                errors.append(f"settings.{key}: {e}")
                continue
            for (value,) in rows:
                scanned += 1
                try:
                    new_value = _reencrypt_value(value, old_f, new_f)
                except InvalidToken:
                    errors.append(f"settings.{key}: old key cannot decrypt")
                    continue
                if new_value is None:
                    continue
                if not dry_run:
                    database.execute_sql(
                        "UPDATE settings SET value = ? WHERE key = ?",
                        (new_value, key),
                    )
                reencrypted += 1

        for key, fields in ENCRYPTED_SETTING_BLOBS.items():
            try:
                rows = database.execute_sql(
                    "SELECT value FROM settings WHERE key = ?", (key,)
                ).fetchall()
            except Exception as e:
                errors.append(f"settings.{key}: {e}")
                continue
            for (value,) in rows:
                try:
                    blob = json.loads(value or "{}")
                    if not isinstance(blob, dict):
                        continue
                except Exception:
                    errors.append(f"settings.{key}: value is not valid JSON")
                    continue
                changed = False
                for field in fields:
                    scanned += 1
                    try:
                        new_field = _reencrypt_value(blob.get(field), old_f, new_f)
                    except InvalidToken:
                        errors.append(f"settings.{key}.{field}: old key cannot decrypt")
                        continue
                    if new_field is None:
                        continue
                    blob[field] = new_field
                    changed = True
                    reencrypted += 1
                if changed and not dry_run:
                    database.execute_sql(
                        "UPDATE settings SET value = ? WHERE key = ?",
                        (json.dumps(blob), key),
                    )
    return {"reencrypted": reencrypted, "scanned": scanned, "errors": errors}


def main() -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    old = os.environ.get("DATA_ENCRYPTION_KEY_OLD", "")
    new = os.environ.get("DATA_ENCRYPTION_KEY_NEW", "")
    dry = os.environ.get("DRY_RUN", "") not in ("", "0", "false", "False")
    if not old or not new:
        print("Set DATA_ENCRYPTION_KEY_OLD and DATA_ENCRYPTION_KEY_NEW.", file=sys.stderr)
        return 2
    result = rotate(old, new, dry_run=dry)
    label = "would re-encrypt" if dry else "re-encrypted"
    print(f"{label} {result['reencrypted']} of {result['scanned']} scanned value(s)")
    for err in result["errors"]:
        print(f"  ! {err}", file=sys.stderr)
    return 1 if result["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
