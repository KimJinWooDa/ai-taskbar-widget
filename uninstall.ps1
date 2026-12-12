param([switch]$RemovePrivateData)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'setup-common.ps1')

# Validate settings before stopping the widget. Only remove commands installed here.
if (Test-Path -LiteralPath $settingsPath) {
    $settingsHash = (Get-FileHash -LiteralPath $settingsPath).Hash
    $settings = Get-WidgetSettings
    $changed = $false
    if ($settings.PSObject.Properties['hooks']) {
        foreach ($eventName in @('PreToolUse','UserPromptExpansion','SessionStart')) {
            $prop = $settings.hooks.PSObject.Properties[$eventName]
            if (-not $prop) { continue }
            $kept = @()
            foreach ($group in @($prop.Value)) {
                $handlers = @($group.hooks | Where-Object {
                    -not (Test-WidgetCommand $eventName $_.command)
                })
                if ($handlers.Count -eq @($group.hooks).Count) { $kept += $group; continue }
                $changed = $true
                if ($handlers.Count) {
                    $group.hooks = $handlers
                    $kept += $group
                }
            }
            $prop.Value = @($kept)
        }
    }
    if ($changed) { Save-WidgetSettings $settings $settingsHash }
}

Unregister-ScheduledTask -TaskName $widgetTask -Confirm:$false -ErrorAction SilentlyContinue
$running = @(Get-WidgetProcess)
if ($running.Count) {
    $running | Stop-Process -Force -ErrorAction SilentlyContinue
    $running | Wait-Process -Timeout 10 -ErrorAction SilentlyContinue
}
foreach ($file in @($startupVbs,(Join-Path $startupDir 'ClaudeUsageWidget.vbs'))) {
    Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue
}
foreach ($file in @($widget,$hook)) {
    foreach ($suffix in @('', '.old', '.new', '.ready', '.pending')) {
        $target = $file + $suffix
        if (Test-Path -LiteralPath $target) { Remove-Item -LiteralPath $target -Force }
    }
}
if ((Test-Path -LiteralPath $installDir) -and -not (Get-ChildItem -LiteralPath $installDir -Force)) {
    [IO.Directory]::Delete($installDir)
}
if (Test-WidgetWriter) {
    foreach ($file in @($writer,$marker)) {
        if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file -Force }
    }
}
if ($RemovePrivateData) {
    foreach ($name in @('config.json','widget.log','last-usage.json','notifications-read.json',
                         'usage-history.db','usage-history.db-wal','usage-history.db-shm','usage-history.db-journal')) {
        $target = Join-Path $dataDir $name
        if (Test-Path -LiteralPath $target) { Remove-Item -LiteralPath $target -Force }
    }
}
Write-Host (Get-SetupText '앱을 제거했습니다. 스킬 기록은 보관했습니다.' 'Widget removed. Skill history was kept.' 'ウィジェットを削除しました。スキル履歴は保持されます。')
