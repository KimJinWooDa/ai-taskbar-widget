# AI Skill Widget installer for Windows 10/11.
# Installs the self-contained app, startup entry, and token-free Claude hooks.
# 가장 쉬운 길: 저장소 폴더의 install.cmd 더블클릭 (Python·빌드 불필요).
#   dist\ 에 직접 빌드한 EXE가 있으면 그걸, 없으면 GitHub 최신 릴리스 EXE를
#   받아 SHA-256을 확인한 뒤 설치한다. -FromRelease 는 dist\ 가 있어도 릴리스를 쓴다.
param(
    [switch]$FromRelease
)
$ErrorActionPreference = "Stop"
# PowerShell 5.1은 진행 막대를 그리느라 내려받기가 몇 배 느려진다
$ProgressPreference = "SilentlyContinue"

. (Join-Path $PSScriptRoot 'setup-common.ps1')
$downloadDir = $null
$rollback = $null
$backups = @{}
$changedTask = $false
$changedSettings = $false
$wasRunning = $false
$taskXML = $null

function Remove-SetupFiles {
    if ($downloadDir) {
        foreach ($name in @('AI-Skill-Widget.exe','SkillEventHook.exe')) {
            Remove-Item -LiteralPath (Join-Path $downloadDir $name) -Force -ErrorAction SilentlyContinue
        }
        [IO.Directory]::Delete($downloadDir)
    }
    if ($rollback) {
        foreach ($saved in $backups.Values) {
            if ($saved) { Remove-Item -LiteralPath $saved -Force -ErrorAction SilentlyContinue }
        }
        [IO.Directory]::Delete($rollback)
    }
}
trap {
    $failure = $_.Exception.Message
    $recoveryFailed = $false
    foreach ($item in $backups.Keys) {
        if ($item -eq $settingsPath -and -not $changedSettings) { continue }
        try {
            if ($backups[$item]) { Copy-FileWithRetry $backups[$item] $item }
            elseif (Test-Path -LiteralPath $item) { Remove-Item -LiteralPath $item -Force }
        } catch { $recoveryFailed = $true }
    }
    if ($changedTask) {
        try {
            if ($taskXML) {
                Register-ScheduledTask -TaskName $widgetTask -Xml $taskXML -Force | Out-Null
            } else {
                Unregister-ScheduledTask -TaskName $widgetTask -Confirm:$false -ErrorAction SilentlyContinue
            }
        } catch { $recoveryFailed = $true }
    }
    if ($wasRunning -and $taskXML -and -not $recoveryFailed) {
        try { Start-ScheduledTask -TaskName $widgetTask } catch { $recoveryFailed = $true }
    }
    if ($recoveryFailed) { Write-Warning "Backup $rollback" }
    else { try { Remove-SetupFiles } catch {} }
    Write-Host (Get-SetupText '설치 실패' 'Installation failed' 'インストール失敗') $failure -ForegroundColor Red
    exit 1
}

$repo = Split-Path -Parent $MyInvocation.MyCommand.Path
$dist = Join-Path $repo "dist"
$widgetSource = Join-Path $dist "AI-Skill-Widget.exe"
$hookSource = Join-Path $dist "SkillEventHook.exe"
$gitHubRepo = "KimJinWooDa/ai-taskbar-widget"

# 받은 EXE 검증 — 잘린 다운로드(크기·MZ)와 바뀐 파일(GitHub가 자산마다
# 주는 SHA-256 digest)을 모두 거른다. 위젯의 자동 업데이트와 같은 기준이다.
function Test-ReleaseExe {
    param([string]$Path, [string]$Digest)
    if ((Get-Item $Path).Length -lt 5000000) {
        throw "내려받은 파일이 너무 작습니다(잘린 다운로드): $Path"
    }
    $fs = [IO.File]::OpenRead($Path)
    try {
        $head = New-Object byte[] 2
        [void]$fs.Read($head, 0, 2)
    }
    finally { $fs.Dispose() }
    if ($head[0] -ne 0x4D -or $head[1] -ne 0x5A) {
        throw "내려받은 파일이 실행 파일이 아닙니다: $Path"
    }
    if ($Digest -notmatch '^sha256:[a-f0-9]{64}$') { throw "Missing SHA-256 ($Path)" }
    $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash.ToLowerInvariant()
    if ("sha256:$hash" -ne $Digest) { throw "SHA-256 mismatch ($Path)" }
}

