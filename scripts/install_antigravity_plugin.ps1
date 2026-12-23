# Install ai-quota-meter as a native Antigravity plugin (MCP App).
# Detects a working Python interpreter automatically without hardcoding paths in Git.
param(
    [string]$PythonExe = "",
    [string]$TargetDir = (Join-Path $env:USERPROFILE ".gemini\config\plugins\ai-quota-meter")
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot

function Resolve-WorkingPython {
    param([string]$Preferred)
    $candidates = @()
    if ($Preferred) { $candidates += $Preferred }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) { $candidates += $cmd.Source }
    $cmd3 = Get-Command python3 -ErrorAction SilentlyContinue
    if ($cmd3) { $candidates += $cmd3.Source }
    $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        try {
            $resolved = & $pyLauncher.Source -3 -c "import sys; print(sys.executable)" 2>$null
            if ($resolved) { $candidates += $resolved.Trim() }
        } catch {}
    }
    foreach ($c in $candidates | Select-Object -Unique) {
        if (-not $c -or -not (Test-Path $c)) { continue }
        if ($c -like "*WindowsApps\python*.exe") { continue }
        try {
            $ver = & $c -c "import sys; assert sys.version_info >= (3, 10); print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $ver) { return $ver.Trim() }
        } catch {}
    }
    throw "No working Python 3.10+ interpreter found. Pass -PythonExe <path\to\python.exe>."
}

$py = Resolve-WorkingPython -Preferred $PythonExe
Write-Output "Using Python: $py"
Write-Output "Installing Antigravity plugin to: $TargetDir"

New-Item -ItemType Directory -Force -Path $TargetDir | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $TargetDir "assets") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $TargetDir "skills\quota-meter") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $TargetDir "server\core") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $TargetDir "server\mcp_server\ui") | Out-Null

Copy-Item (Join-Path $RepoRoot "antigravity-plugin\plugin.json") (Join-Path $TargetDir "plugin.json") -Force
Copy-Item (Join-Path $RepoRoot "antigravity-plugin\assets\logo.svg") (Join-Path $TargetDir "assets\logo.svg") -Force
Copy-Item (Join-Path $RepoRoot "antigravity-plugin\skills\quota-meter\SKILL.md") (Join-Path $TargetDir "skills\quota-meter\SKILL.md") -Force
Copy-Item (Join-Path $RepoRoot "core\*.py") (Join-Path $TargetDir "server\core\") -Force
Copy-Item (Join-Path $RepoRoot "mcp_server\server.py") (Join-Path $TargetDir "server\mcp_server\server.py") -Force
Copy-Item (Join-Path $RepoRoot "mcp_server\ui\quota-app.html") (Join-Path $TargetDir "server\mcp_server\ui\quota-app.html") -Force

$mcpConfig = @{
    mcpServers = @{
        "ai-quota-meter" = @{
            command = $py
            args = @("-X", "utf8", '${PLUGIN_ROOT}/server/mcp_server/server.py')
        }
    }
} | ConvertTo-Json -Depth 5

$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText((Join-Path $TargetDir "mcp_config.json"), $mcpConfig + "`n", $utf8NoBom)

Write-Output "Installed Antigravity plugin successfully."
