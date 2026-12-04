# I10-T03 双库兼容验证：同一份代码在 MariaDB 10.11 与 MySQL 8.0 上迁移 + 全量 pytest。
#
# 前置（WSL 侧）：
#   bash scripts/i10/01-isolated-services.sh   # MariaDB 10.11 :3307
#   bash scripts/i10/12-mysql8-isolated.sh     # MySQL 8.0  :3308
#
# 用法（仓库根目录，PowerShell）：
#   pwsh -File scripts/i10/13-dual-db.ps1 -Target mariadb
#   pwsh -File scripts/i10/13-dual-db.ps1 -Target mysql
#   pwsh -File scripts/i10/13-dual-db.ps1 -Target mysql -SkipTests   # 只迁移
#
# 产物：docs/testing/reports/compat-<target>-<时间戳>.json 与 .log
# 说明：不带参数时选 mariadb；测试库由 Django 自动创建/销毁（test_<DB_NAME>）。
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('mariadb', 'mysql')]
    [string]$Target,
    [switch]$SkipTests
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot | Split-Path -Parent
$backend = Join-Path $root 'backend'
$python = Join-Path $root '.venv\Scripts\python.exe'
$outDir = Join-Path $root 'docs\testing\reports'
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$logPath = Join-Path $outDir "compat-$Target-$stamp.log"
$jsonPath = Join-Path $outDir "compat-$Target-$stamp.json"

$cfg = @{
    mariadb = @{ Port = 3307; Db = 'shop_mariadb'; Expect = '10.11'; Label = 'MariaDB 10.11' }
    mysql   = @{ Port = 3308; Db = 'shop_mysql8'; Expect = '8.0'; Label = 'MySQL 8.0' }
}[$Target]
$dbPassword = 'i10-rehearsal-pass'

$log = [System.Collections.Generic.List[string]]::new()
function Note([string]$line) {
    Write-Host $line
    $log.Add($line)
}

$saved = @{}
foreach ($key in 'DB_ENGINE', 'DB_NAME', 'DB_USER', 'DB_PASSWORD', 'DB_HOST', 'DB_PORT', 'DJANGO_SETTINGS_MODULE') {
    $saved[$key] = [Environment]::GetEnvironmentVariable($key, 'Process')
}

$result = [ordered]@{
    target        = $Target
    label         = $cfg.Label
    host          = '127.0.0.1'
    port          = $cfg.Port
    database      = $cfg.Db
    started_at    = (Get-Date).ToString('o')
    server        = $null
    migrations    = $null
    tables        = $null
    migrate_check = $null
    migrate_seconds = $null
    tests         = $null
    git_commit    = (& git -C $root rev-parse --short HEAD)
    ok            = $false
}

Push-Location $backend
try {
    $env:DB_ENGINE = 'mysql'
    $env:DB_NAME = $cfg.Db
    $env:DB_USER = 'shop'
    $env:DB_PASSWORD = $dbPassword
    $env:DB_HOST = '127.0.0.1'
    $env:DB_PORT = "$($cfg.Port)"
    # 让 manage.py 用 development（pytest 自己会切 test），避免读到外部残留。
    Remove-Item Env:DJANGO_SETTINGS_MODULE -ErrorAction SilentlyContinue

    Note "== $($cfg.Label) @ 127.0.0.1:$($cfg.Port)/$($cfg.Db) =="
    Note "git $(git -C $root rev-parse --short HEAD)  开始 $(Get-Date -Format 'HH:mm:ss')"

    # 0) 服务端自报版本（证明连的确实是目标库）
    $serverLine = & $python manage.py shell -c 'from django.db import connection; c = connection.cursor(); c.execute("select version()"); print(c.fetchone()[0])'
    $result.server = ($serverLine | Select-Object -Last 1).Trim()
    Note "服务端版本：$($result.server)"
    if ($result.server -notlike "*$($cfg.Expect)*") {
        throw "版本不符：期望含 $($cfg.Expect)，实际 $($result.server)"
    }

    # 1) 迁移（空库 → 全量 schema）
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $migrateOut = & $python manage.py migrate --noinput 2>&1
    $sw.Stop()
    $result.migrate_seconds = [math]::Round($sw.Elapsed.TotalSeconds, 2)
    if ($LASTEXITCODE -ne 0) {
        $migrateOut | ForEach-Object { $_.ToString() } | Add-Content $logPath
        throw "migrate 失败（退出码 $LASTEXITCODE）"
    }
    Note "migrate 完成：$($result.migrate_seconds)s"

    $applied = (& $python manage.py showmigrations --plan 2>&1) | Where-Object { $_ -match '\[X\]' }
    $pending = (& $python manage.py showmigrations --plan 2>&1) | Where-Object { $_ -match '\[ \]' }
    $result.migrations = @{ applied = @($applied).Count; pending = @($pending).Count }
    Note "迁移：已应用 $(@($applied).Count)，未应用 $(@($pending).Count)"

    $result.tables = [int]((& $python manage.py shell -c 'from django.db import connection; print(len(connection.introspection.table_names()))' | Select-Object -Last 1).Trim())
    Note "表数量：$($result.tables)"

    $checkOut = & $python manage.py migrate --check 2>&1
    $result.migrate_check = ($LASTEXITCODE -eq 0)
    Note "migrate --check：$(if ($result.migrate_check) { '无待生成' } else { '仍有待生成 → 失败' })"

    # 2) 全量 pytest（--no-cov：不覆盖 T01 的覆盖率产物）
    if (-not $SkipTests) {
        Note "开始全量 pytest（--no-cov）…"
        $sw = [System.Diagnostics.Stopwatch]::StartNew()
        $pytestOut = & $python -m pytest --no-cov 2>&1
        $pytestExit = $LASTEXITCODE
        $sw.Stop()
        $text = $pytestOut | ForEach-Object { $_.ToString() }
        $text | Add-Content $logPath
        $summary = ($text | Where-Object { $_ -match '\d+ (passed|failed|error)' } | Select-Object -Last 1)
        $result.tests = @{
            exit_code = $pytestExit
            seconds   = [math]::Round($sw.Elapsed.TotalSeconds, 2)
            summary   = "$summary".Trim()
        }
        Note "pytest：$summary（$($result.tests.seconds)s，退出码 $pytestExit）"
    }

    $result.ok = ($result.migrations.pending -eq 0) -and $result.migrate_check -and
        ($SkipTests -or ($result.tests.exit_code -eq 0))
}
catch {
    Note "[FAIL] $($_.Exception.Message)"
    $result.ok = $false
}
finally {
    foreach ($key in $saved.Keys) {
        if ($null -eq $saved[$key]) {
            Remove-Item "Env:$key" -ErrorAction SilentlyContinue
        }
        else {
            Set-Item "Env:$key" $saved[$key]
        }
    }
    Pop-Location
}

$result.finished_at = (Get-Date).ToString('o')
New-Item -ItemType Directory -Force -Path $outDir | Out-Null
$result | ConvertTo-Json -Depth 6 | Set-Content -Path $jsonPath -Encoding utf8
$log | Set-Content -Path $logPath -Encoding utf8
Note "产物：$jsonPath"
if ($result.ok) {
    Note "[PASS] $($cfg.Label) 兼容验证通过"
    exit 0
}
Note "[FAIL] $($cfg.Label) 兼容验证未通过"
exit 1
