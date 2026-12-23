# Register ai_quota_meter MCP server & statusline provider in Codex config.toml
# Read-only config update only: never invokes Codex LLM inference.
param(
    [string]$PythonExe = "",
    [string]$CodexConfig = (Join-Path $env:USERPROFILE ".codex\config.toml")
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$ServerPy = Join-Path $RepoRoot "mcp_server\server.py"

if (-not $PythonExe) {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -notlike "*WindowsApps\python*.exe") {
        $PythonExe = $cmd.Source
    }
}
if (-not $PythonExe -or -not (Test-Path $PythonExe)) {
    throw "Please pass -PythonExe <path\to\python.exe> (Python 3.10+)."
}
if (-not (Test-Path $CodexConfig)) {
    throw "Codex config not found at $CodexConfig"
}

$backup = "$CodexConfig.bak-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
Copy-Item $CodexConfig $backup -Force
Write-Output "Backed up Codex config to: $backup"

$content = [System.IO.File]::ReadAllText($CodexConfig, [System.Text.Encoding]::UTF8)
if ($content -match '(?m)^\[mcp_servers\.ai_quota_meter\]') {
    Write-Output "mcp_servers.ai_quota_meter already exists in $CodexConfig; no duplicate added."
    exit 0
}

$block = @"

[mcp_servers.ai_quota_meter]
command = '$PythonExe'
args = ['-X', 'utf8', '$ServerPy']

[mcp_servers.ai_quota_meter.env]
PYTHONUTF8 = "1"
"@

$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($CodexConfig, $content.TrimEnd() + "`n" + $block.TrimStart() + "`n", $utf8NoBom)
Write-Output "Registered [mcp_servers.ai_quota_meter] in $CodexConfig."
Write-Output "Next: in Codex CLI run /statusline -> Choose a status line provider -> AI Quota Meter."
