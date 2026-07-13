"""
Tests for the encryption key-ring (server/crypto.py) and key rotation
(server/key_rotation.py).
"""
import pytest


@pytest.fixture(autouse=True)
def _db():
    from server import database as db
    db.init_db()
    yield
    from server import database as db
    db.Message.delete().execute()
    db.Conversation.delete().execute()
    db.Contact.delete().execute()
    db.EmailSettings.delete().execute()
    db.DeletedVisitorArchive.delete().execute()
    db.CookieConsentLog.delete().execute()


def _reset_crypto_caches():
    from server import crypto
    crypto._fernet.cache_clear()
    crypto._decrypt_ring.cache_clear()


def _conv_with_raw_name(enc_value, suffix="a"):
    """Create a conversation via the ORM (so NOT-NULL defaults are filled),
    then overwrite visitor_name with exact ciphertext via raw SQL — bypassing
    the EncryptedCharField so the stored bytes are exactly what we want."""
    from server import database as db
    c = db.Conversation.create(visitor_id="v4_" + suffix * 32,
                               visitor_name="placeholder", status="open")
    db.database.execute_sql("UPDATE conversations SET visitor_name=? WHERE id=?",
                            (enc_value, c.id))
    return c


def test_decrypt_ring_reads_value_encrypted_under_retired_key(monkeypatch):
    from server import crypto
    # Encrypt a value under key "old".
    monkeypatch.setenv("DATA_ENCRYPTION_KEY", "old-key")
    monkeypatch.delenv("DATA_ENCRYPTION_KEYS_OLD", raising=False)
    _reset_crypto_caches()
    token = crypto.encrypt("classified")
    assert token.startswith("enc:v1:")

    # Now the primary key is "new", but "old" is retired into the ring.
    monkeypatch.setenv("DATA_ENCRYPTION_KEY", "new-key")
    monkeypatch.setenv("DATA_ENCRYPTION_KEYS_OLD", "old-key")
    _reset_crypto_caches()
    assert crypto.decrypt(token) == "classified"
    _reset_crypto_caches()


def test_decrypt_returns_raw_when_no_key_matches(monkeypatch):
    from server import crypto
    monkeypatch.setenv("DATA_ENCRYPTION_KEY", "k1")
    monkeypatch.delenv("DATA_ENCRYPTION_KEYS_OLD", raising=False)
    _reset_crypto_caches()
    token = crypto.encrypt("secret")
    monkeypatch.setenv("DATA_ENCRYPTION_KEY", "totally-different")
    monkeypatch.delenv("DATA_ENCRYPTION_KEYS_OLD", raising=False)
    _reset_crypto_caches()
    # Undecryptable — returns the raw stored value rather than raising.
    assert crypto.decrypt(token) == token
    _reset_crypto_caches()


def test_rotate_reencrypts_values():
    from server import database as db, key_rotation
    from server.crypto import derive_fernet, _PREFIX
    # Store a value encrypted under the OLD key directly.
    enc = _PREFIX + derive_fernet("old-secret").encrypt(b"Ada").decode("ascii")
    _conv_with_raw_name(enc, "a")
    result = key_rotation.rotate("old-secret", "new-secret")
    assert result["reencrypted"] == 1
    assert result["errors"] == []
    # Stored value is now decryptable under the NEW key.
    raw = db.database.execute_sql("SELECT visitor_name FROM conversations").fetchone()[0]
    new_f = derive_fernet("new-secret")
    assert new_f.decrypt(raw[len(_PREFIX):].encode("ascii")) == b"Ada"


def test_rotate_is_idempotent():
    from server import key_rotation
    from server.crypto import derive_fernet, _PREFIX
    enc = _PREFIX + derive_fernet("old-secret").encrypt(b"Grace").decode("ascii")
    _conv_with_raw_name(enc, "b")
    key_rotation.rotate("old-secret", "new-secret")
    second = key_rotation.rotate("old-secret", "new-secret")
    assert second["reencrypted"] == 0  # already under the new key


def test_rotate_rejects_identical_keys():
    from server import key_rotation
    with pytest.raises(ValueError):
        key_rotation.rotate("same", "same")


def test_rotate_requires_both_keys():
    from server import key_rotation
    with pytest.raises(ValueError):
        key_rotation.rotate("", "new")


