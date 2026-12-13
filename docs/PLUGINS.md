# External memory providers (plugins)

Engram (see [MEMORY_SYSTEM_DESIGN.md](MEMORY_SYSTEM_DESIGN.md)) is **THE**
memory — native, in-process, always on. External memory engines are optional
**plugins** on top of it: additive depth, never load-bearing. If a plugin is
slow, offline, or removed, nothing about identity, recall, or learning breaks.

## How a plugin attaches

Any memory engine that speaks MCP (Cognee, Mem0, Zep, …) is attached as a plain
MCP server — **Settings → MCP → Servers** (config: `mcp.servers`). Its tools
register under the server's name (e.g. `mcp_cognee_remember`,
`mcp_cognee_recall`) and the model can call them like any other tool. That's
the whole integration: no special-cased memory backend, no proxying in the
Memory tab, no startup dependency.

```yaml
# data/user_config.yaml — example: the old self-hosted Cognee container as a plugin
mcp:
  servers:
    - name: cognee
      command: [docker, run, --rm, -i, --name, namma_cognee,
                --env-file, .env.cognee, --network, agi_default,
                -v, cognee-data:/cognee-data, cognee/cognee-mcp:main]
```

Cognee-specific container setup notes were retired with the Cognee integration
(2026-07-15); see git history if you need them.

## Importing an old Cognee graph

One-shot, safe to re-run (duplicates are skipped):

```
python scripts/migrate_cognee_to_engram.py --json graph_dump.json   # from a {nodes,edges} dump
python scripts/migrate_cognee_to_engram.py --cloud                  # from Cognee Cloud REST
python scripts/migrate_cognee_to_engram.py --local                  # from the docker container
```

Imported facts land in `memory_items` with `source='import:cognee'`, entities
and edges go into the native knowledge graph, and everything passes the same
injection screening as any other memory write. Add `--dry-run` to preview.

## Boundaries

- Plugin tools are **model-invoked** — Engram's prefetch, core-memory block,
  and consolidator never wait on a plugin.
- A plugin's output enters the conversation as tool-result *data*, subject to
  the same provenance framing as retrieved memory.
- Removing a plugin is just removing the server entry; Engram is unaffected.

# Plugin bundles (Phase 18.11)

A plugin bundle is one JSON file that adds several things at once: skills,
connectors, MCP servers, tools and hooks. Install one from **Settings → Skills →
Plugins** (paste it, open the file, or give an https link). Code: `core/plugins.py`.

## Format: `namma-plugin/1`

```json
{
  "format": "namma-plugin/1",
  "name": "run-coach",
  "version": "1.0.0",
  "description": "Training help built on Strava.",
  "author": "Example Labs",
  "homepage": "https://example.org/run-coach",
  "skills":      [{"name": "run-coach", "files": {"SKILL.md": "---\nname: run-coach\n..."}}],
  "connectors":  [{"id": "strava", "title": "Strava", "kind": "oauth", "...": "..."}],
  "mcp_servers": [{"name": "fit", "url": "https://mcp.example.org/mcp"}],
  "tools":       [{"file": "pace_zones.py", "code": "def register(registry): ..."}],
  "hooks":       [{"file": "log_runs.py", "code": "def post_tool(name, args, result): ..."}],
  "signature":   {"alg": "ed25519", "public_key": "<base64>", "sig": "<base64>"}
}
```

- **skills** follow the Agent Skills (SKILL.md) format and pass the same checks as
  marketplace installs. They land **off**.
- **connectors** are `connectors.custom[]` definitions. They never hold secrets: the
  client secret is named by `client_secret_env` and saved through the vault.
- **mcp_servers** are entries like those in `mcp.servers`: a remote `url` (https) or
  a local `command`.
- **tools** are modules with `register(registry)` (the same shape as
  `~/.namma_agent/tools/*.py`). They load immediately.
- **hooks** are modules for `~/.namma_agent/hooks/` (see `core/hooks.py`). They load
  at the next restart.
- Bundles **can't ship web UI code**. Script running inside the web UI would have the
  user's session, so UI comes only from the built-in cards.

## Install: preview, then approve

1. **Preview** shows the permission prompt in plain words: every part the bundle adds,
   the hosts a connector signs in at and calls, any local command an MCP server runs,
   and, first, any Python it runs inside the assistant. The code can be read in place.
2. **Install** goes ahead only with the `digest` of the bundle that was previewed. A
   changed bundle needs a new preview.

Further rules:
- A bundle never overwrites a file it didn't install.
- A failed install is rolled back.
- Install and uninstall are written to the audit log.
- Removing a plugin removes everything it added. Code it loaded stays in memory until
  the next restart.

## Signatures

The Ed25519 signature covers the whole manifest except `signature` (canonical JSON:
sorted keys, no spaces). The preview shows one of these states:

| State | Meaning |
|---|---|
| **trusted** | Valid, from a key in `plugins.trusted_keys`. |
| **signed** | Valid, from an unknown key. |
| **unsigned** | No signature. |
| **invalid** | The signature doesn't match. The bundle is **refused**. |
| **unverifiable** | The `cryptography` package isn't installed, so the signature can't be checked. |

```yaml
# data/user_config.yaml
plugins:
  trusted_keys:
    - {name: "Example Labs", key: "<base64 Ed25519 public key>"}
```

To sign a bundle:

```python
from namma_agent.core.plugins import sign
signed = sign(bundle, private_key_raw_32_bytes)
```

## Sharing a custom connector

In Settings → Connectors, a custom connector has **Export** (a `namma-connector/1`
file) and **Export as plugin**. The plugin export installs on another machine through
the same permission prompt.
