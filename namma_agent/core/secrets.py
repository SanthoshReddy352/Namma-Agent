"""Secrets vault + redaction (Phase 1d) — stdlib + ctypes only.

**The vault** keeps channel tokens and API keys out of plaintext ``.env``:

  * Windows → **Credential Manager** (``advapi32 CredRead/Write/DeleteW``,
    generic credentials under the ``NammaAgent/`` prefix) — encrypted by the OS,
    per-user, zero dependencies.
  * POSIX  → the ``keyring`` package when installed (libsecret / Keychain —
    a tiny optional dep), else the fallback file.
  * Fallback file (``data/secrets.vault.json``) → values encrypted with
    **DPAPI** on Windows (real, user-bound encryption via ``crypt32``); on
    POSIX the file is ``chmod 600`` and values are obfuscated with an XOR
    stream seeded by a random per-vault key file (``secrets.vault.key``, also
    0600) — honest caveat: that is *obfuscation*; the file permission is the
    real protection there.

A names-only index (``data/secrets.index.json``) records what the vault holds
(every backend), powering the Security tab's inventory without touching values.

**Redaction**: every known secret VALUE (vault entries + secret-looking env
vars) is masked as ``***NAME***`` in model-visible tool output (hooked in
``ToolRegistry.execute``) and in the application log (a logging filter) — so a
``cat .env`` or an echoed webhook URL never hands the model, the Activity
strip, or the log file a live credential.

**Boot bridge**: :func:`bridge_env` loads vault values into ``os.environ`` (only
where unset), so providers/channels keep reading env vars unchanged and ``.env``
can be emptied after an opt-in migration (:func:`migrate_env_file`).
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import platform
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Optional

from namma_agent.core.logger import logger

IS_WINDOWS = platform.system() == "Windows"

_PREFIX = "NammaAgent/"  # Credential Manager target-name namespace


# ── Windows Credential Manager (ctypes, zero deps) ───────────────────────────

def _credman():
    """The advapi32 functions + CREDENTIALW structure, or None off-Windows."""
    if not IS_WINDOWS:
        return None
    import ctypes
    from ctypes import wintypes

    class CREDENTIALW(ctypes.Structure):
        _fields_ = [
            ("Flags", wintypes.DWORD),
            ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR),
            ("Comment", wintypes.LPWSTR),
            ("LastWritten", wintypes.FILETIME),
            ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
            ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD),
            ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR),
            ("UserName", wintypes.LPWSTR),
        ]

    adv = ctypes.windll.advapi32
    return ctypes, CREDENTIALW, adv


# Credential Manager holds at most 2,560 bytes per credential (CRED_MAX_CREDENTIAL_
# BLOB_SIZE) and values are stored as UTF-16, so ~1,280 characters. An OAuth token
# bundle (access + refresh + id token + scopes) is often longer, so a longer value is
# split across ``<NAME>__P1..N`` and the main entry holds only a marker.
_CREDMAN_CHUNK = 1200
_CHUNK_MARK = "\x00namma-chunks:"


class CredManBackend:
    """Generic credentials named ``NammaAgent/<NAME>`` (type=1, per-user)."""

    name = "credential-manager"

    @staticmethod
    def available() -> bool:
        return IS_WINDOWS and _credman() is not None

    def set(self, key: str, value: str) -> bool:
        old = self._parts(key)
        if len(value) <= _CREDMAN_CHUNK:
            ok = self._write(key, value)
        else:
            parts = [value[i:i + _CREDMAN_CHUNK] for i in range(0, len(value), _CREDMAN_CHUNK)]
            ok = all(self._write(f"{key}__P{n}", p) for n, p in enumerate(parts, 1))
            ok = ok and self._write(key, f"{_CHUNK_MARK}{len(parts)}")
            old = old if old > len(parts) else 0
            for n in range(len(parts) + 1, old + 1):
                self._delete(f"{key}__P{n}")
            return ok
        for n in range(1, old + 1):            # was split before, isn't now
            self._delete(f"{key}__P{n}")
        return ok

    def get(self, key: str) -> Optional[str]:
        head = self._read(key)
        if head is None or not head.startswith(_CHUNK_MARK):
            return head
        parts = [self._read(f"{key}__P{n}") for n in range(1, int(head[len(_CHUNK_MARK):] or 0) + 1)]
        return None if any(p is None for p in parts) else "".join(parts)

    def delete(self, key: str) -> bool:
        for n in range(1, self._parts(key) + 1):
            self._delete(f"{key}__P{n}")
        return self._delete(key)

    def _parts(self, key: str) -> int:
        head = self._read(key)
        if head and head.startswith(_CHUNK_MARK):
            try:
                return int(head[len(_CHUNK_MARK):])
            except ValueError:
                return 0
        return 0

    def _write(self, key: str, value: str) -> bool:
        ctypes, CREDENTIALW, adv = _credman()
        blob = value.encode("utf-16-le")
        buf = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
        cred = CREDENTIALW()
        cred.Flags = 0
        cred.Type = 1  # CRED_TYPE_GENERIC
        cred.TargetName = _PREFIX + key
        cred.CredentialBlobSize = len(blob)
        cred.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
        cred.Persist = 2  # CRED_PERSIST_LOCAL_MACHINE (this user, this machine)
        cred.UserName = "namma-agent"
        return bool(adv.CredWriteW(ctypes.byref(cred), 0))

    def _read(self, key: str) -> Optional[str]:
        ctypes, CREDENTIALW, adv = _credman()
        pcred = ctypes.POINTER(CREDENTIALW)()
        if not adv.CredReadW(_PREFIX + key, 1, 0, ctypes.byref(pcred)):
            return None
        try:
            cred = pcred.contents
            raw = ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize)
            return raw.decode("utf-16-le", errors="replace")
        finally:
            adv.CredFree(pcred)

    def _delete(self, key: str) -> bool:
        ctypes, _CREDENTIALW, adv = _credman()
        return bool(adv.CredDeleteW(_PREFIX + key, 1, 0))


# ── keyring (POSIX optional tiny dep) ────────────────────────────────────────

class KeyringBackend:
    name = "keyring"

    def __init__(self):
        import keyring  # noqa: PLC0415 — optional
        self._kr = keyring

    @staticmethod
    def available() -> bool:
        try:
            import keyring  # noqa: F401, PLC0415
            return True
        except ImportError:
            return False

    def set(self, key: str, value: str) -> bool:
        self._kr.set_password(_PREFIX.rstrip("/"), key, value)
        return True

    def get(self, key: str) -> Optional[str]:
        return self._kr.get_password(_PREFIX.rstrip("/"), key)

    def delete(self, key: str) -> bool:
        try:
            self._kr.delete_password(_PREFIX.rstrip("/"), key)
            return True
        except Exception:  # noqa: BLE001
            return False


# ── fallback file (DPAPI on Windows; 0600 + obfuscation on POSIX) ────────────

def _dpapi(protect: bool, data: bytes) -> Optional[bytes]:
    """Windows DPAPI encrypt/decrypt bound to the current user account."""
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD),
                    ("pbData", ctypes.POINTER(ctypes.c_ubyte))]

    def to_blob(b: bytes) -> DATA_BLOB:
        buf = (ctypes.c_ubyte * len(b)).from_buffer_copy(b) if b else (ctypes.c_ubyte * 1)()
        return DATA_BLOB(len(b), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))

    blob_in, blob_out = to_blob(data), DATA_BLOB()
    fn = (ctypes.windll.crypt32.CryptProtectData if protect
          else ctypes.windll.crypt32.CryptUnprotectData)
    if not fn(ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)):
        return None
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob_out.pbData)


def _xor_stream(data: bytes, seed: Optional[bytes] = None) -> bytes:
    """Symmetric XOR keystream (POSIX fallback). Obfuscation, not encryption —
    the 0600 file mode is the actual barrier.

    ``seed=None`` is the LEGACY ``xor:`` seed (``$USER`` + ``uuid.getnode()``),
    kept only to read old vaults. It is unstable: where ``uuidd`` runs,
    ``getnode()`` is a random node that changes whenever the daemon restarts,
    so a value sealed one day decoded to garbage the next (a NUL byte in it
    then crashed boot in :func:`bridge_env`). New values use ``xor2:`` with a
    random per-vault key file instead — see :meth:`FileBackend._key`."""
    if seed is None:
        seed = hashlib.sha256(
            f"{os.environ.get('USER') or os.environ.get('USERNAME') or ''}"
            f"|{uuid.getnode()}|namma-vault".encode()).digest()
    out = bytearray()
    counter = 0
    while len(out) < len(data):
        out.extend(hashlib.sha256(seed + counter.to_bytes(4, "big")).digest())
        counter += 1
    return bytes(b ^ k for b, k in zip(data, out))


def _plausible_secret(raw: bytes) -> Optional[str]:
    """Strict-decode an unsealed value; None if it is not a clean single-line
    UTF-8 string. Secrets are tokens/keys — a control char (NUL above all)
    means the value was unsealed with the wrong key, and handing it on would
    poison ``os.environ`` (``ValueError: embedded null byte``)."""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if not text or any(ord(c) < 32 or ord(c) == 127 for c in text):
        return None
    return text


class FileBackend:
    name = "encrypted-file"

    def __init__(self, path: Path):
        self._path = path
        self._key_path = path.with_suffix(".key")
        self._lock = threading.Lock()
        self._warned: set[str] = set()

    def _key(self) -> Optional[bytes]:
        """The per-vault 32-byte XOR seed (``<vault>.key``, 0600), created on
        first use. Stable across reboots, daemons and NIC changes — unlike the
        legacy user+MAC seed. Losing it loses the POSIX vault values, exactly
        like losing the vault file itself."""
        try:
            key = self._key_path.read_bytes()
            if len(key) == 32:
                return key
        except OSError:
            pass
        try:
            self._key_path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(self._key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:  # a racing writer made it first — use theirs
            try:
                key = self._key_path.read_bytes()
            except OSError:
                return None
            return key if len(key) == 32 else None
        except OSError as exc:
            logger.warning("[secrets] cannot create vault key %s: %s", self._key_path, exc)
            return None
        key = os.urandom(32)
        with os.fdopen(fd, "wb") as fh:
            fh.write(key)
        return key

    def _load(self) -> dict:
        try:
            return json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save(self, data: dict) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        tmp.replace(self._path)
        if not IS_WINDOWS:
            try:
                os.chmod(self._path, 0o600)
            except OSError:
                pass

    def _seal(self, value: str) -> Optional[str]:
        raw = value.encode("utf-8")
        if IS_WINDOWS:
            sealed = _dpapi(True, raw)
            if sealed is None:
                return None
            return "dpapi:" + base64.b64encode(sealed).decode()
        key = self._key()
        if key is None:
            return None
        return "xor2:" + base64.b64encode(_xor_stream(raw, key)).decode()

    def _unseal(self, sealed: str) -> tuple[Optional[str], str]:
        """(plaintext or None, kind). None = unreadable here (wrong machine,
        wrong user, lost key file, legacy seed drifted)."""
        try:
            kind, b64 = sealed.split(":", 1)
            raw = base64.b64decode(b64)
        except ValueError:
            return None, ""
        if kind == "dpapi":
            plain = _dpapi(False, raw) if IS_WINDOWS else None
            return (_plausible_secret(plain) if plain is not None else None), kind
        if kind == "xor2":
            key = self._key()
            return (_plausible_secret(_xor_stream(raw, key)) if key else None), kind
        if kind == "xor":  # legacy — readable only while user+getnode() still match
            return _plausible_secret(_xor_stream(raw)), kind
        return None, kind

    def set(self, key: str, value: str) -> bool:
        sealed = self._seal(value)
        if sealed is None:
            return False
        with self._lock:
            data = self._load()
            data[key] = sealed
            self._save(data)
        return True

    def get(self, key: str) -> Optional[str]:
        with self._lock:
            sealed = self._load().get(key)
        if not sealed:
            return None
        value, kind = self._unseal(sealed)
        if value is None:
            if key not in self._warned:  # once — the redaction map re-reads every 60s
                self._warned.add(key)
                logger.warning(
                    "[secrets] %s is in the vault but cannot be decoded on this machine "
                    "(sealed under another identity/key) — re-enter it in Settings", key)
            return None
        if kind == "xor":  # migrate a still-readable legacy value to the stable seed
            try:
                self.set(key, value)
            except Exception as exc:  # noqa: BLE001 — reading must not fail on this
                logger.warning("[secrets] re-sealing legacy %s failed: %s", key, exc)
        return value

    def delete(self, key: str) -> bool:
        with self._lock:
            data = self._load()
            if key not in data:
                return False
            del data[key]
            self._save(data)
        return True


# ── the store facade (backend + names-only index) ────────────────────────────

_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class SecretStore:
    def __init__(self, data_dir: Optional[str] = None, backend=None):
        if data_dir is None:              # the data dir, never a cwd-relative "data/"
            from namma_agent.config import data_dir as _data_dir  # noqa: PLC0415
            data_dir = str(_data_dir())
        self._dir = Path(data_dir)
        self._index_path = self._dir / "secrets.index.json"
        self._index_lock = threading.Lock()
        # NAMMA_VAULT_BACKEND=file forces the file vault (the test suite sets it so
        # no run can read or write the OS credential store the real app uses).
        forced_file = os.environ.get("NAMMA_VAULT_BACKEND", "").strip().lower() == "file"
        if backend is not None:
            self._backend = backend
        elif forced_file:
            self._backend = FileBackend(self._dir / "secrets.vault.json")
        elif CredManBackend.available():
            self._backend = CredManBackend()
        elif KeyringBackend.available():
            try:
                self._backend = KeyringBackend()
            except Exception:  # noqa: BLE001 — keyring import quirks → file
                self._backend = FileBackend(self._dir / "secrets.vault.json")
        else:
            self._backend = FileBackend(self._dir / "secrets.vault.json")

    @property
    def backend(self) -> str:
        return self._backend.name

    # -- index (names only — never values) ---------------------------------

    def names(self) -> list[str]:
        try:
            return sorted(json.loads(self._index_path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return []

    def _index_update(self, key: str, present: bool) -> None:
        with self._index_lock:
            names = set(self.names())
            (names.add if present else names.discard)(key)
            self._index_path.parent.mkdir(parents=True, exist_ok=True)
            self._index_path.write_text(json.dumps(sorted(names)), encoding="utf-8")

    # -- operations ---------------------------------------------------------

    def set(self, key: str, value: str) -> bool:
        key, value = (key or "").strip(), (value or "").strip()
        if not _NAME_RE.match(key) or not value:
            return False
        ok = False
        try:
            ok = self._backend.set(key, value)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[secrets] set %s failed on %s: %s", key, self.backend, exc)
        if ok:
            self._index_update(key, True)
            refresh_redaction()
        return ok

    def get(self, key: str) -> Optional[str]:
        try:
            return self._backend.get((key or "").strip())
        except Exception as exc:  # noqa: BLE001
            logger.warning("[secrets] get %s failed on %s: %s", key, self.backend, exc)
            return None

    def delete(self, key: str) -> bool:
        try:
            ok = self._backend.delete((key or "").strip())
        except Exception as exc:  # noqa: BLE001
            logger.warning("[secrets] delete %s failed on %s: %s", key, self.backend, exc)
            ok = False
        self._index_update(key, False)  # index drops it even if the backend already had
        refresh_redaction()
        return ok


_STORE: Optional[SecretStore] = None
_STORE_LOCK = threading.Lock()


def get_store() -> SecretStore:
    """The process-wide vault (created on first use)."""
    global _STORE
    with _STORE_LOCK:
        if _STORE is None:
            _STORE = SecretStore()
        return _STORE


def set_store(store: Optional[SecretStore]) -> None:
    """Inject/replace the singleton (tests; service boot with a data dir)."""
    global _STORE
    with _STORE_LOCK:
        _STORE = store
    refresh_redaction()


# ── boot bridge + opt-in migration ───────────────────────────────────────────

#: Typed-vault entries (core/vault.py) share the store as NAMMA_VAULT_<24 hex>. They
#: are not environment secrets: never bridged into os.environ, never listed as names.
#: The exact shape matters — a user's own ``VAULT_TOKEN`` (HashiCorp Vault) is an
#: ordinary secret.
VAULT_PREFIX = "NAMMA_VAULT_"
_VAULT_NAME = re.compile(r"^NAMMA_VAULT_[0-9A-F]{24}$")
#: Connector tokens (Phase 18, core/connectors/tokens.py) share the store the same
#: way, as NAMMA_CONN_<24 hex>: sealed, never bridged, never listed, masked by name.
CONN_PREFIX = "NAMMA_CONN_"
_CONN_NAME = re.compile(r"^NAMMA_CONN_[0-9A-F]{24}$")


def is_vault_entry(name: str) -> bool:
    """A typed-vault entry or a connector token: internal blobs, not env secrets."""
    name = str(name or "")
    return bool(_VAULT_NAME.match(name) or _CONN_NAME.match(name))


def bridge_env() -> list[str]:
    """Load vault values into ``os.environ`` (only where unset/blank), so
    providers and channels keep reading env vars unchanged. Returns the names
    bridged. Called once at service boot."""
    store = get_store()
    bridged = []
    for name in store.names():
        if is_vault_entry(name):
            continue  # typed-vault entries never enter the environment (17.5)
        if os.environ.get(name, "").strip():
            continue  # a live env var wins — never silently overridden
        value = store.get(name)
        if value:
            try:
                os.environ[name] = value
            except ValueError as exc:  # e.g. embedded NUL — never take boot down
                logger.warning("[secrets] skipped %s: unusable value (%s)", name, exc)
                continue
            bridged.append(name)
    if bridged:
        logger.info("[secrets] bridged %d vault secret(s) into the environment",
                    len(bridged))
    refresh_redaction()
    return bridged


def migrate_env_file(env_path: Optional[str] = None, scrub: bool = False) -> dict:
    """Opt-in: copy secret-looking ``KEY=value`` entries from ``.env`` into the
    vault. With ``scrub=True`` the migrated values are BLANKED in ``.env``
    (the file keeps its keys as documentation; the vault + boot bridge serve
    the values from then on). Returns {migrated, skipped, backend, scrubbed}."""
    from namma_agent.config import _REPO_ROOT  # noqa: PLC0415 — avoid cycle at import time

    path = Path(env_path) if env_path else _REPO_ROOT / ".env"
    store = get_store()
    migrated, skipped = [], []
    if not path.exists():
        return {"migrated": [], "skipped": [], "backend": store.backend,
                "scrubbed": False, "error": f"{path} does not exist"}
    lines = path.read_text(encoding="utf-8").splitlines()
    out_lines = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key, _, value = stripped.partition("=")
            key, value = key.strip(), value.strip().strip("'\"")
            if value and _SECRET_NAME_RE.search(key):
                if store.set(key, value):
                    migrated.append(key)
                    os.environ.setdefault(key, value)
                    if scrub:
                        out_lines.append(f"{key}=")  # key stays as documentation
                        continue
                else:
                    skipped.append(key)
        out_lines.append(line)
    if scrub and migrated:
        path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    refresh_redaction()
    return {"migrated": migrated, "skipped": skipped, "backend": store.backend,
            "scrubbed": bool(scrub and migrated)}


def is_secret_name(key: str) -> bool:
    """True for env-var names that hold credentials (keys, tokens, webhooks)."""
    return bool(_SECRET_NAME_RE.search(key or ""))


def save_settings_env(updates: dict) -> dict:
    """Persist env values edited in Settings (PROGRESS.md Phase 2, config truth).

    Secret-looking names go to the vault and the live environment; their stale
    copy in ``.env`` (if any) is removed so it can't shadow the vault at the next
    boot. Everything else — and any secret the vault fails to store — goes to
    ``.env`` as before. An empty value clears the key from both places.
    Returns ``{"vault": [...], "env": [...]}`` (names only). Raises ValueError
    on a bad name or a value with a line break (same rules as ``.env``)."""
    from namma_agent.config import remove_env_values, set_env_values  # noqa: PLC0415

    store = get_store()
    to_env: dict = {}
    vaulted: list[str] = []
    for key, value in (updates or {}).items():
        key = str(key).strip()
        value = "" if value is None else str(value)
        if not _NAME_RE.match(key):
            raise ValueError(f"invalid environment variable name: {key!r}")
        if "\n" in value or "\r" in value or "\x00" in value:
            raise ValueError(f"value for {key} contains a line break or NUL")
        if is_secret_name(key) and value.strip():
            if store.set(key, value):
                os.environ[key] = value.strip()
                vaulted.append(key)
                continue
            logger.warning("[secrets] vault refused %s — falling back to .env", key)
        elif is_secret_name(key) and key in store.names():
            store.delete(key)                    # cleared in Settings → gone everywhere
        to_env[key] = value
    if vaulted:
        remove_env_values(vaulted)
    written = set_env_values(to_env) if to_env else []
    refresh_redaction()
    return {"vault": vaulted, "env": written}


# ── redaction ────────────────────────────────────────────────────────────────

#: Env-var names that look like credentials. WEBHOOK covers Slack/Discord URLs
#: (the path IS the secret); the 8-char floor stops "true"/"8000" masking.
_SECRET_NAME_RE = re.compile(r"(TOKEN|SECRET|API_?KEY|PASSWORD|PASSWD|WEBHOOK)",
                             re.IGNORECASE)
_MIN_SECRET_LEN = 8

# Reentrant: building the map reads the vault, and a vault read may LOG (e.g.
# "cannot decode X"), whose RedactingFilter calls back into _redaction_map on
# the same thread. A plain Lock deadlocked the whole process there.
_red_lock = threading.RLock()
_red_building = False  # guarded by _red_lock; a nested call gets the old cache
_red_cache: list[tuple[str, str]] = []  # (value, name), longest value first
_red_built_at = 0.0
_RED_TTL = 60.0


def refresh_redaction() -> None:
    """Drop the cached value→name map (vault/env changed); rebuilt lazily."""
    global _red_built_at
    with _red_lock:
        _red_built_at = 0.0


def _redaction_map() -> list[tuple[str, str]]:
    global _red_built_at, _red_cache, _red_building
    with _red_lock:
        now = time.time()
        if _red_building or now - _red_built_at < _RED_TTL:
            return _red_cache
        _red_building = True
        try:
            _red_cache = _build_redaction_map()
            _red_built_at = now
        finally:
            _red_building = False
        return _red_cache


def _build_redaction_map() -> list[tuple[str, str]]:
    found: dict[str, str] = {}
    for name, value in os.environ.items():
        value = (value or "").strip()
        if _SECRET_NAME_RE.search(name) and len(value) >= _MIN_SECRET_LEN:
            found.setdefault(value, name)
    store = _STORE  # only consult an already-built vault — no I/O storms
    if store is not None:
        for name in store.names():
            if is_vault_entry(name):
                continue  # masked per field below, as their handles
            value = store.get(name) or ""
            if len(value) >= _MIN_SECRET_LEN:
                found.setdefault(value, name)
    # Phase 17.5: typed-vault values (passwords, card numbers, code seeds,
    # cookies) are masked as their handle — page text, OCR, tool results, logs.
    try:
        from namma_agent.core.vault import current_vault
        vault = current_vault()
        if vault is not None:
            for value, handle in vault.redaction_pairs():
                found[value] = handle
    except Exception:  # noqa: BLE001 — masking must never break a tool call
        pass
    # Phase 18: connector access and refresh tokens, masked as connector:<id>/<account>.
    try:
        from namma_agent.core.connectors.tokens import current_tokens
        tokens = current_tokens()
        if tokens is not None:
            for value, label in tokens.redaction_pairs():
                found[value] = label
    except Exception:  # noqa: BLE001
        pass
    # Longest values first, so a secret containing another masks cleanly.
    return sorted(found.items(), key=lambda kv: -len(kv[0]))


def redact(text: str) -> str:
    """Mask every known secret value in ``text`` as ``***NAME***``. Cheap when
    nothing matches; safe on empty/None."""
    if not text:
        return text
    for value, name in _redaction_map():
        if value in text:
            text = text.replace(value, f"***{name}***")
    return text


class RedactingFilter:
    """A logging filter masking secrets in every record that passes through."""

    def filter(self, record) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001 — never break logging
            return True
        cleaned = redact(message)
        if cleaned != message:
            record.msg = cleaned
            record.args = ()
        return True


# Arm the log-redaction filter the moment the secrets machinery loads (the
# service imports this module at boot). Idempotent across re-imports.
if not any(isinstance(f, RedactingFilter) for f in logger.filters):
    logger.addFilter(RedactingFilter())