def test_rotate_reports_error_for_undecryptable_value():
    from server import key_rotation
    from server.crypto import derive_fernet, _PREFIX
    # Value encrypted under some THIRD key the rotation doesn't know.
    enc = _PREFIX + derive_fernet("mystery-key").encrypt(b"x").decode("ascii")
    _conv_with_raw_name(enc, "c")
    result = key_rotation.rotate("old-secret", "new-secret")
    assert result["reencrypted"] == 0
    assert any("cannot decrypt" in e for e in result["errors"])


def test_dry_run_changes_nothing():
    from server import database as db, key_rotation
    from server.crypto import derive_fernet, _PREFIX
    enc = _PREFIX + derive_fernet("old-secret").encrypt(b"Linus").decode("ascii")
    _conv_with_raw_name(enc, "d")
    result = key_rotation.rotate("old-secret", "new-secret", dry_run=True)
    assert result["reencrypted"] == 1  # would re-encrypt
    # ...but the stored bytes are untouched.
    raw = db.database.execute_sql("SELECT visitor_name FROM conversations").fetchone()[0]
    assert raw == enc


def test_rotate_reencrypts_external_auth_blob_fields():
    """The external_auth_config Setting row is a JSON blob whose secret
    fields are individually encrypted (see external_auth._ENCRYPTED_FIELDS)
    — rotation must re-encrypt those inner values, not the whole blob."""
    import json
    from server import database as db, key_rotation
    from server.clock import utcnow
    from server.crypto import derive_fernet, _PREFIX
    old_f = derive_fernet("old-secret")
    blob = {
        "enabled": True,
        "mode": "hmac_secret",
        "hmac_secret": _PREFIX + old_f.encrypt(b"shared-jwt-secret").decode("ascii"),
        "simple_hash_secret": "",  # empty stays empty
        "webhook_headers_json": _PREFIX + old_f.encrypt(b'{"X-Api-Key":"k"}').decode("ascii"),
    }
    db.Setting.insert(key="external_auth_config", value=json.dumps(blob),
                      updated_at=utcnow()).execute()
    try:
        result = key_rotation.rotate("old-secret", "new-secret")
        assert result["errors"] == []
        assert result["reencrypted"] == 2  # hmac_secret + webhook_headers_json
        raw = db.database.execute_sql(
            "SELECT value FROM settings WHERE key = ?", ("external_auth_config",)
        ).fetchone()[0]
        stored = json.loads(raw)
        new_f = derive_fernet("new-secret")
        assert new_f.decrypt(stored["hmac_secret"][len(_PREFIX):].encode("ascii")) == b"shared-jwt-secret"
        assert stored["simple_hash_secret"] == ""
        assert stored["enabled"] is True  # non-secret fields untouched
        # Idempotent second run.
        assert key_rotation.rotate("old-secret", "new-secret")["reencrypted"] == 0
    finally:
        db.Setting.delete().where(db.Setting.key == "external_auth_config").execute()


# ── Encrypted columns that were missing from ENCRYPTED_COLUMNS ─────────────
# (contacts, email_settings, deleted_visitor_archives, cookie_consent_logs) —
# without these, dropping a retired key after "rotation" permanently loses
# this data since it was never actually re-encrypted under the new key.

def test_rotate_reencrypts_contact_pii_fields():
    from server import database as db, key_rotation
    from server.crypto import derive_fernet, _PREFIX
    old_f = derive_fernet("old-secret")
    c = db.Contact.create(name="placeholder", email="placeholder", phone="placeholder", notes="placeholder")
    enc_name = _PREFIX + old_f.encrypt(b"Ada Lovelace").decode("ascii")
    enc_email = _PREFIX + old_f.encrypt(b"ada@example.com").decode("ascii")
    enc_phone = _PREFIX + old_f.encrypt(b"+1-555-0100").decode("ascii")
    enc_notes = _PREFIX + old_f.encrypt(b"VIP customer").decode("ascii")
    db.database.execute_sql(
        "UPDATE contacts SET name=?, email=?, phone=?, notes=? WHERE id=?",
        (enc_name, enc_email, enc_phone, enc_notes, c.id),
    )
    result = key_rotation.rotate("old-secret", "new-secret")
    assert result["errors"] == []
    assert result["reencrypted"] == 4
    row = db.database.execute_sql(
        "SELECT name, email, phone, notes FROM contacts WHERE id=?", (c.id,)
    ).fetchone()
    new_f = derive_fernet("new-secret")
    assert new_f.decrypt(row[0][len(_PREFIX):].encode("ascii")) == b"Ada Lovelace"
    assert new_f.decrypt(row[1][len(_PREFIX):].encode("ascii")) == b"ada@example.com"
    assert new_f.decrypt(row[2][len(_PREFIX):].encode("ascii")) == b"+1-555-0100"
    assert new_f.decrypt(row[3][len(_PREFIX):].encode("ascii")) == b"VIP customer"


