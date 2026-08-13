---
name: vibeforge
description: >-
  Run the VibeForge multi-agent framework to turn a software idea into a
  PRD, technical architecture, frontend code, and a test plan. Use when
  the user wants to design a new app, draft a spec, generate an MVP, or
  iterate on an existing prototype through supervisor feedback.
---

# VibeForge

VibeForge is a multi-agent collaboration framework that automates software
prototyping through five specialised LLM agents:

1. **PM Agent** – drafts the Product Requirements Document (PRD).
2. **Architect Agent** – designs the technical stack and architecture.
3. **Frontend Agent** – implements the frontend code.
4. **Tester Agent** – creates a test plan.
5. **Supervisor Agent** – validates every artefact and routes back for
   revision when quality is below bar.

## When to use this skill

Activate this skill when the user:

- Asks to "design", "plan", "draft", "spec", "MVP", or "prototype" an app.
- Provides a product idea and wants the framework to produce documents.
- Wants to iterate on an existing VibeForge project (`run_vibeforge`).

Skip this skill for one-off coding questions, debugging, or general
chitchat — those don't need the multi-agent workflow.

## How to invoke

Prefer the **MCP tools** exposed by the running VibeForge MCP server.
They are listed under the `vibeforge` MCP server in this IDE.

| Tool | Purpose |
|------|---------|
| `run_vibeforge` | Start a workflow. Provide `query`, optional `project_name` and `config_path`. |
| `continue_workflow` | Resume after a pause (returns a `thread_id` from `run_vibeforge`). |
| `get_project_status` | Inspect a saved project's documents. |
| `list_projects` | List every saved project. |
| `get_document` | Pull one document (`prd`, `tech_stack`, `frontend`, `test_plan`, `sketch`, `final_package`). |

If MCP isn't registered, fall back to the CLI:

```bash
vibeforge init-config   # generate a starter vibeforge.yaml
vibeforge run "Build a habit tracker"
vibeforge status habit-tracker
vibeforge list-projects
```

## Workflow

1. Confirm the user's intent and any constraints (stack preference,
   audience, deadlines).
2. `run_vibeforge` with a clear `query` and a slug-friendly `project_name`.
3. The framework walks PM → Architect → Frontend → Tester with
   supervisor checks. It will pause at any `human_confirm_*` step.
4. When interrupted, prompt the user for `yes` / `abort` / specific
   feedback, then call `continue_workflow` with the `thread_id` and
   the response.
5. On completion, the framework saves the project to
   `output/projects/<name>/`. Use `get_document` to retrieve any artefact
   on demand.

## Tips

- **Always pick a slug for `project_name`** so resumption works across
  sessions.
- **Don't invent requirements** – pass what the user said verbatim and
  let the PM agent ask follow-ups via the sketchpad phase.
- **Trust the supervisor** – if it REJECTs an artefact, give feedback
  targeted to that phase. VibeForge forwards feedback to the correct
  agent only (the `human_feedback` field is consumed exactly once).
- **Local-only by default** – the framework persists user data on disk
  via `FileStorage`. Only LLM calls leave the machine.