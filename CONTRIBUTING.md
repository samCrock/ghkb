# Contributing

## The app

Setup, tests and lint are in the [README](README.md#development). CI (`ci.yml`) runs ruff, pytest and the viewer tests.

## The skill

1. Edit `skills/ghkb/` only. Never edit `.cursor/skills/ghkb/`.
2. Run `node scripts/sync.mjs` to refresh the mirror, then `node scripts/sync.mjs --check`.
3. Bump the version in every manifest together: `.claude-plugin/plugin.json`, `.codex-plugin/plugin.json`, `gemini-extension.json`, `package.json`, `pyproject.toml`. `--check` fails when they differ.
4. Keep `skills/ghkb/agents/gemini.toml` in step with the rules in `SKILL.md` (it is a condensed copy; Gemini commands cannot import files).
5. Add or update a case in `evals/cases.jsonl` for behavior changes.