def test_rotate_reencrypts_email_settings_smtp_password():
    from server import database as db, key_rotation
    from server.crypto import derive_fernet, _PREFIX
    old_f = derive_fernet("old-secret")
    row = db.EmailSettings.create(smtp_host="smtp.example.com")
    enc = _PREFIX + old_f.encrypt(b"super-secret-password").decode("ascii")
    db.database.execute_sql("UPDATE email_settings SET smtp_password=? WHERE id=?", (enc, row.id))
    result = key_rotation.rotate("old-secret", "new-secret")
    assert result["errors"] == []
    assert result["reencrypted"] == 1
    raw = db.database.execute_sql(
        "SELECT smtp_password FROM email_settings WHERE id=?", (row.id,)
    ).fetchone()[0]
    new_f = derive_fernet("new-secret")
    assert new_f.decrypt(raw[len(_PREFIX):].encode("ascii")) == b"super-secret-password"


def test_rotate_reencrypts_deleted_visitor_archive_payload():
    from server import database as db, key_rotation
    from server.crypto import derive_fernet, _PREFIX
    old_f = derive_fernet("old-secret")
    row = db.DeletedVisitorArchive.create(visitor_id="v4_" + "e" * 32)
    enc = _PREFIX + old_f.encrypt(b'{"messages": ["hi"]}').decode("ascii")
    db.database.execute_sql(
        "UPDATE deleted_visitor_archives SET payload_json=? WHERE id=?", (enc, row.id)
    )
    result = key_rotation.rotate("old-secret", "new-secret")
    assert result["errors"] == []
    assert result["reencrypted"] == 1
    raw = db.database.execute_sql(
        "SELECT payload_json FROM deleted_visitor_archives WHERE id=?", (row.id,)
    ).fetchone()[0]
    new_f = derive_fernet("new-secret")
    assert new_f.decrypt(raw[len(_PREFIX):].encode("ascii")) == b'{"messages": ["hi"]}'


def test_rotate_reencrypts_cookie_consent_log_choices():
    from server import database as db, key_rotation
    from server.crypto import derive_fernet, _PREFIX
    old_f = derive_fernet("old-secret")
    row = db.CookieConsentLog.create(visitor_id="v4_" + "f" * 32)
    enc = _PREFIX + old_f.encrypt(b'{"analytics": true}').decode("ascii")
    db.database.execute_sql(
        "UPDATE cookie_consent_logs SET choices_json=? WHERE id=?", (enc, row.id)
    )
    result = key_rotation.rotate("old-secret", "new-secret")
    assert result["errors"] == []
    assert result["reencrypted"] == 1
    raw = db.database.execute_sql(
        "SELECT choices_json FROM cookie_consent_logs WHERE id=?", (row.id,)
    ).fetchone()[0]
    new_f = derive_fernet("new-secret")
    assert new_f.decrypt(raw[len(_PREFIX):].encode("ascii")) == b'{"analytics": true}'


def test_decrypt_logs_loudly_when_no_key_matches(monkeypatch, caplog):
    """crypto.decrypt() must still return the raw value (never crash a
    caller) but must now log the failure loudly instead of failing silently
    — this is what lets an operator notice a rotation misconfiguration
    instead of it masquerading as "invalid token" wherever the field is
    next read."""
    import logging
    from server import crypto
    monkeypatch.setenv("DATA_ENCRYPTION_KEY", "k1")
    monkeypatch.delenv("DATA_ENCRYPTION_KEYS_OLD", raising=False)
    _reset_crypto_caches()
    token = crypto.encrypt("secret")
    monkeypatch.setenv("DATA_ENCRYPTION_KEY", "totally-different")
    monkeypatch.delenv("DATA_ENCRYPTION_KEYS_OLD", raising=False)
    _reset_crypto_caches()
    with caplog.at_level(logging.ERROR, logger="reola_support"):
        assert crypto.decrypt(token) == token
    assert any("decrypt" in rec.message for rec in caplog.records)
    _reset_crypto_caches()
