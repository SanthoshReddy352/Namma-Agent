"""Plugin bundles (Phase 18.11): one file that adds skills, connectors, MCP servers,
tools and hooks together, built on the skills marketplace (``core/skill_market.py``).

A bundle is JSON, format ``namma-plugin/1``::

    {"format": "namma-plugin/1", "name": "strava-coach", "version": "1.0.0",
     "description": "...", "author": "...", "homepage": "https://...",
     "skills":      [{"name": "training-plan", "files": {"SKILL.md": "---\\nname: ..."}}],
     "connectors":  [{<a connectors.custom[] definition: no secrets>}],
     "mcp_servers": [{"name": "...", "url": "https://..."}],
     "tools":       [{"file": "strava_zones.py", "code": "def register(registry): ..."}],
     "hooks":       [{"file": "log_runs.py", "code": "def post_tool(name, args, result): ..."}],
     "signature":   {"alg": "ed25519", "public_key": "<base64>", "sig": "<base64>"}}

Install is always two steps. ``preview`` returns what the bundle would do, in plain
words (the permission prompt), the signature status and a ``digest``; ``install`` only
proceeds with that exact digest, so the user approves the bundle they saw.

Safety:
* the signature covers the whole manifest. A bad signature is refused. A valid one from
  a key in ``plugins.trusted_keys`` is "trusted"; anything else is shown as unverified;
* skills land disabled (as marketplace installs do), connectors go through the same
  checks as a custom connector, MCP servers are added like any other;
* tools and hooks are Python that runs inside the assistant with its privileges. The
  prompt says so first, in those words, and names every file;
* a bundle never overwrites a file it didn't install itself;
* bundles can't ship web UI code: script inside the web UI would run with the user's
  session, so UI comes from the built-in cards only.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any, Optional

FORMAT = "namma-plugin/1"
MAX_BYTES = 2 * 1024 * 1024
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_PYFILE = re.compile(r"^[a-z][a-z0-9_]{0,40}\.py$")
_KINDS = ("skills", "connectors", "mcp_servers", "tools", "hooks")


class PluginError(RuntimeError):
    pass


def canonical(manifest: dict) -> bytes:
    body = {k: v for k, v in manifest.items() if k != "signature"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def digest(bundle: dict) -> str:
    return hashlib.sha256(json.dumps(bundle, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False).encode("utf-8")).hexdigest()


def key_id(public_key_b64: str) -> str:
    try:
        raw = base64.b64decode(public_key_b64, validate=True)
    except (ValueError, TypeError):
        return ""
    return hashlib.sha256(raw).hexdigest()[:16]


def sign(manifest: dict, private_key_raw: bytes) -> dict:
    """Sign a bundle (for authors and tests). Needs the ``cryptography`` package."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    key = Ed25519PrivateKey.from_private_bytes(private_key_raw)
    pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    out = {k: v for k, v in manifest.items() if k != "signature"}
    out["signature"] = {"alg": "ed25519", "public_key": base64.b64encode(pub).decode(),
                        "sig": base64.b64encode(key.sign(canonical(out))).decode()}
    return out


def verify(bundle: dict, trusted_keys: list) -> dict:
    """{"status": trusted | signed | unsigned | invalid | unverifiable, "key_id", "signer"}."""
    sig = bundle.get("signature")
    if not sig:
        return {"status": "unsigned", "key_id": "", "signer": ""}
    if not isinstance(sig, dict) or sig.get("alg") != "ed25519":
        return {"status": "invalid", "key_id": "", "signer": "", "error": "unknown signature type"}
    pub_b64, kid = str(sig.get("public_key") or ""), key_id(str(sig.get("public_key") or ""))
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError:
        return {"status": "unverifiable", "key_id": kid, "signer": "",
                "error": "install the 'cryptography' package to check signatures"}
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(pub_b64, validate=True)).verify(
            base64.b64decode(str(sig.get("sig") or ""), validate=True), canonical(bundle))
    except (InvalidSignature, ValueError, TypeError):
        return {"status": "invalid", "key_id": kid, "signer": "", "error": "the signature doesn't match"}
    for t in trusted_keys or []:
        tk = t.get("key") if isinstance(t, dict) else str(t)
        if tk and key_id(tk) == kid:
            return {"status": "trusted", "key_id": kid,
                    "signer": (t.get("name") if isinstance(t, dict) else "") or kid}
    return {"status": "signed", "key_id": kid, "signer": ""}


