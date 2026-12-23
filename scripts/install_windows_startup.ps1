# Create a zero-console-flash Windows Startup shortcut for desktop-widget/meter_widget.pyw
param(
    [string]$PythonWExe = "",
    [string]$ShortcutName = "AI Quota Meter.lnk"
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$WidgetPy = Join-Path $RepoRoot "desktop-widget\meter_widget.pyw"

if (-not (Test-Path $WidgetPy)) {
    throw "Desktop widget not found at $WidgetPy"
}

function Resolve-PythonW {
    param([string]$Preferred)
    $candidates = @()
    if ($Preferred) { $candidates += $Preferred }
    $cmd = Get-Command pythonw -ErrorAction SilentlyContinue
    if ($cmd) { $candidates += $cmd.Source }
    $pyCmd = Get-Command python -ErrorAction SilentlyContinue
    if ($pyCmd) {
        $sibling = Join-Path (Split-Path -Parent $pyCmd.Source) "pythonw.exe"
        $candidates += $sibling
    }
    foreach ($c in $candidates | Select-Object -Unique) {
        if (-not $c -or -not (Test-Path $c)) { continue }
        if ($c -like "*WindowsApps\python*.exe") { continue }
        return $c
    }
    throw "No working pythonw.exe found. Pass -PythonWExe <path\to\pythonw.exe>."
}

$pyw = Resolve-PythonW -Preferred $PythonWExe
$startupDir = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Startup"
$lnkPath = Join-Path $startupDir $ShortcutName

$shell = New-Object -ComObject WScript.Shell
$sc = $shell.CreateShortcut($lnkPath)
$sc.TargetPath = $pyw
$sc.Arguments = "-I -B -X utf8 `"$WidgetPy`""
$sc.WorkingDirectory = (Split-Path -Parent $WidgetPy)
$sc.Description = "AI Quota Meter - Read-only desktop quota widget"
$sc.Save()

Write-Output "Created Windows Startup shortcut: $lnkPath"
Write-Output "Target: $pyw"
