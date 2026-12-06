"""Community signing identity: secure-storage adapters (Linux Secret Service).

The Secret Service is replaced by an in-memory fake so these tests never touch
the developer's real keyring. The signed protocol itself is shared with the
Windows DPAPI adapter and must be byte-for-byte identical.
"""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from ai_account_hub import platform_adapter
from ai_account_hub.core import community_identity as identity_module
from ai_account_hub.core.community_api import (
    CloudflareCommunityApi,
    CommunityApiError,
    build_submission_payload,
)
from ai_account_hub.core.community_identity import (
    CommunityIdentityError,
    CommunityIdentityStore,
    DpapiKeyStore,
    SecretServiceBackend,
    SecretServiceKeyStore,
    UnavailableKeyStore,
)


class FakeSecretService:
    """In-memory stand-in for one user's unlocked default collection."""

    def __init__(self, reason: str = "") -> None:
        self.reason = reason
        self.items: dict[tuple, bytes] = {}
        self.labels: dict[tuple, str] = {}

    @staticmethod
    def _key(attributes: dict[str, str]) -> tuple:
        return tuple(sorted(attributes.items()))

    def unavailable_reason(self) -> str:
        return self.reason

    def store(self, attributes, label, secret) -> None:
        if self.reason:
            raise CommunityIdentityError(self.reason)
        self.items[self._key(attributes)] = bytes(secret)
        self.labels[self._key(attributes)] = label

    def lookup(self, attributes):
        if self.reason:
            raise CommunityIdentityError(self.reason)
        return self.items.get(self._key(attributes))

    def delete(self, attributes) -> None:
        if self.reason:
            raise CommunityIdentityError(self.reason)
        self.items.pop(self._key(attributes), None)


def _verify(identity_public_key: str, canonical: bytes, signature_b64: str) -> None:
    raw = base64.b64decode(signature_b64)
    assert len(raw) == 64  # IEEE-P1363, as Web Crypto expects
    public_key = serialization.load_der_public_key(base64.b64decode(identity_public_key))
    assert isinstance(public_key, ec.EllipticCurvePublicKey)
    r = int.from_bytes(raw[:32], "big")
    s = int.from_bytes(raw[32:], "big")
    public_key.verify(encode_dss_signature(r, s), canonical, ec.ECDSA(hashes.SHA256()))


def test_secret_service_create_load_delete_keeps_key_out_of_the_file(tmp_path: Path) -> None:
    backend = FakeSecretService()
    store = CommunityIdentityStore(tmp_path / "identity.json", SecretServiceKeyStore(backend))

    identity = store.load_or_create()
    loaded = store.load_or_create()
    assert loaded.installation_id == identity.installation_id
    assert loaded.public_key == identity.public_key

    document = json.loads(store.path.read_text(encoding="utf-8"))
    assert document["storage"] == "secret-service"
    assert "protectedPrivateKey" not in document
    [secret] = backend.items.values()
    private_b64 = base64.b64encode(secret).decode("ascii")
    text = store.path.read_text(encoding="utf-8")
    assert "PRIVATE KEY" not in text and private_b64 not in text
    # SPKI public key + derived installation ID are unchanged from Windows.
    public_der = base64.b64decode(document["publicKey"])
    assert document["installationId"] == hashlib.sha256(public_der).hexdigest()[:32]
    attributes = document["secretService"]["attributes"]
    assert attributes["installation"] == identity.installation_id
    assert attributes["xdg:schema"] == identity_module.SECRET_SERVICE_SCHEMA

    canonical = b"AIH1\nPOST\n/v1/submissions\ntest"
    _verify(loaded.public_key, canonical, loaded.sign(canonical))

    store.delete()
    assert not store.path.exists()
    assert backend.items == {}
    assert store.load() is None


def test_secret_service_rejects_a_different_linux_user(tmp_path: Path, monkeypatch) -> None:
    backend = FakeSecretService()
    store = CommunityIdentityStore(tmp_path / "identity.json", SecretServiceKeyStore(backend))
    store.load_or_create()

    monkeypatch.setattr(identity_module, "_current_uid", lambda: "424242")
    with pytest.raises(CommunityIdentityError, match="different Linux user"):
        store.load()


def test_secret_service_missing_secret_and_tampered_file_fail_closed(tmp_path: Path) -> None:
    backend = FakeSecretService()
    store = CommunityIdentityStore(tmp_path / "identity.json", SecretServiceKeyStore(backend))
    store.load_or_create()

    backend.items.clear()  # keyring reset / different login keyring
    with pytest.raises(CommunityIdentityError, match="missing"):
        store.load()

    document = json.loads(store.path.read_text(encoding="utf-8"))
    document["protectedPrivateKey"] = "AAAA"
    store.path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(CommunityIdentityError, match="private key material"):
        store.load()

    # A Windows DPAPI identity file is never silently reinterpreted on Linux.
    document.pop("storage")
    store.path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(CommunityIdentityError, match="different secure-storage adapter"):
        store.load()


