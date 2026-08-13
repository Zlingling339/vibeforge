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