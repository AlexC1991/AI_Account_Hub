"""Machine-local signing identity for opt-in community submissions.

The private P-256 key never touches disk in the clear. Only the secure-storage
adapter differs per operating system; the signed protocol (SPKI public key,
derived installation ID, canonical request strings, 64-byte IEEE-P1363 ECDSA
signatures) is identical everywhere:

* Windows: the PKCS#8 key is encrypted with user-scoped DPAPI and the
  ciphertext is kept in the identity file (unchanged format).
* Linux: the PKCS#8 key is stored in the Secret Service (GNOME Keyring,
  KWallet, KeePassXC ...) via ``secretstorage``; the identity file only holds
  the public key and the lookup attributes.
* Anything else, or a Linux session without an unlocked Secret Service,
  fails closed with :class:`CommunityIdentityError`. There is no plaintext,
  environment-variable or bundled-secret fallback.

The public key becomes a pseudonymous installation identifier; no account or
provider authentication data is involved.
"""

from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature


IDENTITY_VERSION = 1
_DPAPI_DESCRIPTION = "AI Account Hub community signing key"
SECRET_SERVICE_STORAGE = "secret-service"
SECRET_SERVICE_SCHEMA = "io.github.alexc1991.AIAccountHub.CommunitySigningKey"
_SECRET_SERVICE_LABEL = "AI Account Hub community signing key"


class CommunityIdentityError(RuntimeError):
    """Raised when secure local key storage is unavailable or damaged."""


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]


def _blob(data: bytes) -> tuple[_DataBlob, ctypes.Array]:
    buffer = ctypes.create_string_buffer(data)
    return (
        _DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte))),
        buffer,
    )


def _dpapi_protect(cleartext: bytes) -> bytes:
    if os.name != "nt":
        raise CommunityIdentityError(
            "Community sharing currently requires Windows DPAPI secure storage"
        )
    source, source_buffer = _blob(cleartext)
    output = _DataBlob()
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DataBlob), wintypes.LPCWSTR, ctypes.POINTER(_DataBlob),
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    # CRYPTPROTECT_UI_FORBIDDEN keeps automatic uploads non-interactive.
    if not crypt32.CryptProtectData(
        ctypes.byref(source),
        _DPAPI_DESCRIPTION,
        None,
        None,
        None,
        0x1,
        ctypes.byref(output),
    ):
        raise CommunityIdentityError("Windows could not protect the community signing key")
    try:
        return ctypes.string_at(output.pbData, output.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(output.pbData, ctypes.c_void_p))
        del source_buffer


def _dpapi_unprotect(protected: bytes) -> bytes:
    if os.name != "nt":
        raise CommunityIdentityError(
            "Community sharing currently requires Windows DPAPI secure storage"
        )
    source, source_buffer = _blob(protected)
    output = _DataBlob()
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DataBlob), ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.c_void_p,
        wintypes.DWORD, ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    if not crypt32.CryptUnprotectData(
        ctypes.byref(source), None, None, None, None, 0x1, ctypes.byref(output)
    ):
        raise CommunityIdentityError(
            "The community signing key cannot be opened by this Windows user"
        )
    try:
        return ctypes.string_at(output.pbData, output.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(output.pbData, ctypes.c_void_p))
        del source_buffer


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


@dataclass(frozen=True)
class CommunityIdentity:
    """Pseudonymous installation identity and its signing key."""

    installation_id: str
    public_key: str
    _private_key: ec.EllipticCurvePrivateKey

    def sign(self, canonical: bytes) -> str:
        """Return Web Crypto's fixed-width IEEE-P1363 ECDSA signature."""

        der = self._private_key.sign(canonical, ec.ECDSA(hashes.SHA256()))
        r, s = decode_dss_signature(der)
        raw = r.to_bytes(32, "big") + s.to_bytes(32, "big")
        return _b64(raw)


class DpapiKeyStore:
    """Windows user-scoped DPAPI. The ciphertext lives in the identity file."""

    name = "dpapi"

    def unavailable_reason(self) -> str:
        return "" if os.name == "nt" else (
            "Community sharing requires Windows DPAPI secure storage on this platform"
        )

    def protect(self, private_der: bytes, *, installation_id: str, path: Path) -> dict:
        return {"protectedPrivateKey": _b64(_dpapi_protect(private_der))}

    def unprotect(self, document: dict, *, path: Path) -> bytes:
        if document.get("storage") not in (None, "", self.name):
            raise CommunityIdentityError(
                "The community signing identity was created by a different secure-storage adapter"
            )
        protected = base64.b64decode(str(document["protectedPrivateKey"]), validate=True)
        return _dpapi_unprotect(protected)

    def delete(self, document: dict | None, *, path: Path) -> None:
        return None