$manifest = Join-Path $dist 'build-manifest.json'
$localOK = $false
if (-not $FromRelease -and (Test-Path -LiteralPath $widgetSource) -and
        (Test-Path -LiteralPath $hookSource)) {
    try {
        $build = Get-Content -LiteralPath $manifest -Raw -Encoding UTF8 | ConvertFrom-Json
        $version = (Select-String -Path (Join-Path $repo 'ClaudeUsageWidget.pyw') -Pattern '^__version__ = "([^"]+)"').Matches[0].Groups[1].Value
        if (-not $version -or $version -ne $build.version) { throw "Version mismatch" }
        Test-ReleaseExe $widgetSource $build.'AI-Skill-Widget.exe'
        Test-ReleaseExe $hookSource $build.'SkillEventHook.exe'
        $localOK = $true
    } catch {
        Write-Warning (Get-SetupText '로컬 빌드를 확인할 수 없어 최신 릴리스를 받습니다.' 'Local build is stale or unverified. Downloading the latest release.' 'ローカルビルドを確認できないため、最新版をダウンロードします。')
    }
}
if ($localOK) {
    Write-Host '[0/5]' (Get-SetupText '로컬 빌드' 'Local build' 'ローカルビルド') $dist
}
else {
    Write-Host '[0/5]' (Get-SetupText '최신 릴리스 내려받기' 'Downloading the latest release' '最新版をダウンロード中') "github.com/$gitHubRepo"
    [Net.ServicePointManager]::SecurityProtocol =
        [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    $headers = @{ "User-Agent" = "ai-taskbar-widget-installer" }
    try {
        $release = Invoke-RestMethod -UseBasicParsing -Headers $headers `
            -Uri "https://api.github.com/repos/$gitHubRepo/releases/latest"
    }
    catch {
        throw "릴리스 정보를 못 읽었습니다($($_.Exception.Message)). 인터넷 연결을 확인하거나, Python 3.10+이 있으면 build.ps1 로 직접 빌드한 뒤 다시 실행하세요."
    }
    $downloadDir = Join-Path $env:TEMP ("ai-taskbar-widget-" + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $downloadDir -Force | Out-Null
    $prefix = "https://github.com/$gitHubRepo/releases/download/"
    foreach ($name in @("AI-Skill-Widget.exe", "SkillEventHook.exe")) {
        $asset = @($release.assets | Where-Object { $_.name -eq $name })[0]
        if (-not $asset) { throw "릴리스 $($release.tag_name)에 $name 이 없습니다." }
        $url = [string]$asset.browser_download_url
        if ($release.tag_name -notmatch '^v\d+\.\d+\.\d+$' -or $url -cne "$prefix$($release.tag_name)/$name") { throw "예상 밖의 다운로드 주소라 거부합니다: $url" }
        $out = Join-Path $downloadDir $name
        Write-Host "  $name ($([math]::Round($asset.size / 1MB, 1)) MB)"
        Invoke-WebRequest -UseBasicParsing -Headers $headers -Uri $url -OutFile $out
        Test-ReleaseExe -Path $out -Digest ([string]$asset.digest)
    }
    $widgetSource = Join-Path $downloadDir "AI-Skill-Widget.exe"
    $hookSource = Join-Path $downloadDir "SkillEventHook.exe"
    Write-Host "  $($release.tag_name) SHA-256 OK"
}

$settingsHash = if (Test-Path -LiteralPath $settingsPath) { (Get-FileHash -LiteralPath $settingsPath).Hash }
$settings = Get-WidgetSettings
$prior = Get-ScheduledTask -TaskName $widgetTask -ErrorAction SilentlyContinue
$logonEnabled = $true
if ($prior) {
    $taskXML = Export-ScheduledTask -TaskName $widgetTask
    if (-not $taskXML) { throw "Unable to back up $widgetTask" }
    if (@($prior.Triggers).Count -and $prior.Triggers[0].Enabled -eq $false) { $logonEnabled = $false }
}

# 실행 중이던 EXE는 프로세스가 끝난 뒤에도 파일 핸들이 잠깐 남아, 첫 복사가
# "다른 프로세스가 사용 중" 으로 실패한다(실측). 짧게 재시도해서 넘긴다.
function Copy-FileWithRetry {
    param(
        [string]$Source,
        [string]$Destination
    )
    for ($attempt = 1; $attempt -le 5; $attempt++) {
        try {
            Copy-Item -LiteralPath $Source -Destination $Destination -Force -ErrorAction Stop
            return
        }
        catch {
            if ($attempt -eq 5) { throw }
            Start-Sleep -Milliseconds 300
        }
    }
}

Write-Host '[1/5]' (Get-SetupText '앱 설치' 'Installing widget' 'ウィジェットをインストール中') $installDir
New-Item -ItemType Directory -Path $installDir -Force | Out-Null
$rollback = Join-Path $installDir ('.install-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $rollback | Out-Null
foreach ($item in @($widget,$hook,$settingsPath,$startupVbs,$writer,$marker)) {
    if (Test-Path -LiteralPath $item) {
        $saved = Join-Path $rollback ([IO.Path]::GetFileName($item))
        Copy-FileWithRetry $item $saved
        $backups[$item] = $saved
    } else { $backups[$item] = $null }
}
$running = @(Get-WidgetProcess)
$wasRunning = $running.Count -gt 0
if ($wasRunning) {
    $running | Stop-Process -Force -ErrorAction SilentlyContinue
    $running | Wait-Process -Timeout 10 -ErrorAction SilentlyContinue
}
Get-Process -Name "SkillEventHook" -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -eq $hook } | Wait-Process -Timeout 10 -ErrorAction SilentlyContinue
Copy-FileWithRetry $widgetSource $widget
Copy-FileWithRetry $hookSource $hook
foreach ($file in @($widget,$hook)) {
    $name = [IO.Path]::GetFileName($file)
    $digest = if ($localOK) { $build.$name } else { ($release.assets | Where-Object { $_.name -eq $name }).digest }
    Test-ReleaseExe $file $digest
}

Write-Host '[2/5]' (Get-SetupText '로그온 예약 작업 등록' 'Registering logon task' 'ログオンタスクを登録中')
# 시작프로그램 폴더는 Windows가 수십 초 늦게 실행한다(실측 44초) —
# 로그온 트리거 예약 작업은 로그온 직후 바로 뜬다. 구버전 vbs는 정리한다.
Remove-Item $startupVbs -Force -ErrorAction SilentlyContinue
$taskAction = New-ScheduledTaskAction -Execute $widget
$taskTrigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$taskTrigger.Enabled = $logonEnabled
$taskSettings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Seconds 0)
$changedTask = $true
Register-ScheduledTask -TaskName $widgetTask -Action $taskAction `
    -Trigger $taskTrigger -Settings $taskSettings -Force | Out-Null

Write-Host '[3/5]' (Get-SetupText 'Claude Code 기록 훅 설정' 'Setting up Claude Code hooks' 'Claude Code フックを設定中')
New-Item -ItemType Directory -Path $claudeDir -Force | Out-Null
if (-not $settings.PSObject.Properties["hooks"]) {
    $settings | Add-Member -MemberType NoteProperty -Name "hooks" `
        -Value ([PSCustomObject]@{})
}

function Add-SkillHook {
    param(
        [string]$EventName,
        [string]$Matcher
    )
    $groups = @()
    $prop = $settings.hooks.PSObject.Properties[$EventName]
    if ($prop) {
        $groups = @($prop.Value)
    }
    $exists = $false
    foreach ($group in $groups) {
        foreach ($handler in @($group.hooks)) {
            if (Test-WidgetCommand $EventName $handler.command) {
                $exists = $true
            }
        }
    }
    if (-not $exists) {
        $handler = [PSCustomObject]@{
            type = "command"
            command = $hookCommand
            timeout = 3
        }
        $group = [PSCustomObject]@{
            matcher = $Matcher
            hooks = @($handler)
        }
        $groups += $group
    }
    $settings.hooks | Add-Member -MemberType NoteProperty -Name $EventName `
        -Value @($groups) -Force
}

Add-SkillHook -EventName "PreToolUse" -Matcher "^Skill$"
Add-SkillHook -EventName "UserPromptExpansion" -Matcher ""

# Claude 세션이 시작되면 위젯도 켠다 — 이미 떠 있으면 예약 작업이 무시되고
# 조용히 끝난다(exit 0). 훅에서 EXE를 직접 실행하면 Claude 데스크톱(MSIX)
# 컨테이너 신원을 상속받아 %APPDATA% 쓰기가 패키지 그림자로 격리되므로
# (알림 읽음 상태 분열 사고), 위에서 등록한 예약 작업을 경유해 띄운다.
$startGroups = @()
$startProp = $settings.hooks.PSObject.Properties["SessionStart"]
if ($startProp) { $startGroups = @($startProp.Value) }
$startExists = $false
foreach ($group in $startGroups) {
    foreach ($handler in @($group.hooks)) {
        if (Test-WidgetCommand 'SessionStart' $handler.command) {
            $handler.command = $startCommand
            $startExists = $true
        }
    }
}
if (-not $startExists) {
    $startGroups += [PSCustomObject]@{
        matcher = ""
        hooks = @([PSCustomObject]@{
            type = "command"; command = $startCommand; timeout = 5
        })
    }
}
$settings.hooks | Add-Member -MemberType NoteProperty -Name "SessionStart" `
    -Value @($startGroups) -Force

Save-WidgetSettings $settings $settingsHash
$changedSettings = $true

Write-Host '[4/5]' (Get-SetupText '루틴 알림 설정' 'Setting up routine alerts' '定期通知を設定中')
# 예약 작업(루틴)이 결과 한 줄을 남길 때 쓰는 스크립트. 위젯은 그 로그를 읽어
# 안 읽은 알림 개수를 작업표시줄에 띄운다. 루틴 쪽 배선은 사용자가 하며,
# 규약은 README의 "루틴 알림"을 참조한다. 없으면 알림 기능만 조용히 쉰다.
$notifySource = Join-Path $repo "notify.ps1"
if ((Test-Path -LiteralPath $notifySource) -and (Test-WidgetWriter)) {
    New-Item -ItemType Directory -Path $tasksDir -Force | Out-Null
    Copy-FileWithRetry $notifySource $writer
    [IO.File]::WriteAllText($marker, (Get-WriterHash $writer), [Text.Encoding]::ASCII)
}

Write-Host '[5/5]' (Get-SetupText '실행' 'Starting widget' 'ウィジェットを起動中')
# 직접 실행 대신 예약 작업 경유 — 훅과 같은 이유(사용자 신원 보장).
Start-ScheduledTask -TaskName $widgetTask
try { Remove-SetupFiles } catch { Write-Warning $_.Exception.Message }

Write-Host ""
Write-Host (Get-SetupText '설치 완료' 'Installation complete' 'インストール完了') -ForegroundColor Green
