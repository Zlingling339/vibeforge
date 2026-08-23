# VibeForge

> Multi-agent collaboration framework that turns a one-line product idea into a working prototype — PM, architect, frontend, tester, with independent supervisors and drift guards.

[![Python](https://img.shields.io/badge/python-3.11%2B-blue)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Status: Alpha](https://img.shields.io/badge/status-alpha-orange)]()

---

## What it does

You give it a sentence — *"personal expense tracker with offline-first sync"* — and a team of specialised LLM agents run an end-to-end software-prototyping pipeline:

```
   ┌─────────────────────────────────────────────────────────────────┐
   │                       VibeForge workflow                        │
   └─────────────────────────────────────────────────────────────────┘

        user query: "I want a personal expense tracker app"
                          │
                          ▼
              ┌───────────────────────┐
              │   sketchpad (LLM)     │   extract core intent
              └───────────┬───────────┘
                          ▼
              ┌───────────────────────┐
              │   human-confirm       │   you read 4 bullets, type yes
              └───────────┬───────────┘
                          ▼
       ╔═══════════════════════════════════════════════════════╗
       ║                    BUILD LOOP                         ║
       ║                                                       ║
       ║    pm ─▶ supervisor ─▶ drift_checker ──┐              ║
       ║      ▲                                │              ║
       ║      └──────── reject ────────────────┘              ║
       ║                                                       ║
       ║    architect ─▶ supervisor ─▶ drift_checker ──┐       ║
       ║      ▲                                       │       ║
       ║      └────────── reject ─────────────────────┘       ║
       ║                                                       ║
       ║    frontend ─▶ supervisor ─▶ drift_checker ──┐        ║
       ║      ▲                                      │        ║
       ║      └───────── reject ────────────────────┘        ║
       ║                                                       ║
       ║    tester ─▶ supervisor ─▶ drift_checker ──┐         ║
       ║      ▲                                     │         ║
       ║      └───────── reject ────────────────────┘         ║
       ╚═══════════════════════════════════════════════════════╝
                          │
                          ▼
              ┌───────────────────────┐
              │  final package (zip)  │   PRD + arch + code + tests
              └───────────────────────┘
```

Each box is an independent LLM call. The supervisor and drift-checker after every agent are independent too — that means the supervisor's output is graded against the same rubric as the worker, and drift is checked against the sketch you confirmed, not against the worker's prior claims.

## Highlights

- **8 specialised agents**: sketchpad, memory, pm, architect, frontend, tester, supervisor, drift_checker
- **Quality gates at every phase**: each agent's output is independently supervised *and* checked for intent drift — supervisors can reject and send the work back, up to a configurable retry budget
- **Per-agent model selection**: assign different LLM strengths to different roles (cheap & fast for drift-check, strong reasoning for supervisor, code-tuned for frontend)
- **Provider-agnostic**: works with OpenAI, Anthropic, DeepSeek, Groq, Ollama, *and* OpenAI-compatible relays (any reverse-proxy / gateway speaking the chat-completions protocol)
- **Multiple entry points**: CLI, Cursor MCP server, programmatic Python API
- **Pluggable storage**: built-in local filesystem, with the `engine` package designed to swap in a database or remote store

## Quick start

### 1. Install

```bash
pip install -e .
# or, with dev tooling:
pip install -e ".[dev]"
```

Requires Python 3.11+.

### 2. Configure

```bash
cp .env.example .env
# then edit .env and put your real keys in
```

`.env` is git-ignored. The example file documents every supported provider.

### 3. Write `vibeforge.yaml`

The default config uses OpenAI directly:

```yaml
project_name: "My Project"

agents:
  pm:        { model: gpt-4o,        provider: openai,    temperature: 0.4 }
  architect: { model: gpt-4o,        provider: openai,    temperature: 0.3 }
  frontend:  { model: gpt-4o,        provider: openai,    temperature: 0.3 }
  tester:    { model: gpt-4o-mini,   provider: openai,    temperature: 0.5 }
  supervisor:{ model: gpt-4o,        provider: openai,    temperature: 0.2 }
  drift_checker: { model: gpt-4o-mini, provider: openai,  temperature: 0.3 }
  sketchpad: { model: gpt-4o,        provider: openai,    temperature: 0.5 }
  memory:    { model: gpt-4o-mini,   provider: openai,    temperature: 0.3 }

providers:
  openai:    { api_key: ${OPENAI_API_KEY} }
  anthropic: { api_key: ${ANTHROPIC_API_KEY} }
  deepseek:  { api_key: ${DEEPSEEK_API_KEY}, base_url: https://api.deepseek.com/v1 }
  groq:      { api_key: ${GROQ_API_KEY},      base_url: https://api.groq.com/openai/v1 }
  ollama:    { api_key: not-needed,           base_url: http://localhost:11434 }
```

`api_key` accepts shell-style env interpolation. `base_url` is optional — omit it to use the provider's official endpoint.

### 4. Run

```bash
vibeforge run "I want a personal expense tracker app"
```

Specify the output folder with `--project-name`:

```bash
vibeforge run "I want a personal expense tracker app" --project-name expense-tracker
```

The project will be saved to `output/projects/expense-tracker/`.

You'll be shown the sketch first and asked to confirm (or type `abort`). Add `-y` to auto-confirm:

```bash
vibeforge run "Hello World webpage" -y
```

## Going through a relay

If you're buying access via a unified OpenAI-compatible gateway (one that aggregates multiple vendors and exposes them under a single base URL), point `providers.<name>.base_url` at the relay and use the relay's display name as `model`. Copy `vibeforge.yaml`, edit the agent models to whatever your dashboard shows, and you're done.

Typical relay quirks the framework already handles:

| Symptom | Cause | What we do |
|---|---|---|
| `503 model_not_found` for the official name | relay uses its own aliases | tell `model:` the relay's name verbatim |
| `404` on `gpt-*` from an Anthropic relay | not all vendors expose every model | drop those agents from the config |
| Network timeout to `api.openai.com` from a restricted region | direct call blocked | set `HTTPS_PROXY` in `.env`, the framework will pick it up |

## Use it from Cursor

The framework ships an MCP server so Cursor can drive it:

```bash
python -m vibeforge.mcp_server
```

Then in Cursor → Settings → MCP, add a stdio server pointing at the command above. The framework exposes tools like `vibeforge_run`, `vibeforge_resume`, and `vibeforge_status` that Cursor can call directly from chat.

## Configuration reference

`vibeforge.yaml` is loaded by `vibeforge.config.load_config`. It returns a typed `AppConfig` with two sections:

- `agents: Dict[str, AgentConfig]` — every key is an agent name; each maps to `{model, provider, temperature, …}`
- `providers: Dict[str, ProviderConfig]` — keys must match an `agent.provider`; each maps to `{api_key, base_url?, …}`

Unknown agent names are allowed but ignored (forward-compat with custom agents).

## Architecture

```
vibeforge/
├── main.py              CLI entry (Click)
├── config.py            Typed YAML loader
├── engine/              Workflow graph + state machine
├── agents/              One module per agent role
│   ├── sketchpad.py
│   ├── pm.py
│   ├── architect.py
│   ├── frontend.py
│   ├── tester.py
│   ├── supervisor.py
│   ├── drift_checker.py
│   ├── memory.py
│   └── base.py          Shared BaseAgent
├── providers/           LLM client factory (OpenAI / Anthropic / DeepSeek / Groq / Ollama)
├── storage/             Pluggable persistence (filesystem default)
├── adapters/            External integrations
├── mcp_server.py        MCP stdio entry point
└── mcp_tools.py         MCP tool implementations
```

The engine is a directed graph built on `langgraph`. Each node is an agent invocation; each rejection loop is a back-edge from supervisor/drift back to the worker.

## Development

```bash
pip install -e ".[dev]"
pytest                 # full test suite
pytest -k supervisor   # one agent's tests
ruff check vibeforge   # lint
mypy vibeforge         # type check
```

## Limitations

- **Quality, not correctness**: every output is a prototype, not production-ready code. Tests are *suggestions*, not guarantees.
- **Quota-bound**: the example workflow uses ~12 LLM calls per run (3 agents × 4 phases). Plan accordingly.
- **English-only prompts out of the box**: Chinese-language prompts work but error messages and template defaults are English.

## License

MIT — see [LICENSE](LICENSE).

---

# v2.0 — what changed since v1.0

v2.0 turns VibeForge from "a code-generator" into "a framework you can re-purpose to any multi-step domain". The big changes:

| Area | v1.0 | v2.0 |
|---|---|---|
| Config | single `vibeforge.yaml` | **cascade** (`vibeforge.yaml` + `vibeforge.local.yaml` + `~/.vibeforge/config.yaml`) |
| Secrets | yaml literal | **`.env` auto-loaded** by `vibeforge-mcp` + `main.py` |
| Diagnostics | silent | **startup fingerprint** showing keys/base_urls that loaded |
| Frontend output | one Markdown blob | **JSON manifest of files** written to `Frontend/<path>` |
| Storage | flat .md files | **`manifest.json`** with hashes + sizes + sources |
| Interrupt payload | one dict | **dual-track**: `message` (human) + `machine_payload` (MCP) |
| MCP tools | 5 | **9** (+`reject_phase` / `refine_document` / `abort_workflow` / `list_artifacts`) |
| Supervisor | pure LLM | **hard schema engine decides**, LLM only annotates |
| Checkpointer | `MemorySaver` (lost on restart) | **`SqliteSaver`** (resumable across processes) |
| MCP hot-reload | none | **auto-detects yaml + prompt edits**, rebuilds workflow |
| Prompt storage | inline in agent modules | **`vibeforge/agents/prompts/*.py`** — the single thing users edit to repurpose |
| CLI | `vibeforge run/status/list` | + **`vibeforge fingerprint`** |

## How to repurpose the framework (the whole point of v2.0)

**You don't write code. You edit prompts.**

| You want… | Edit this file |
|---|---|
| Different intake questions | `vibeforge/agents/prompts/sketchpad.py` |
| Different PRD sections / format | `vibeforge/agents/prompts/pm.py` |
| Different architecture concerns | `vibeforge/agents/prompts/architect.py` |
| Different output format | `vibeforge/agents/prompts/frontend.py` (+ `frontend_parser.py` if you change the schema) |
| Different test coverage rules | `vibeforge/agents/prompts/tester.py` |
| Different drift signals | `vibeforge/agents/prompts/drift_checker.py` |
| Different review tone | `vibeforge/agents/prompts/supervisor.py` |

Changes take effect on the **next MCP tool call** — no restart needed. See `vibeforge/agents/prompts/README.md` for worked examples (media writing, podcast scripts, contract review).

## Configuration across machines / MCP clients

### What travels where

```
┌────────────────────────────────────────────────────────────┐
│ API KEY (e.g. sk-…)   STAYS ON ONE MACHINE                 │
│   ├─ Cursor's mcp.json env{} on this machine               │
│   ├─ Claude Desktop's claude_desktop_config.json           │
│   └─ .env file in the project directory                    │
│                                                            │
│ NEVER syncs across machines. NEVER syncs across IDEs.     │
│ Each MCP client is an independent process that reads its   │
│ own environment.                                           │
└────────────────────────────────────────────────────────────┘

┌────────────────────────────────────────────────────────────┐
│ vibeforge.yaml  +  vibeforge.local.yaml  —  ONE PER MACHINE│
│   ├─ cascade-loaded by vibeforge.config.load_config_cascade │
│   └─ override ordering: local > shared > ~/.vibeforge/      │
└────────────────────────────────────────────────────────────┘
```

### Recommended setup

1. **Commit `vibeforge.yaml`** with model names + agent assignments only. No secrets.
2. **`.env`** in the project root (gitignored) — fill in real keys and `*_BASE_URL`.
3. **`vibeforge.local.yaml`** for per-machine tweaks (e.g. switch to local Ollama, point at a different proxy).
4. **Run `vibeforge fingerprint`** — it shows exactly which files loaded and a fingerprint of each key (no full key leak). If something is wrong you'll see `(empty)`.

### Per-MCP-client wiring

| MCP client | Config path | How to inject env |
|---|---|---|
| **Cursor** | `~/.cursor/mcp.json` (Win: `%USERPROFILE%\.cursor\mcp.json`) | `env: {"OPENAI_API_KEY": "..."}` |
| **Claude Desktop** | Win: `%APPDATA%\Claude\claude_desktop_config.json`<br>macOS: `~/Library/Application Support/Claude/claude_desktop_config.json` | same `env` block |
| **Windsurf** | `~/.codeium/windsurf/mcp_config.json` | same |
| **VSCode Continue** | `~/.continue/config.json` | separate schema |
| **Claude Code (CLI)** | `~/.claude.json` | same env block |
| **Plain CLI** | shell env or `.env` | `python -m vibeforge.main` |

Example `~/.cursor/mcp.json`:

```jsonc
{
  "mcpServers": {
    "vibeforge": {
      "command": "uv",
      "args": ["run", "--directory", "D:\\vibeforge", "vibeforge-mcp"],
      "env": {
        "OPENAI_API_KEY": "sk-...",
        "OPENAI_BASE_URL": "https://your-proxy.com/v1"
      }
    }
  }
}
```

> Note: when the MCP client spawns the `vibeforge-mcp` child process, it injects the `env{}` block **into the child's environment**. The MCP server then either reads those env vars directly (via `${OPENAI_API_KEY}` in yaml) OR falls back to `.env` if you also use `python-dotenv`. Both can coexist; the MCP `env{}` block wins when present.

## Hot-reload

When the MCP server is running, edits to any of these files drop the cached workflow and rebuild on the next call — no restart:

- `vibeforge.yaml`, `vibeforge.local.yaml`
- anything under `vibeforge/agents/prompts/`

Disable with `VIBEFORGE_MCP_NO_HOT_RELOAD=1` (useful for reproducible benchmarks).

## Hard-rule supervisor

Pass/fail decisions are now driven by a deterministic `HardRuleEngine` (in `vibeforge/agents/supervisor.py`):

- **PRD**: must have headings, Given/When/Then stories, Screen Inventory mention
- **Tech stack**: must mention Component Map; cross-checked against PRD screens
- **Frontend**: JSON manifest must parse + cover every PRD screen
- **Test plan**: must mention coverage matrix

The LLM still writes a soft `llm_review` paragraph, but it cannot change the verdict. This means a flaky LLM no longer lets a bad PRD pass.

## SQLite checkpoints

v1.0's `MemorySaver` lost state on every MCP restart. v2.0 uses `SqliteSaver` at `.vibeforge/checkpoints.sqlite` so a paused workflow can resume across:

- MCP server restarts
- `vibeforge run` ↔ MCP `run_vibeforge` switching
- machine reboots (the file persists)

For tests, set `VIBEFORGE_INMEMORY=1` to force the old behaviour.

## New MCP tools

| Tool | Purpose |
|---|---|
| `reject_phase` | Persist a rejection (project.json + iteration_log.json) and resume the workflow from that phase |
| `refine_document` | Replace a document on disk with user-supplied content (no LLM re-run needed for trivial edits) |
| `abort_workflow` | Mark a thread as aborted, drop cache, optionally persist HALT state |
| `list_artifacts` | List every artefact in `manifest.json` (paths, sizes, sha256, sources) |

All 9 tools:

```
run_vibeforge · continue_workflow · get_project_status · list_projects
get_document · reject_phase · refine_document · abort_workflow · list_artifacts
```

### `run_vibeforge` — project name

The `run_vibeforge` MCP tool accepts an optional `project_name` field. If omitted, a name is auto-generated from the query text. Specifying it upfront keeps your output folder predictable:

```json
{
  "query": "I want a personal expense tracker app",
  "project_name": "expense-tracker"
}
```

Projects are stored under `output/projects/<project_name>/` and can be inspected, resumed, or listed with the other tools.