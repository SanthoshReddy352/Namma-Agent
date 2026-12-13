"""Curated MCP server catalogue + install-from-URL (Phase 5).

A *preset* is a well-known server with a small form: ``params`` the user fills
in (folders, a repo path, GitHub toolsets …) and ``secrets`` that go to the
vault and are referenced as ``${ENV_NAME}`` — never written into the config.
:func:`build_from_preset` turns a preset + answers into a validated server entry.

2026-11-27: widened to the servers Hermes Agent, Claude Code and Codex users
reach for most (docs, search, code hosting, databases, cloud, browsers,
productivity). Presets beyond the original eleven are declarative: a ``spec``
with ``url`` + ``headers`` (remote) or ``command`` + ``env`` (local); ``{param}``
in a string is replaced by that param and ``${SECRET}`` stays a vault reference.
Anything not listed is still set up from the official MCP Registry, a URL, or a
pasted config (setup mode finds it; see core/setup_tree.py).
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from typing import Any

from namma_agent.mcp.config import import_servers, validate_servers

#: GitHub MCP toolsets (github/github-mcp-server). "default" = the server's own set.
GITHUB_TOOLSETS = ["context", "repos", "issues", "pull_requests", "users", "actions",
                   "code_security", "dependabot", "discussions", "gists", "notifications",
                   "orgs", "projects", "secret_protection", "security_advisories",
                   "stargazers", "experiments"]
GITHUB_DEFAULT_TOOLSETS = ["context", "repos", "issues", "pull_requests", "users"]

_GH_TOKEN = {"env": "GITHUB_PERSONAL_ACCESS_TOKEN", "label": "GitHub personal access token",
             "url": "https://github.com/settings/personal-access-tokens/new",
             "help": "Fine-grained token; grant only the repositories and scopes you need.",
             "required": True}
_GH_PARAMS = [
    {"key": "toolsets", "label": "Toolsets", "type": "multi", "options": GITHUB_TOOLSETS,
     "default": GITHUB_DEFAULT_TOOLSETS,
     "help": "Fewer toolsets = fewer tools in every prompt (cheaper, more accurate)."},
    {"key": "read_only", "label": "Read-only", "type": "bool", "default": True,
     "help": "Only tools that read — no issues, PRs or pushes on your behalf."},
]

PRESETS: list[dict] = [
    {"id": "filesystem", "title": "Filesystem", "category": "files", "runtime": "npx",
     "description": "Read and write files inside folders you choose (and only those).",
     "params": [{"key": "folders", "label": "Allowed folders", "type": "paths",
                 "required": True, "help": "One or more folders the server may access."}],
     "secrets": []},
    {"id": "git", "title": "Git", "category": "code", "runtime": "uvx",
     "description": "Inspect a local git repository: status, log, diff, branches, commits.",
     "params": [{"key": "repository", "label": "Repository folder", "type": "path",
                 "required": True}],
     "secrets": []},
    {"id": "github", "title": "GitHub (hosted)", "category": "code", "runtime": "http",
     "description": "GitHub's hosted MCP server: repos, issues, PRs, Actions. No install.",
     "params": _GH_PARAMS, "secrets": [_GH_TOKEN]},
    {"id": "github-docker", "title": "GitHub (local, Docker)", "category": "code",
     "runtime": "docker",
     "description": "The same GitHub server run locally in Docker (works with GitHub "
                    "Enterprise and offline-only policies).",
     "params": _GH_PARAMS, "secrets": [_GH_TOKEN]},
    {"id": "fetch", "title": "Fetch", "category": "web", "runtime": "uvx",
     "description": "Fetch a web page and convert it to Markdown.",
     "params": [], "secrets": []},
    {"id": "context7", "title": "Context7 docs", "category": "code", "runtime": "http",
     "description": "Up-to-date library and framework documentation for coding questions.",
     "params": [],
     "secrets": [{"env": "CONTEXT7_API_KEY", "label": "Context7 API key (optional)",
                  "url": "https://context7.com/dashboard", "required": False,
                  "help": "Works without a key at lower rate limits."}]},
    {"id": "playwright", "title": "Playwright browser", "category": "web", "runtime": "npx",
     "description": "Drive a real browser (navigate, click, fill forms) via accessibility "
                    "snapshots.",
     "params": [], "secrets": []},
    {"id": "time", "title": "Time zones", "category": "utility", "runtime": "uvx",
     "description": "Current time and time-zone conversion.",
     "params": [], "secrets": []},
    {"id": "sqlite", "title": "SQLite", "category": "data", "runtime": "uvx",
     "description": "Query and inspect a SQLite database file.",
     "params": [{"key": "db_path", "label": "Database file", "type": "path", "required": True}],
     "secrets": []},
    {"id": "sequential-thinking", "title": "Sequential thinking", "category": "utility",
     "runtime": "npx",
     "description": "A scratchpad tool for step-by-step problem solving.",
     "params": [], "secrets": []},
    {"id": "docker-gateway", "title": "Docker MCP Toolkit", "category": "utility",
     "runtime": "docker",
     "description": "Every server you enabled in Docker Desktop's MCP Toolkit, through "
                    "one gateway.",
     "params": [], "secrets": []},
]


def _sec(env: str, label: str, url: str, required: bool = True, help_: str = "") -> dict:
    return {"env": env, "label": label, "url": url, "required": required, **({"help": help_} if help_ else {})}


#: Declarative presets (2026-11-27). Remote servers with no key first, then keyed
#: remote ones, then local packages. Phase 18.2 adds the OAuth-only remote servers
#: (``"auth": "oauth"``): they get a "Sign in" button and the Connector Hub holds
#: their token. Servers that need a pre-registered app (GitHub's and Slack's hosted
#: MCP, no dynamic client registration) keep their token-based presets.
SPEC_PRESETS: list[dict] = [
    # ── docs & knowledge (remote, no key) ──
    {"id": "deepwiki", "title": "DeepWiki", "category": "docs", "runtime": "http",
     "description": "Ask questions about any public GitHub repository's code and docs.",
     "params": [], "secrets": [], "spec": {"url": "https://mcp.deepwiki.com/mcp"}},
    {"id": "microsoft-learn", "title": "Microsoft Learn docs", "category": "docs", "runtime": "http",
     "description": "Search and read official Microsoft and Azure documentation.",
     "params": [], "secrets": [], "spec": {"url": "https://learn.microsoft.com/api/mcp"}},
    {"id": "cloudflare-docs", "title": "Cloudflare docs", "category": "docs", "runtime": "http",
     "description": "Search Cloudflare's developer documentation.",
     "params": [], "secrets": [], "spec": {"url": "https://docs.mcp.cloudflare.com/mcp"}},
    {"id": "aws-docs", "title": "AWS documentation", "category": "docs", "runtime": "uvx",
     "description": "Search and read AWS documentation (AWS Labs server).",
     "params": [], "secrets": [], "spec": {"command": ["uvx", "awslabs.aws-documentation-mcp-server@latest"]}},
    {"id": "huggingface", "title": "Hugging Face", "category": "docs", "runtime": "http",
     "description": "Search models, datasets, Spaces and papers on the Hugging Face Hub.",
     "params": [], "secrets": [_sec("HF_TOKEN", "Hugging Face token (optional)",
                                    "https://huggingface.co/settings/tokens", False,
                                    "Works without a token; a token raises limits and reaches private repos.")],
     "spec": {"url": "https://huggingface.co/mcp", "headers": {"Authorization": "Bearer ${HF_TOKEN}"}}},
    # ── web search & scraping ──
    {"id": "brave-search", "title": "Brave Search", "category": "web", "runtime": "npx",
     "description": "Web, news and image search through the Brave Search API.",
     "params": [], "secrets": [_sec("BRAVE_API_KEY", "Brave Search API key", "https://brave.com/search/api/")],
     "spec": {"command": ["npx", "-y", "@brave/brave-search-mcp-server"], "env": {"BRAVE_API_KEY": "${BRAVE_API_KEY}"}}},
    {"id": "exa", "title": "Exa search", "category": "web", "runtime": "npx",
     "description": "Neural web search, code search and page contents through Exa.",
     "params": [], "secrets": [_sec("EXA_API_KEY", "Exa API key", "https://dashboard.exa.ai/api-keys")],
     "spec": {"command": ["npx", "-y", "exa-mcp-server"], "env": {"EXA_API_KEY": "${EXA_API_KEY}"}}},
    {"id": "tavily", "title": "Tavily search", "category": "web", "runtime": "npx",
     "description": "Search, extract and crawl the web through Tavily.",
     "params": [], "secrets": [_sec("TAVILY_API_KEY", "Tavily API key", "https://app.tavily.com/home")],
     "spec": {"command": ["npx", "-y", "tavily-mcp@latest"], "env": {"TAVILY_API_KEY": "${TAVILY_API_KEY}"}}},
    {"id": "firecrawl", "title": "Firecrawl", "category": "web", "runtime": "npx",
     "description": "Scrape, crawl and extract structured data from websites.",
     "params": [], "secrets": [_sec("FIRECRAWL_API_KEY", "Firecrawl API key", "https://www.firecrawl.dev/app/api-keys")],
     "spec": {"command": ["npx", "-y", "firecrawl-mcp"], "env": {"FIRECRAWL_API_KEY": "${FIRECRAWL_API_KEY}"}}},
    {"id": "chrome-devtools", "title": "Chrome DevTools", "category": "web", "runtime": "npx",
     "description": "Drive and inspect a real Chrome: performance traces, network, console, DOM.",
     "params": [], "secrets": [], "spec": {"command": ["npx", "-y", "chrome-devtools-mcp@latest"], "connect_timeout": 180}},
    # ── code & dev platforms ──
    {"id": "sentry", "title": "Sentry", "category": "code", "runtime": "npx",
     "description": "Look up Sentry issues, events and releases.",
     "params": [], "secrets": [_sec("SENTRY_ACCESS_TOKEN", "Sentry user auth token",
                                    "https://sentry.io/settings/account/api/auth-tokens/")],
     "spec": {"command": ["npx", "-y", "@sentry/mcp-server@latest"], "env": {"SENTRY_ACCESS_TOKEN": "${SENTRY_ACCESS_TOKEN}"}}},
    {"id": "supabase", "title": "Supabase", "category": "data", "runtime": "npx",
     "description": "Manage Supabase projects: tables, SQL, logs, edge functions (read-only by default).",
     "params": [], "secrets": [_sec("SUPABASE_ACCESS_TOKEN", "Supabase personal access token",
                                    "https://supabase.com/dashboard/account/tokens")],
     "spec": {"command": ["npx", "-y", "@supabase/mcp-server-supabase@latest", "--read-only"],
              "env": {"SUPABASE_ACCESS_TOKEN": "${SUPABASE_ACCESS_TOKEN}"}}},
    {"id": "stripe", "title": "Stripe", "category": "productivity", "runtime": "http",
     "description": "Query and manage Stripe customers, payments and products (use a restricted key).",
     "params": [], "secrets": [_sec("STRIPE_SECRET_KEY", "Stripe restricted API key",
                                    "https://dashboard.stripe.com/apikeys",
                                    help_="Create a restricted key with only the access you want the assistant to have.")],
     "spec": {"url": "https://mcp.stripe.com", "headers": {"Authorization": "Bearer ${STRIPE_SECRET_KEY}"}}},
    {"id": "figma", "title": "Figma (desktop app)", "category": "code", "runtime": "http",
     "description": "Design context from the Figma desktop app's Dev Mode server (enable it in Figma first).",
     "params": [], "secrets": [], "spec": {"url": "http://127.0.0.1:3845/mcp"}},
    # ── data ──
    {"id": "postgres", "title": "PostgreSQL", "category": "data", "runtime": "uvx",
     "description": "Explore schemas, run read-only SQL and get index advice (Postgres MCP Pro).",
     "params": [], "secrets": [_sec("DATABASE_URI", "PostgreSQL connection URI",
                                    "https://www.postgresql.org/docs/current/libpq-connect.html#LIBPQ-CONNSTRING",
                                    help_="postgresql://user:password@host:5432/dbname")],
     "spec": {"command": ["uvx", "postgres-mcp", "--access-mode=restricted"], "env": {"DATABASE_URI": "${DATABASE_URI}"}}},
    {"id": "mongodb", "title": "MongoDB", "category": "data", "runtime": "npx",
     "description": "Query MongoDB and Atlas databases (read-only by default).",
     "params": [], "secrets": [_sec("MDB_MCP_CONNECTION_STRING", "MongoDB connection string",
                                    "https://www.mongodb.com/docs/manual/reference/connection-string/")],
     "spec": {"command": ["npx", "-y", "mongodb-mcp-server@latest", "--readOnly"],
              "env": {"MDB_MCP_CONNECTION_STRING": "${MDB_MCP_CONNECTION_STRING}"}}},
    {"id": "airtable", "title": "Airtable", "category": "data", "runtime": "npx",
     "description": "Read and write Airtable bases, tables and records.",
     "params": [], "secrets": [_sec("AIRTABLE_API_KEY", "Airtable personal access token",
                                    "https://airtable.com/create/tokens")],
     "spec": {"command": ["npx", "-y", "airtable-mcp-server"], "env": {"AIRTABLE_API_KEY": "${AIRTABLE_API_KEY}"}}},
    # ── productivity ──
    {"id": "notion", "title": "Notion", "category": "productivity", "runtime": "npx",
     "description": "Search, read and edit Notion pages and databases shared with your integration.",
     "params": [], "secrets": [_sec("NOTION_TOKEN", "Notion integration secret",
                                    "https://www.notion.so/profile/integrations",
                                    help_="Create an internal integration, then share the pages it may use with it.")],
     "spec": {"command": ["npx", "-y", "@notionhq/notion-mcp-server"], "env": {"NOTION_TOKEN": "${NOTION_TOKEN}"}}},
    {"id": "memory", "title": "Knowledge-graph memory", "category": "utility", "runtime": "npx",
     "description": "A simple persistent knowledge graph (the reference memory server).",
     "params": [], "secrets": [], "spec": {"command": ["npx", "-y", "@modelcontextprotocol/server-memory"]}},
    {"id": "markitdown", "title": "MarkItDown", "category": "files", "runtime": "uvx",
     "description": "Convert PDFs, Office files, images and web pages to Markdown (Microsoft).",
     "params": [], "secrets": [], "spec": {"command": ["uvx", "markitdown-mcp"]}},
    # ── remote servers that sign in with OAuth (Phase 18.2) ──
    {"id": "notion-remote", "title": "Notion (sign in)", "category": "productivity",
     "runtime": "http", "auth": "oauth",
     "description": "Notion's hosted MCP server. Sign in with your Notion account; no key.",
     "params": [], "secrets": [], "spec": {"url": "https://mcp.notion.com/mcp", "auth": "oauth"}},
    {"id": "linear", "title": "Linear", "category": "productivity", "runtime": "http",
     "auth": "oauth",
     "description": "Linear issues, projects and comments. Sign in with your Linear account.",
     "params": [], "secrets": [], "spec": {"url": "https://mcp.linear.app/mcp", "auth": "oauth"}},
    {"id": "atlassian", "title": "Atlassian (Jira, Confluence)", "category": "productivity",
     "runtime": "http", "auth": "oauth",
     "description": "Jira issues and Confluence pages through Atlassian's remote MCP server.",
     "params": [], "secrets": [], "spec": {"url": "https://mcp.atlassian.com/v1/mcp", "auth": "oauth"}},
    {"id": "sentry-remote", "title": "Sentry (sign in)", "category": "code", "runtime": "http",
     "auth": "oauth",
     "description": "Sentry's hosted MCP server. Sign in with your Sentry account; no token.",
     "params": [], "secrets": [], "spec": {"url": "https://mcp.sentry.dev/mcp", "auth": "oauth"}},
    {"id": "vercel", "title": "Vercel", "category": "devops", "runtime": "http", "auth": "oauth",
     "description": "Vercel projects, deployments and logs. Sign in with your Vercel account.",
     "params": [], "secrets": [], "spec": {"url": "https://mcp.vercel.com", "auth": "oauth"}},
    # ── cloud & devops ──
    {"id": "kubernetes", "title": "Kubernetes", "category": "devops", "runtime": "npx",
     "description": "Inspect and manage Kubernetes / OpenShift resources with your kubeconfig (read-only).",
     "params": [], "secrets": [], "spec": {"command": ["npx", "-y", "kubernetes-mcp-server@latest", "--read-only"]}},
    {"id": "terraform", "title": "Terraform", "category": "devops", "runtime": "docker",
     "description": "Terraform Registry providers, modules and docs (HashiCorp server).",
     "params": [], "secrets": [], "spec": {"command": ["docker", "run", "-i", "--rm", "hashicorp/terraform-mcp-server"],
                                           "connect_timeout": 180}},
]


def _fill(value: Any, params: dict) -> Any:
    """``{param}`` → its value inside a spec (strings, lists, dicts)."""
    if isinstance(value, str):
        return re.sub(r"\{(\w+)\}", lambda m: str(params.get(m.group(1), m.group(0))), value)
    if isinstance(value, list):
        return [_fill(v, params) for v in value]
    if isinstance(value, dict):
        return {k: _fill(v, params) for k, v in value.items()}
    return value


def _spec_entry(spec: dict, params: dict, optional: frozenset = frozenset()) -> dict:
    entry = _fill(json.loads(json.dumps(spec)), params)
    if entry.get("url"):
        entry["transport"] = "http"
        # A header that only carries an OPTIONAL key that isn't saved is dropped
        # (no "Bearer " with nothing after it); required keys always stay.
        headers = {}
        for k, v in (entry.get("headers") or {}).items():
            names = re.findall(r"\$\{(\w+)\}", v)
            if names and all(n in optional and not os.environ.get(n) for n in names):
                continue
            headers[k] = v
        if headers:
            entry["headers"] = headers
        else:
            entry.pop("headers", None)
    return entry


PRESETS.extend(SPEC_PRESETS)
_BY_ID = {p["id"]: p for p in PRESETS}


def catalog() -> list[dict]:
    return [dict(p) for p in PRESETS]


def _toolsets(params: dict) -> str:
    value = params.get("toolsets")
    if isinstance(value, str):
        value = [v.strip() for v in value.split(",")]
    chosen = [v for v in (value or GITHUB_DEFAULT_TOOLSETS) if v in GITHUB_TOOLSETS or v == "all"]
    return ",".join(chosen or GITHUB_DEFAULT_TOOLSETS)


def _paths(value: Any) -> list[str]:
    if isinstance(value, str):
        value = [v for v in re.split(r"[\n;]", value) if v.strip()]
    return [str(v).strip() for v in (value or []) if str(v).strip()]


def build_from_preset(preset_id: str, params: dict | None = None, name: str = "") -> dict:
    """Server entry for a preset. Returns the :func:`validate_servers` result
    for the one server (``servers[0]`` is the entry when ``ok``)."""
    preset = _BY_ID.get(preset_id)
    if preset is None:
        return {"ok": False, "servers": [], "warnings": [],
                "errors": [{"server": preset_id, "field": "preset", "message": "unknown preset"}]}
    params = dict(params or {})
    for p in preset["params"]:
        if p.get("required") and not params.get(p["key"]):
            return {"ok": False, "servers": [], "warnings": [],
                    "errors": [{"server": preset_id, "field": p["key"],
                                "message": f"{p['label']} is required"}]}
    read_only = bool(params.get("read_only", True))
    entry: dict = {"name": name or preset_id, "preset": preset_id}
    if preset.get("spec"):
        optional = frozenset(x["env"] for x in preset.get("secrets") or [] if not x.get("required", True))
        entry.update(_spec_entry(preset["spec"], params, optional))
    elif preset_id == "filesystem":
        entry["command"] = ["npx", "-y", "@modelcontextprotocol/server-filesystem",
                            *_paths(params.get("folders"))]
    elif preset_id == "git":
        entry["command"] = ["uvx", "mcp-server-git", "--repository", str(params["repository"])]
    elif preset_id == "github":
        headers = {"Authorization": "Bearer ${GITHUB_PERSONAL_ACCESS_TOKEN}",
                   "X-MCP-Toolsets": _toolsets(params)}
        if read_only:
            headers["X-MCP-Readonly"] = "true"
        entry.update(transport="http", url="https://api.githubcopilot.com/mcp/", headers=headers)
    elif preset_id == "github-docker":
        entry["command"] = ["docker", "run", "-i", "--rm",
                            "-e", "GITHUB_PERSONAL_ACCESS_TOKEN", "-e", "GITHUB_TOOLSETS",
                            "-e", "GITHUB_READ_ONLY", "ghcr.io/github/github-mcp-server"]
        entry["env"] = {"GITHUB_PERSONAL_ACCESS_TOKEN": "${GITHUB_PERSONAL_ACCESS_TOKEN}",
                        "GITHUB_TOOLSETS": _toolsets(params),
                        "GITHUB_READ_ONLY": "1" if read_only else "0"}
        entry["connect_timeout"] = 180          # first run pulls the image
    elif preset_id == "fetch":
        entry["command"] = ["uvx", "mcp-server-fetch"]
    elif preset_id == "context7":
        entry.update(transport="http", url="https://mcp.context7.com/mcp")
        if os.environ.get("CONTEXT7_API_KEY"):          # optional key, if saved
            entry["headers"] = {"CONTEXT7_API_KEY": "${CONTEXT7_API_KEY}"}
    elif preset_id == "playwright":
        entry["command"] = ["npx", "-y", "@playwright/mcp@latest"]
        entry["connect_timeout"] = 180
    elif preset_id == "time":
        entry["command"] = ["uvx", "mcp-server-time"]
    elif preset_id == "sqlite":
        entry["command"] = ["uvx", "mcp-server-sqlite", "--db-path", str(params["db_path"])]
    elif preset_id == "sequential-thinking":
        entry["command"] = ["npx", "-y", "@modelcontextprotocol/server-sequential-thinking"]
    elif preset_id == "docker-gateway":
        entry["command"] = ["docker", "mcp", "gateway", "run"]
        entry["connect_timeout"] = 120
    return validate_servers([entry])


# ── install from a URL ───────────────────────────────────────────────────────

_MAX_FETCH = 256 * 1024


def _raw_url(url: str) -> list[str]:
    """Candidate raw URLs: a GitHub blob → raw; a bare repo → its server.json /
    mcp.json at the default branch."""
    url = url.strip()
    m = re.match(r"^https://github\.com/([^/]+)/([^/]+)/blob/(.+)$", url)
    if m:
        return [f"https://raw.githubusercontent.com/{m.group(1)}/{m.group(2)}/{m.group(3)}"]
    m = re.match(r"^https://github\.com/([^/]+)/([^/#?]+?)(?:\.git)?/?$", url)
    if m:
        base = f"https://raw.githubusercontent.com/{m.group(1)}/{m.group(2)}/HEAD"
        return [f"{base}/server.json", f"{base}/mcp.json", f"{base}/.vscode/mcp.json"]
    return [url]


def fetch_config(url: str, timeout: int = 10) -> dict:
    """Fetch an MCP config (Claude Desktop / VS Code / server.json / ours) from a
    URL and turn it into validated server entries. https only (http allowed for
    localhost); 256 KB cap; the content is data, never executed."""
    url = (url or "").strip()
    if not re.match(r"^(https://|http://(localhost|127\.0\.0\.1)[:/])", url):
        return {"ok": False, "servers": [], "warnings": [], "format": "",
                "errors": [{"server": "", "field": "url", "message": "use an https:// URL"}]}
    last_err = ""
    for candidate in _raw_url(url):
        try:
            req = urllib.request.Request(candidate, headers={"User-Agent": "Namma-Agent/2.0",
                                                             "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
                raw = resp.read(_MAX_FETCH + 1)
            if len(raw) > _MAX_FETCH:
                last_err = "file is larger than 256 KB"
                continue
            obj = json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            last_err = f"HTTP {exc.code} for {candidate}"
            continue
        except (urllib.error.URLError, OSError) as exc:
            last_err = f"couldn't reach {candidate}: {getattr(exc, 'reason', exc)}"
            continue
        except ValueError:
            last_err = f"{candidate} is not JSON"
            continue
        result = import_servers(obj)
        result["source"] = candidate
        return result
    return {"ok": False, "servers": [], "warnings": [], "format": "",
            "errors": [{"server": "", "field": "url",
                        "message": last_err or "nothing found at that URL"}]}
