# Starts the knowledge-base server (viewer, API and the MCP at /mcp) detached and hidden, unless something already listens on the port.
# Run by a Claude Code SessionStart hook; safe to run any number of times. Output goes to server.out.log / server.err.log (git-ignored).
param([int]$Port = 8765, [string[]]$ServerArgs = @())

if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) { exit 0 }

$root = Split-Path -Parent $PSScriptRoot
Start-Process -FilePath (Join-Path $root ".venv-kb\Scripts\python.exe") `
    -ArgumentList (@("server.py", "--port", $Port) + $ServerArgs) `
    -WorkingDirectory $root -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $root "server.out.log") -RedirectStandardError (Join-Path $root "server.err.log")
