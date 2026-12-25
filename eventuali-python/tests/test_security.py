"""Tests for login, session tokens, encryption and signatures."""

import asyncio
import base64
import subprocess
import sys
from pathlib import Path

import pytest

from eventuali import _eventuali as native

DECRYPT_A_MALFORMED_NONCE = """
import base64
import json

from eventuali import _eventuali as native

encryption = native.EventEncryption.with_generated_key("key")
stored = json.loads(base64.b64decode(encryption.encrypt_json_data("{}").to_base64()))
stored["iv"] = stored["iv"][:3]
text = base64.b64encode(json.dumps(stored).encode()).decode()
try:
    encryption.decrypt_to_json(native.EncryptedEventData.from_base64(text))
except RuntimeError:
    print("caught")
"""


@pytest.fixture
def rbac():
    manager = native.RbacManager()
    user_id = manager.create_user("ann", "ann@example.com", native.SecurityLevel.internal())
    manager.set_password(user_id, "right password")
    return manager


@pytest.mark.parametrize("password", ["", "any password"])
def test_login_without_a_password_is_refused(rbac, password):
    rbac.create_user("ben", "ben@example.com", native.SecurityLevel.internal())

    with pytest.raises(RuntimeError, match="Invalid credentials"):
        rbac.authenticate("ben", password)


@pytest.mark.parametrize("password", ["", "wrong password"])
def test_login_with_a_wrong_password_is_refused(rbac, password):
    with pytest.raises(RuntimeError, match="Invalid credentials"):
        rbac.authenticate("ann", password)


def test_empty_password_is_refused(rbac):
    user_id = rbac.create_user("ben", "ben@example.com", native.SecurityLevel.internal())

    with pytest.raises(ValueError, match="cannot be empty"):
        rbac.set_password(user_id, "")


def test_session_token_has_32_random_bytes(rbac):
    token = rbac.authenticate("ann", "right password")

    random_part = token[len("eventuali_token_") :]

    assert len(random_part) == 43
    assert len(base64.urlsafe_b64decode(random_part + "=")) == 32


def test_malformed_nonce_does_not_stop_the_process():
    result = subprocess.run(
        [sys.executable, "-c", DECRYPT_A_MALFORMED_NONCE],
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert (result.returncode, result.stdout.strip()) == (0, "caught")


def test_salt_does_not_repeat_itself():
    salt = native.SecurityUtils.generate_salt(32)

    without_index = [(byte - index) % 256 for index, byte in enumerate(salt)]

    assert without_index[:16] != without_index[16:]


def test_empty_signing_key_is_refused():
    with pytest.raises(RuntimeError, match="cannot be empty"):
        native.EventSigner.with_key("key", b"")


def test_second_user_with_the_same_name_is_refused(rbac):
    with pytest.raises(ValueError, match="already exists"):
        rbac.create_user("ann", "other@example.com", native.SecurityLevel.internal())


@pytest.mark.parametrize(
    "connection_string",
    ["mysql://ann:example-password@db.example/events", "example-password"],
)
def test_unsupported_connection_string_is_not_repeated(connection_string):
    async def create():
        await native.PyEventStore().create(connection_string)

    with pytest.raises(ValueError) as error:
        asyncio.run(create())

    assert str(error.value) == (
        "Unsupported connection string format: use postgresql://, postgres:// or sqlite://"
    )


def test_secrets_do_not_use_the_clock_or_the_process():
    source = Path(__file__).parents[1].joinpath("src", "security.rs").read_text()

    found = [n for n in ("SystemTime", "DefaultHasher", "process::id") if n in source]

    assert found == []
