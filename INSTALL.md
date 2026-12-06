# Install the ghkb skill

The skill drives the ghkb MCP tools. It needs the server running first; see the [README](README.md) (`python server.py`, then register `http://127.0.0.1:8765/mcp` as an HTTP MCP server).

## Claude Code

```
/plugin marketplace add samCrock/ghkb
/plugin install ghkb@ghkb
claude mcp add --transport http ghkb http://127.0.0.1:8765/mcp
```

Covered by CI: `plugin-load-check` installs the plugin and requires it to reach "enabled".

## Codex

Marketplace entry: `.agents/plugins/marketplace.json`. Plugin manifest: `.codex-plugin/plugin.json`. Not covered by CI.

## Cursor

Copy `.cursor/skills/ghkb/` into your project's `.cursor/skills/` or into `~/.cursor/skills/`. Not covered by CI (only the mirror drift check).

## Gemini CLI

```
gemini extensions install https://github.com/samCrock/ghkb
```

`GEMINI.md` imports the canonical `skills/ghkb/SKILL.md`. Not covered by CI.

## Register the MCP server in other agents

The server speaks streamable HTTP at `http://127.0.0.1:8765/mcp`; each agent just needs that URL. Typical config (check your version's docs; none of these is covered by CI):

- **Codex**, `~/.codex/config.toml`: `[mcp_servers.ghkb]` with `url = "http://127.0.0.1:8765/mcp"`
- **Cursor**, `.cursor/mcp.json`: `{"mcpServers": {"ghkb": {"url": "http://127.0.0.1:8765/mcp"}}}`
- **Gemini CLI**, `settings.json`: `{"mcpServers": {"ghkb": {"httpUrl": "http://127.0.0.1:8765/mcp"}}}`

## Manual (any agent that reads SKILL.md)

Copy `skills/ghkb/` whole into the agent's skills directory.
