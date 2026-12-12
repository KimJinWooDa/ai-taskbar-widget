# Shared setup helpers. Preserve unrelated Claude commands and custom writers.
$widgetTask = 'AI Taskbar Widget'
$startCommand = 'schtasks /run /tn "AI Taskbar Widget"'
$installDir = Join-Path $env:LOCALAPPDATA 'AI-Skill-Widget'
$widget = Join-Path $installDir 'AI-Skill-Widget.exe'
$hook = Join-Path $installDir 'SkillEventHook.exe'
$hookCommand = '"' + $hook.Replace('\','/') + '" --client claude'
$claudeDir = Join-Path $env:USERPROFILE '.claude'
$settingsPath = Join-Path $claudeDir 'settings.json'
$tasksDir = Join-Path $claudeDir 'scheduled-tasks'
$writer = Join-Path $tasksDir 'notify.ps1'
$marker = Join-Path $tasksDir 'notify.widget.sha256'
$startupDir = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup'
$startupVbs = Join-Path $startupDir 'AI-Skill-Widget.vbs'
$dataDir = Join-Path $env:APPDATA 'ClaudeUsageWidget'
$language = 'ko'
try {
    $configFile = Join-Path $dataDir 'config.json'
    if (Test-Path -LiteralPath $configFile) {
        $language = (Get-Content -LiteralPath $configFile -Raw -Encoding UTF8 | ConvertFrom-Json).language
    }
} catch {}
function Get-SetupText([string]$Ko, [string]$En, [string]$Ja) {
    if ($language -eq 'en') { return $En }
    if ($language -eq 'ja') { return $Ja }
    return $Ko
}

function Test-WidgetCommand([string]$EventName, [string]$Command) {
    $command = $Command.Trim()
    if ($EventName -eq 'SessionStart') {
        if ($command -eq $startCommand) { return $true }
        return ($command.Trim('"').Replace('/','\') -eq $widget)
    }
    return $command.Replace('\','/') -eq $hookCommand
}

function Get-WidgetSettings {
    if (-not (Test-Path -LiteralPath $settingsPath)) { return [PSCustomObject]@{} }
    $raw = Get-Content -LiteralPath $settingsPath -Raw -Encoding UTF8
    if (-not $raw -or -not $raw.TrimStart().StartsWith('{')) { throw "Invalid JSON ($settingsPath)" }
    $obj = $raw | ConvertFrom-Json -ErrorAction Stop
    if ($null -eq $obj -or ($obj.PSObject.Properties['hooks'] -and
            $obj.hooks -isnot [PSCustomObject])) { throw "Invalid hooks ($settingsPath)" }
    return $obj
}

function Save-WidgetSettings([object]$Value, [string]$OriginalHash) {
    $json = $Value | ConvertTo-Json -Depth 100 -WarningAction Stop
    $tmp = "$settingsPath.$([guid]::NewGuid().ToString('N')).tmp"
    try {
        [IO.File]::WriteAllText($tmp, $json, (New-Object Text.UTF8Encoding $false))
        if (Test-Path -LiteralPath $settingsPath) {
            if ((Get-FileHash -LiteralPath $settingsPath).Hash -ne $OriginalHash) {
                throw "settings.json changed during setup"
            }
            $backup = "$settingsPath.skill-widget.bak"
            if (Test-Path -LiteralPath $backup) { $backup = "$tmp.bak" }
            [IO.File]::Replace($tmp, $settingsPath, $backup)
            if ($backup -eq "$tmp.bak") { Remove-Item -LiteralPath $backup -ErrorAction SilentlyContinue }
        } elseif (-not $OriginalHash) { [IO.File]::Move($tmp, $settingsPath) }
        else { throw "settings.json changed during setup" }
    }
    finally { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue }
}

function Get-WriterHash([string]$Path) {
    $bytes = [IO.File]::ReadAllBytes($Path)
    $text = [Text.Encoding]::UTF8.GetString($bytes).Replace([string][char]13+[char]10,[string][char]10)
    $sha = [Security.Cryptography.SHA256]::Create()
    try { return [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($text))).Replace('-','').ToLowerInvariant() }
    finally { $sha.Dispose() }
}

function Test-WidgetWriter {
    if (-not (Test-Path -LiteralPath $writer)) { return $true }
    $hash = Get-WriterHash $writer
    if ($hash -eq '65f3f1751a2d96f420bfb58ec8fbba70956123f106e6c829c9f87bb98dc801cd') { return $true }
    if (Test-Path -LiteralPath $marker) { return $hash -eq [IO.File]::ReadAllText($marker).Trim() }
    $source = Join-Path $PSScriptRoot 'notify.ps1'
    return (Test-Path -LiteralPath $source) -and ($hash -eq (Get-WriterHash $source))
}

function Get-WidgetProcess {
    return Get-Process -Name 'AI-Skill-Widget' -ErrorAction SilentlyContinue |
        Where-Object { $_.Path -eq $widget }
}
