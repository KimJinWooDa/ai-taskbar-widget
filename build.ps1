param(
    [string]$Python = "python"
)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $MyInvocation.MyCommand.Path
$lock = Join-Path $repo "requirements-build.txt"
$req = Join-Path $repo "requirements.txt"
$id = ((Get-FileHash $lock).Hash.Substring(0,12) + (Get-FileHash $req).Hash.Substring(0,12))
$abi = & $Python -c "import sys; print(sys.implementation.cache_tag)"
if ($LASTEXITCODE -ne 0) { throw "Python unavailable" }
$deps = Join-Path $repo ".build-deps\$abi-$id"
$dist = Join-Path $repo "dist"

Write-Host "[1/3] Build dependencies"
$oldPythonPath = $env:PYTHONPATH
$env:PYTHONPATH = $deps
try {
    $check = @'
import sys, pathlib, importlib.metadata as m
for filename in sys.argv[1:]:
    for line in pathlib.Path(filename).read_text(encoding="utf-8").splitlines():
        if "==" in line:
            package, expected = line.split("==",1)
            try:
                if m.version(package) != expected:
                    sys.exit(1)
            except m.PackageNotFoundError:
                sys.exit(1)
'@
    $check | & $Python - $lock $req
    if ($LASTEXITCODE -ne 0) {
        & $Python -m pip install --target $deps --upgrade -r $lock --quiet
        if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed" }
        $check | & $Python - $lock $req
        if ($LASTEXITCODE -ne 0) { throw "Unexpected build dependencies" }
    }
    Write-Host "[2/3] AI-Skill-Widget.exe"
    & $Python -m PyInstaller `
        --noconfirm --clean --onefile --noconsole `
        --name "AI-Skill-Widget" `
        --distpath $dist `
        --workpath (Join-Path $repo "build\widget") `
        --specpath (Join-Path $repo "build") `
        --hidden-import "pystray._win32" `
        --hidden-import "PIL._tkinter_finder" `
        --exclude-module numpy `
        --add-data "$(Join-Path $repo 'CHANGELOG.md');." `
        --add-data "$(Join-Path $repo 'notify.ps1');." `
        --add-data "$(Join-Path $repo 'hooks\usage-hook.py');hooks" `
        (Join-Path $repo "ClaudeUsageWidget.pyw")
    if ($LASTEXITCODE -ne 0) { throw "위젯 EXE 빌드 실패 ($LASTEXITCODE)" }

    Write-Host "[3/3] SkillEventHook.exe"
    & $Python -m PyInstaller `
        --noconfirm --clean --onefile --console `
        --name "SkillEventHook" --paths $repo `
        --distpath $dist `
        --workpath (Join-Path $repo "build\hook") `
        --specpath (Join-Path $repo "build") `
        (Join-Path $repo "hooks\skill-event-hook.py")
    if ($LASTEXITCODE -ne 0) { throw "훅 EXE 빌드 실패 ($LASTEXITCODE)" }
}
finally {
    $env:PYTHONPATH = $oldPythonPath
}

$version = (Select-String -Path (Join-Path $repo 'ClaudeUsageWidget.pyw') -Pattern '^__version__ = "([^"]+)"').Matches[0].Groups[1].Value
$manifest = @{ version = $version }
foreach ($name in @("AI-Skill-Widget.exe", "SkillEventHook.exe")) {
    $manifest[$name] = "sha256:" + (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $dist $name)).Hash.ToLowerInvariant()
}
[IO.File]::WriteAllText((Join-Path $dist 'build-manifest.json'), ($manifest | ConvertTo-Json), [Text.Encoding]::UTF8)

Write-Host "Built:" -ForegroundColor Green
Write-Host "  $(Join-Path $dist 'AI-Skill-Widget.exe')"
Write-Host "  $(Join-Path $dist 'SkillEventHook.exe')"
