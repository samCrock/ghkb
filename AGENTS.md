# Agent guide

## Source of truth

`skills/ghkb/` is canonical. `.cursor/skills/ghkb/` is a real-file mirror produced by `node scripts/sync.mjs`; never edit it by hand.

## Runtime entry points

| Runtime | Read first |
| --- | --- |
| Claude Code | `.claude-plugin/plugin.json` |
| Codex | `.codex-plugin/plugin.json`, `.agents/plugins/marketplace.json` |
| Cursor | `.cursor/skills/ghkb/` |
| Gemini | `gemini-extension.json`, `GEMINI.md` |

## Checks

`node scripts/sync.mjs --check`

The rest of the repo is the ghkb app (Python server, sync, viewer); see `README.md`. Only `skills/ghkb/` is the skill.