def _host(url: str) -> str:
    from urllib.parse import urlparse
    return urlparse(str(url or "")).hostname or ""


def analyse(bundle: Any, *, trusted_keys: Optional[list] = None, registry=None,
            existing_skills: Optional[set] = None, installed: Optional[dict] = None,
            user_dirs: Optional[dict] = None) -> dict:
    """The preview: contents, signature, risks and the permission list."""
    from namma_agent.core import skill_market
    from namma_agent.core.docscan import scan_text
    errors, warnings, perms = [], [], []
    if not isinstance(bundle, dict) or bundle.get("format") != FORMAT:
        return {"ok": False, "errors": [f"not a {FORMAT} bundle"], "warnings": [], "permissions": []}
    if len(json.dumps(bundle)) > MAX_BYTES:
        return {"ok": False, "errors": ["the bundle is over 2 MB"], "warnings": [], "permissions": []}
    name = str(bundle.get("name") or "")
    if not _NAME.match(name):
        errors.append("'name' must be lowercase letters, digits and hyphens")
    unknown = sorted(set(bundle) - {"format", "name", "version", "description", "author", "homepage",
                                    "signature", *_KINDS})
    if unknown:
        errors.append("unsupported sections: " + ", ".join(unknown)
                      + (" (bundles can't ship web UI code)" if any("ui" in u or "card" in u for u in unknown) else ""))
    sig = verify(bundle, trusted_keys or [])
    if sig["status"] == "invalid":
        errors.append("signature check failed: " + sig.get("error", ""))
    owned = (installed or {}).get(name, {}).get("files", {}) if installed else {}

    code_files = []
    for kind in ("tools", "hooks"):
        for item in bundle.get(kind) or []:
            f = str((item or {}).get("file") or "")
            code = str((item or {}).get("code") or "")
            if not _PYFILE.match(f):
                errors.append(f"{kind}: bad file name {f!r} (lowercase, ending in .py)")
                continue
            if kind == "tools" and "def register(" not in code:
                errors.append(f"tools/{f} must define register(registry)")
            d = (user_dirs or {}).get(kind)
            if d and (Path(d) / f).exists() and f not in owned.get(kind, []):
                errors.append(f"{kind}/{f} already exists and isn't from this plugin; not overwriting it")
            code_files.append(f"{kind}/{f}")
    if code_files:
        who = {"trusted": f"signed by {sig['signer']}", "signed": "signed by a key you haven't trusted",
               "unsigned": "unsigned", "unverifiable": "with a signature this install can't check"}.get(
            sig["status"], "")
        perms.append(f"Runs Python code inside the assistant with its full access ({who}): "
                     + ", ".join(code_files) + ". Read it before approving.")
        if sig["status"] != "trusted":
            warnings.append("contains code from an unverified author")

    skills_out = []
    for s in bundle.get("skills") or []:
        files = {str(k): str(v).encode("utf-8") for k, v in ((s or {}).get("files") or {}).items()}
        bad = [k for k in files if k.startswith(("/", "\\")) or ".." in k.split("/")]
        if bad or "SKILL.md" not in files:
            errors.append(f"skill {s.get('name')!r}: needs SKILL.md and relative paths only")
            continue
        info = skill_market.analyse(files, f"plugin:{name}", registry, existing_skills)
        if not info["ok"]:
            errors.extend(f"skill {info.get('name') or '?'}: {e}" for e in info["errors"])
            continue
        skills_out.append(info)
        warnings.extend(f"skill {info['name']}: {w}" for w in info["warnings"])
        perms.append(f"Adds the skill '{info['name']}' (off until you turn it on).")

    from namma_agent.core.connectors.spec import AuthSpec, SpecError
    for c in bundle.get("connectors") or []:
        try:
            spec = AuthSpec.from_dict(dict(c or {}), custom=True)
        except (SpecError, TypeError, ValueError) as exc:
            errors.append(f"connector {(c or {}).get('id')!r}: {exc}")
            continue
        hosts = sorted(set(spec.endpoint_hosts()))
        perms.append(f"Adds the connector '{spec.title}', signing in at {_host(spec.authorize_url) or '—'} "
                     f"and calling {', '.join(hosts) or _host(spec.api_base)}. Check these belong to the service.")

    for m in bundle.get("mcp_servers") or []:
        m = m or {}
        if not re.match(r"^[a-z0-9][a-z0-9_-]{0,40}$", str(m.get("name") or "")):
            errors.append(f"MCP server: bad name {m.get('name')!r}")
            continue
        if m.get("command"):
            cmd = " ".join(str(x) for x in (m["command"] if isinstance(m["command"], list) else [m["command"]]))
            perms.append(f"Adds the MCP server '{m['name']}', which runs a program on this machine: {cmd[:200]}")
            warnings.append(f"MCP server {m['name']} runs a local command")
        elif str(m.get("url") or "").startswith("https://"):
            perms.append(f"Adds the remote MCP server '{m['name']}' at {_host(m['url'])}.")
        else:
            errors.append(f"MCP server {m['name']}: needs an https url or a command")

    report = scan_text(" ".join(str(x.get("code") or "") for k in ("tools", "hooks")
                                for x in (bundle.get(k) or []) if isinstance(x, dict))
                       + " " + str(bundle.get("description") or ""))
    if report.flagged:
        warnings.append("prompt-injection screen flagged this bundle: " + "; ".join(report.reasons))
    if not any(bundle.get(k) for k in _KINDS):
        errors.append("the bundle is empty")
    return {"ok": not errors, "name": name, "version": str(bundle.get("version") or ""),
            "description": " ".join(str(bundle.get("description") or "").split())[:500],
            "author": str(bundle.get("author") or ""), "homepage": str(bundle.get("homepage") or ""),
            "signature": sig, "permissions": perms, "warnings": warnings, "errors": errors,
            "skills": [{"name": s["name"], "description": s["description"], "scripts": s["scripts"]}
                       for s in skills_out],
            "code": {k: [{"file": x.get("file"), "code": str(x.get("code") or "")[:20000]}
                         for x in (bundle.get(k) or []) if isinstance(x, dict)] for k in ("tools", "hooks")},
            "digest": digest(bundle), "reinstall": name in (installed or {})}