def test_unavailable_or_locked_keyring_fails_closed_without_writing(tmp_path: Path) -> None:
    for reason in (
        "Linux secure storage is unavailable: no Secret Service provider is running",
        "Linux secure storage is locked: unlock your default keyring, then retry",
    ):
        path = tmp_path / f"identity-{len(reason)}.json"
        store = CommunityIdentityStore(path, SecretServiceKeyStore(FakeSecretService(reason)))
        assert store.unavailable_reason() == reason
        with pytest.raises(CommunityIdentityError, match="Linux secure storage"):
            store.load_or_create()
        assert not path.exists()


def test_real_backend_without_a_session_bus_reports_unavailable(monkeypatch) -> None:
    # Points jeepney at a socket that cannot exist: never the real keyring.
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/nonexistent/ai-hub-test-bus")
    reason = SecretServiceBackend().unavailable_reason()
    assert reason.startswith("Linux secure storage is unavailable")


def test_signed_submit_and_withdrawal_use_fresh_nonces(tmp_path: Path) -> None:
    backend = FakeSecretService()
    api = CloudflareCommunityApi("https://community.example.test", identity_path=tmp_path / "id.json")
    api._identity_store = CommunityIdentityStore(tmp_path / "id.json", SecretServiceKeyStore(backend))
    assert api.signing_unavailable_reason == ""
    calls: list[dict] = []

    def fake_request(method, path, *, body=None, headers=None, max_bytes=0):
        calls.append({"method": method, "path": path, "body": body or b"", "headers": dict(headers or {})})
        if path == "/v1/submissions":
            return {"accepted": True, "recordCount": 1}
        if path == "/v1/installations/me":
            return {"withdrawn": True, "deletedSubmissions": 1}
        return {"registered": True}

    api._request_json = fake_request
    api.submit(build_submission_payload([{
        "provider": "codex", "modelId": "gpt-5.5", "reasoningEffort": "xhigh",
        "totalTokens": 1200, "completedTasks": 4, "activeMs": 5000, "edits": 7,
        "filesChanged": 3, "tests": 2, "commands": 9, "shortBurn": 4.5, "weeklyBurn": 1.25,
    }]))
    identity = api._identity_store.load()
    assert identity is not None

    register, submission = calls
    register_canonical = (
        f"AIH1-REGISTER\n{identity.public_key}\n{register['headers']['X-AIH-Timestamp']}\n"
        f"{register['headers']['X-AIH-Nonce']}"
    ).encode("utf-8")
    _verify(identity.public_key, register_canonical, register["headers"]["X-AIH-Signature"])
    headers = submission["headers"]
    assert headers["X-AIH-Body-SHA256"] == hashlib.sha256(submission["body"]).hexdigest()
    canonical = (
        f"AIH1\nPOST\n/v1/submissions\n{identity.installation_id}\n"
        f"{headers['X-AIH-Timestamp']}\n{headers['X-AIH-Nonce']}\n{headers['X-AIH-Body-SHA256']}"
    ).encode("utf-8")
    _verify(identity.public_key, canonical, headers["X-AIH-Signature"])

    result = api.withdraw()
    assert result["withdrawn"] is True
    withdrawal = calls[-1]
    assert withdrawal["method"] == "DELETE"
    wheaders = withdrawal["headers"]
    canonical = (
        f"AIH1\nDELETE\n/v1/installations/me\n{identity.installation_id}\n"
        f"{wheaders['X-AIH-Timestamp']}\n{wheaders['X-AIH-Nonce']}\n{hashlib.sha256(b'').hexdigest()}"
    ).encode("utf-8")
    _verify(identity.public_key, canonical, wheaders["X-AIH-Signature"])
    # The Worker rejects a reused nonce (replay); the client never reuses one.
    nonces = [call["headers"]["X-AIH-Nonce"] for call in calls]
    assert len(set(nonces)) == len(nonces)
    # Signed withdrawal also removes the key from the Secret Service.
    assert backend.items == {}
    assert not (tmp_path / "id.json").exists()


def test_unavailable_keyring_blocks_upload_before_any_network_request(tmp_path: Path) -> None:
    api = CloudflareCommunityApi("https://community.example.test", identity_path=tmp_path / "id.json")
    api._identity_store = CommunityIdentityStore(
        tmp_path / "id.json",
        SecretServiceKeyStore(FakeSecretService("Linux secure storage is locked: unlock it")),
    )

    def no_network(*_args, **_kwargs):
        raise AssertionError("no request may be sent without a secure identity")

    api._request_json = no_network
    assert "locked" in api.signing_unavailable_reason
    with pytest.raises(CommunityApiError, match="locked"):
        api.submit(build_submission_payload([{
            "provider": "codex", "modelId": "gpt-5.5", "reasoningEffort": "xhigh",
            "totalTokens": 1, "completedTasks": 1, "activeMs": 1, "edits": 0,
            "filesChanged": 0, "tests": 0, "commands": 0, "shortBurn": 0, "weeklyBurn": 0,
        }]))
    assert not (tmp_path / "id.json").exists()


def test_platform_adapters_select_the_expected_secure_store() -> None:
    assert isinstance(platform_adapter.adapter_for("windows").secure_key_store(), DpapiKeyStore)
    assert isinstance(platform_adapter.adapter_for("linux").secure_key_store(), SecretServiceKeyStore)
    mac_store = platform_adapter.adapter_for("darwin").secure_key_store()
    assert isinstance(mac_store, UnavailableKeyStore)
    assert mac_store.unavailable_reason()
