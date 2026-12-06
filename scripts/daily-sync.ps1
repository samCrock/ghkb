# Daily knowledge-base refresh: weekly trending sync, then newly archived daily pages. Run by the Windows scheduled task "ghkb-daily-sync".
# Exit codes (both scripts): 0 ok, 1 failed, 2 trending page unreadable, 3 another run is active, 4 GitHub rate limit.
$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root ".venv-kb\Scripts\python.exe"
Set-Location $root

& $py sync.py
$sync = $LASTEXITCODE
if ($sync -eq 3 -or $sync -eq 4) { exit $sync }  # nothing to add: another run is active, or rate limited

& $py backfill.py
$back = $LASTEXITCODE
if ($sync -ne 0) { exit $sync }
exit $back