class PluginManager:
    """Installs bundles for a running service. ``dirs`` names the user folders:
    {"skills", "tools", "hooks", "plugins"}."""

    def __init__(self, service, dirs: dict):
        self.svc, self.dirs = service, {k: Path(v).expanduser() for k, v in dirs.items()}

    # -- state -------------------------------------------------------------------

    def _record_path(self, name: str) -> Path:
        return self.dirs["plugins"] / f"{name}.json"

    def installed(self) -> dict:
        out = {}
        d = self.dirs["plugins"]
        for p in sorted(d.glob("*.json")) if d.is_dir() else []:
            try:
                rec = json.loads(p.read_text(encoding="utf-8"))
                out[rec["name"]] = rec
            except (OSError, ValueError, KeyError):
                continue
        return out

    def _trusted(self) -> list:
        return list(((self.svc.config or {}).get("plugins") or {}).get("trusted_keys") or [])

    def _skill_names(self) -> set:
        sk = getattr(self.svc, "skills", None)
        return {s.name.lower() for s in sk.all()} if sk else set()

    # -- the two steps -------------------------------------------------------------

    def preview(self, bundle: Any) -> dict:
        return analyse(bundle, trusted_keys=self._trusted(), registry=getattr(self.svc, "registry", None),
                       existing_skills=self._skill_names(), installed=self.installed(),
                       user_dirs={"tools": self.dirs["tools"], "hooks": self.dirs["hooks"]})

    def install(self, bundle: Any, approved_digest: str) -> dict:
        info = self.preview(bundle)
        if not info["ok"]:
            return info
        if not approved_digest or approved_digest != info["digest"]:
            return {**info, "ok": False, "needs_approval": True,
                    "errors": ["approve the permissions shown in the preview first"]}
        name, done = info["name"], {k: [] for k in _KINDS}
        old = self.installed().get(name)
        if old:
            self.uninstall(name)
        try:
            self._install_parts(bundle, done)
        except Exception as exc:  # noqa: BLE001 — roll back what landed, then report
            self._remove_parts(done)
            return {**info, "ok": False, "errors": [f"install failed and was rolled back: {exc}"]}
        self.dirs["plugins"].mkdir(parents=True, exist_ok=True)
        rec = {"name": name, "version": info["version"], "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "signature": info["signature"], "digest": info["digest"], "files": done}
        self._record_path(name).write_text(json.dumps(rec, indent=1), encoding="utf-8")
        return {**info, "installed": done, "restart_needed": bool(done["hooks"])}

    def _install_parts(self, bundle: dict, done: dict) -> None:
        from namma_agent.core import skill_market
        svc = self.svc
        for s in bundle.get("skills") or []:
            files = {k: str(v).encode("utf-8") for k, v in s["files"].items()}
            meta = skill_market.analyse(files, "plugin", None, None)
            target = self.dirs["skills"] / meta["name"]
            if target.exists():
                import shutil
                shutil.rmtree(target)
            for rel, data in files.items():
                dest = target / skill_market._safe_rel(rel)
                if target.resolve() not in dest.resolve().parents:
                    raise PluginError(f"unsafe path in skill: {rel!r}")
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)
            done["skills"].append(meta["name"])
        if done["skills"] and getattr(svc, "skills", None) is not None:
            svc.skills.reload()
            for n in done["skills"]:
                svc.skills.set_enabled(n, False)
            from namma_agent.config import update_config
            svc._replace_config(update_config({"skills": {"disabled": svc.skills.disabled_names()}}))
        for c in bundle.get("connectors") or []:
            r = svc.connector_save_custom(dict(c), from_docs=True, confirmed=True)
            if not r.get("ok"):
                raise PluginError(f"connector {c.get('id')}: {r.get('error')}")
            done["connectors"].append(str(c.get("id")))
        for m in bundle.get("mcp_servers") or []:
            r = svc.mcp_add_server(dict(m), replace=False)
            if isinstance(r, dict) and r.get("ok") is False:
                why = r.get("error") or "; ".join(str(e.get("message") if isinstance(e, dict) else e)
                                                  for e in r.get("errors") or [])
                raise PluginError(f"MCP server {m.get('name')}: {why}")
            done["mcp_servers"].append(str(m["name"]))
        for kind in ("tools", "hooks"):
            for item in bundle.get(kind) or []:
                d = self.dirs[kind]
                d.mkdir(parents=True, exist_ok=True)
                (d / item["file"]).write_text(str(item["code"]), encoding="utf-8")
                done[kind].append(item["file"])
                if kind == "tools" and getattr(svc, "registry", None) is not None:
                    from namma_agent.tools.authoring import _load_user_tool
                    _load_user_tool(d / item["file"], svc.registry)

    def _remove_parts(self, files: dict) -> None:
        import shutil
        svc = self.svc
        for n in files.get("skills") or []:
            shutil.rmtree(self.dirs["skills"] / n, ignore_errors=True)
        if files.get("skills") and getattr(svc, "skills", None) is not None:
            svc.skills.reload()
        for cid in files.get("connectors") or []:
            try:
                svc.connector_delete_custom(cid)
            except Exception:  # noqa: BLE001
                pass
        for n in files.get("mcp_servers") or []:
            try:
                svc.mcp_remove_server(n)
            except Exception:  # noqa: BLE001
                pass
        for kind in ("tools", "hooks"):
            for f in files.get(kind) or []:
                (self.dirs[kind] / f).unlink(missing_ok=True)

    def uninstall(self, name: str) -> dict:
        rec = self.installed().get(name)
        if rec is None:
            return {"ok": False, "error": f"no plugin named {name!r}"}
        self._remove_parts(rec.get("files") or {})
        self._record_path(name).unlink(missing_ok=True)
        return {"ok": True, "removed": rec.get("files"),
                "restart_needed": bool((rec.get("files") or {}).get("tools") or (rec.get("files") or {}).get("hooks"))}


def connector_bundle(defn: dict, *, name: str = "", description: str = "") -> dict:
    """18.13: a custom connector shared as a plugin bundle (no secrets inside)."""
    cid = str(defn.get("id") or "connector")
    clean = {k: v for k, v in defn.items() if k not in ("custom",)}
    return {"format": FORMAT, "name": (name or f"{cid}-connector").lower().replace("_", "-")[:64],
            "version": "1.0.0", "description": description or f"The {defn.get('title') or cid} connector.",
            "connectors": [clean]}