class SecretServiceBackend:
    """Thin ``secretstorage`` wrapper; replaceable by a fake in tests.

    Never prompts: a locked or missing default collection is reported as
    unavailable so automatic uploads stay non-interactive and fail closed.
    """

    def _connect(self):
        try:
            import secretstorage  # Linux-only dependency (requirements marker)
        except ImportError as exc:
            raise CommunityIdentityError(
                "Linux secure storage is unavailable: the 'secretstorage' package is not installed"
            ) from exc
        try:
            connection = secretstorage.dbus_init()
        except Exception as exc:
            raise CommunityIdentityError(
                "Linux secure storage is unavailable: no D-Bus session or Secret Service "
                "(start GNOME Keyring, KWallet or another Secret Service provider)"
            ) from exc
        return secretstorage, connection

    def _collection(self, secretstorage, connection):
        try:
            if not secretstorage.check_service_availability(connection):
                raise CommunityIdentityError(
                    "Linux secure storage is unavailable: no Secret Service provider is running"
                )
            collection = secretstorage.get_collection_by_alias(connection, "default")
        except CommunityIdentityError:
            raise
        except Exception as exc:
            raise CommunityIdentityError(
                "Linux secure storage is unavailable: the Secret Service has no default keyring"
            ) from exc
        if collection.is_locked():
            raise CommunityIdentityError(
                "Linux secure storage is locked: unlock your default keyring, then retry"
            )
        return collection

    def unavailable_reason(self) -> str:
        try:
            secretstorage, connection = self._connect()
        except CommunityIdentityError as exc:
            return str(exc)
        try:
            self._collection(secretstorage, connection)
            return ""
        except CommunityIdentityError as exc:
            return str(exc)
        finally:
            connection.close()

    def store(self, attributes: dict[str, str], label: str, secret: bytes) -> None:
        secretstorage, connection = self._connect()
        try:
            collection = self._collection(secretstorage, connection)
            collection.create_item(
                label, attributes, secret, replace=True,
                content_type="application/octet-stream",
            )
        except CommunityIdentityError:
            raise
        except Exception as exc:
            raise CommunityIdentityError(
                "The Secret Service refused to store the community signing key"
            ) from exc
        finally:
            connection.close()

    def lookup(self, attributes: dict[str, str]) -> bytes | None:
        secretstorage, connection = self._connect()
        try:
            collection = self._collection(secretstorage, connection)
            for item in collection.search_items(attributes):
                if item.is_locked():
                    raise CommunityIdentityError(
                        "Linux secure storage is locked: unlock your default keyring, then retry"
                    )
                return bytes(item.get_secret())
            return None
        except CommunityIdentityError:
            raise
        except Exception as exc:
            raise CommunityIdentityError(
                "The Secret Service could not read the community signing key"
            ) from exc
        finally:
            connection.close()

    def delete(self, attributes: dict[str, str]) -> None:
        secretstorage, connection = self._connect()
        try:
            collection = self._collection(secretstorage, connection)
            for item in list(collection.search_items(attributes)):
                item.delete()
        except CommunityIdentityError:
            raise
        except Exception as exc:
            raise CommunityIdentityError(
                "The Secret Service could not delete the community signing key"
            ) from exc
        finally:
            connection.close()


def _current_uid() -> str:
    getuid = getattr(os, "getuid", None)
    return str(getuid()) if callable(getuid) else ""


class SecretServiceKeyStore:
    """Linux Secret Service/libsecret storage for the PKCS#8 private key.

    The identity file records only lookup attributes. The owning UID is part of
    those attributes and is re-checked on load so a copied profile directory
    cannot be used by a different Linux user.
    """

    name = SECRET_SERVICE_STORAGE

    def __init__(self, backend: SecretServiceBackend | None = None) -> None:
        self.backend = backend or SecretServiceBackend()

    def unavailable_reason(self) -> str:
        return self.backend.unavailable_reason()

    @staticmethod
    def _attributes(installation_id: str, path: Path) -> dict[str, str]:
        # The installation ID is derived from a freshly generated key, so it is
        # unique per identity; the file may move with its data root.
        return {
            "xdg:schema": SECRET_SERVICE_SCHEMA,
            "application": "ai-account-hub",
            "purpose": "community-signing-key",
            "installation": installation_id,
            "uid": _current_uid(),
        }

    def protect(self, private_der: bytes, *, installation_id: str, path: Path) -> dict:
        attributes = self._attributes(installation_id, path)
        self.backend.store(attributes, _SECRET_SERVICE_LABEL, private_der)
        return {"storage": self.name, "secretService": {"attributes": attributes}}

    def unprotect(self, document: dict, *, path: Path) -> bytes:
        if document.get("storage") != self.name:
            raise CommunityIdentityError(
                "The community signing identity was created by a different secure-storage adapter"
            )
        if "protectedPrivateKey" in document or "privateKey" in document:
            raise CommunityIdentityError("Refusing an identity file that carries private key material")
        stored = document.get("secretService") if isinstance(document.get("secretService"), dict) else {}
        attributes = stored.get("attributes") if isinstance(stored.get("attributes"), dict) else {}
        expected = self._attributes(str(document.get("installationId") or ""), path)
        if str(attributes.get("uid") or "") != expected["uid"]:
            raise CommunityIdentityError(
                "The community signing key belongs to a different Linux user"
            )
        if {key: str(value) for key, value in attributes.items()} != expected:
            raise CommunityIdentityError("The community signing identity lookup data is invalid")
        secret = self.backend.lookup(expected)
        if not secret:
            raise CommunityIdentityError(
                "The community signing key is missing from this user's Secret Service keyring"
            )
        return secret

    def delete(self, document: dict | None, *, path: Path) -> None:
        if not isinstance(document, dict) or document.get("storage") != self.name:
            return
        installation_id = str(document.get("installationId") or "")
        if installation_id:
            self.backend.delete(self._attributes(installation_id, path))


