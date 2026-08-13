# VibeForge Template

This is a template project structure for VibeForge.

## Directory Structure

```
.
├── vibeforge.yaml      # VibeForge configuration
├── output/              # Generated output files
│   └── projects/        # Saved projects
│       └── your-project/
│           ├── PRD.md
│           ├── TechStack.md
│           ├── TestPlan.md
│           └── project.json
└── .env                 # Environment variables (API keys)
```

## Getting Started

1. Copy this template to your project directory
2. Configure `vibeforge.yaml` with your API keys
3. Run `vibeforge run "your project idea"`

## Workflow

1. **Sketchpad**: Extracts core intent from your idea
2. **PM Phase**: Generates detailed PRD
3. **Architect Phase**: Creates technical design
4. **Implementation Phase**: Frontend code + Test plan
5. **Final Package**: Aggregates all deliverables