class UnavailableKeyStore:
    """Fail-closed adapter for platforms without a reviewed secure store."""

    name = "unavailable"

    def __init__(self, reason: str) -> None:
        self.reason = str(reason)

    def unavailable_reason(self) -> str:
        return self.reason

    def protect(self, private_der: bytes, *, installation_id: str, path: Path) -> dict:
        raise CommunityIdentityError(self.reason)

    def unprotect(self, document: dict, *, path: Path) -> bytes:
        raise CommunityIdentityError(self.reason)

    def delete(self, document: dict | None, *, path: Path) -> None:
        return None


def default_key_store():
    """The secure-storage adapter selected by the platform adapter."""

    try:
        from ai_account_hub import platform_adapter

        return platform_adapter.current().secure_key_store()
    except Exception as exc:  # pragma: no cover - defensive
        return UnavailableKeyStore(f"Secure key storage could not be initialised: {exc}")


class CommunityIdentityStore:
    """Loads or creates a securely stored installation key atomically."""

    def __init__(self, path: Path, key_store=None) -> None:
        self.path = Path(path)
        self.key_store = key_store if key_store is not None else default_key_store()

    def unavailable_reason(self) -> str:
        """Empty when signing can work; otherwise a user-facing explanation."""

        try:
            return str(self.key_store.unavailable_reason() or "")
        except Exception as exc:
            return f"Secure key storage is unavailable: {exc}"

    def load_or_create(self) -> CommunityIdentity:
        if self.path.exists():
            return self._load()
        reason = self.unavailable_reason()
        if reason:
            raise CommunityIdentityError(reason)
        private_key = ec.generate_private_key(ec.SECP256R1())
        identity = self._identity(private_key)
        private_der = private_key.private_bytes(
            serialization.Encoding.DER,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        document = {
            "version": IDENTITY_VERSION,
            "installationId": identity.installation_id,
            "publicKey": identity.public_key,
        }
        document.update(
            self.key_store.protect(
                private_der, installation_id=identity.installation_id, path=self.path
            )
        )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(json.dumps(document, indent=2), encoding="utf-8")
        os.replace(temporary, self.path)
        return identity

    def load(self) -> CommunityIdentity | None:
        return self._load() if self.path.exists() else None

    def delete(self) -> None:
        try:
            document = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            document = None
        if isinstance(document, dict):
            self.key_store.delete(document, path=self.path)
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass

    def _load(self) -> CommunityIdentity:
        try:
            document = json.loads(self.path.read_text(encoding="utf-8-sig"))
            if int(document.get("version") or 0) != IDENTITY_VERSION:
                raise ValueError("unsupported identity version")
            private_key = serialization.load_der_private_key(
                self.key_store.unprotect(document, path=self.path), password=None
            )
            if not isinstance(private_key, ec.EllipticCurvePrivateKey):
                raise ValueError("identity is not an elliptic-curve key")
            identity = self._identity(private_key)
            if document.get("installationId") != identity.installation_id:
                raise ValueError("installation identifier does not match the key")
            if document.get("publicKey") != identity.public_key:
                raise ValueError("public key does not match the private key")
            return identity
        except CommunityIdentityError:
            raise
        except Exception as exc:
            raise CommunityIdentityError(
                "The local community signing identity is invalid or damaged"
            ) from exc

    @staticmethod
    def _identity(private_key: ec.EllipticCurvePrivateKey) -> CommunityIdentity:
        public_der = private_key.public_key().public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        installation_id = hashlib.sha256(public_der).hexdigest()[:32]
        return CommunityIdentity(installation_id, _b64(public_der), private_key)
