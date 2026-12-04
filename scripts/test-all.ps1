#Requires -Version 7.0
<#
.SYNOPSIS
    回归编排：一条命令跑完冒烟 / pytest / Vitest（提交前再跑 E2E 等），只输出一份摘要。

.DESCRIPTION
    对应 docs/testing/测试计划.md §7 的门禁节奏与 §10 的 B8。三种模式：

    -Fast   开发循环（约 25 秒）：冒烟 + pytest --no-cov + Vitest。
            跑得勤，不算覆盖率，不跑 E2E。
    默认    提交前（约 2 分钟）：Fast 的内容 + 带覆盖率的一次 pytest（含门槛校验）
            + typecheck + 契约 + 迁移 + 进度一致性 + E2E。
    -Full   发版前：默认的全部 + 前端生产构建（npm run build）。

    设计取舍：覆盖率统计每轮多花约 3 秒，开发循环用 --no-cov，
    只在提交前跑一次带 coverage 的，避免「为了看一眼红绿」付全价。

.PARAMETER Fast
    开发循环模式：跳过覆盖率、E2E、契约、迁移、构建。

.PARAMETER Full
    发版前模式：在默认之上追加前端生产构建。

.PARAMETER SkipE2E
    跳过 E2E（页面已单独验证，或本地 5173/8000 没起）。

.PARAMETER MinCoverage
    覆盖率下限（百分数）。默认 86.2（I04-T02 实测门禁基线），
    低于该值即判定回归失败，见 docs/testing/覆盖率基线.md 的棘轮规则。

.EXAMPLE
    pwsh -File scripts/test-all.ps1 -Fast          # 开发循环

.EXAMPLE
    pwsh -File scripts/test-all.ps1                # 提交前

.EXAMPLE
    pwsh -File scripts/test-all.ps1 -Full          # 发版前（含前端构建）

.NOTES
    退出码：全部通过为 0，任一失败为 1。
    报告：docs/testing/reports/test-all-<时间戳>-<模式>.json
#>
[CmdletBinding()]
param(
    [switch]$Fast,
    [switch]$Full,
    [switch]$SkipE2E,
    [double]$MinCoverage = 86.2
)

$ErrorActionPreference = 'Continue'
$repoRoot = Split-Path -Parent $PSScriptRoot
$venvPython = Join-Path $repoRoot '.venv\Scripts\python.exe'
$backendDir = Join-Path $repoRoot 'backend'
$frontendDir = Join-Path $repoRoot 'frontend'
$reportDir = Join-Path $repoRoot 'docs/testing/reports'
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'

$mode = if ($Fast) { 'fast' } elseif ($Full) { 'full' } else { 'commit' }
$script:steps = [System.Collections.Generic.List[object]]::new()
$startedAt = Get-Date

# 环境隔离：进程级 DB_* 覆盖会让整轮门禁连到「排练库」，而开发服务器仍连 .env 里的库，
# 于是 E2E 里「页面写的」和「manage.py 子进程读的」不是同一个库，表现为莫名其妙的假红
# （I10 排障实录：残留 DB_PORT=3307 导致通知消费扫了另一个库）。门禁只认各环境 .env。
$dbOverrides = @(Get-ChildItem Env:DB_* -ErrorAction SilentlyContinue)
if ($dbOverrides.Count -gt 0) {
    $listed = ($dbOverrides | ForEach-Object { "$($_.Name)=$($_.Value)" }) -join ', '
    Write-Host "[WARN] 已清除进程级 DB_* 覆盖，改用 .env：$listed" -ForegroundColor Yellow
    $dbOverrides | ForEach-Object { Remove-Item "Env:$($_.Name)" -ErrorAction SilentlyContinue }
}

function Write-Head {
    param([string]$Text)
    Write-Host ''
    Write-Host "== $Text ==" -ForegroundColor Cyan
}

function Add-Step {
    param([string]$Name, [bool]$Ok, [double]$Seconds, [string]$Detail)

    $script:steps.Add([pscustomobject]@{
            name    = $Name
            ok      = $Ok
            seconds = [math]::Round($Seconds, 1)
            detail  = $Detail
        })
    $color = if ($Ok) { 'Green' } else { 'Red' }
    $mark = if ($Ok) { 'PASS' } else { 'FAIL' }
    Write-Host ("[{0}] {1} ({2:N1}s) {3}" -f $mark, $Name, $Seconds, $Detail) -ForegroundColor $color
}

function Invoke-Step {
    <#
        执行一条命令，把退出码与输出收敛成一条结果。
        原生命令不抛异常，退出码统一从 $LASTEXITCODE 取。
    #>
    param([string]$Name, [scriptblock]$Action, [scriptblock]$Detail)

    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $output = ''
    $code = 0
    try {
        $output = & $Action 2>&1 | Out-String
        $code = $LASTEXITCODE
        if ($null -eq $code) { $code = 0 }
    } catch {
        $output = $_.Exception.Message
        $code = 1
    }
    $sw.Stop()

    $detailText = if ($Detail) { & $Detail $output $code } else { "退出码 $code" }
    Add-Step -Name $Name -Ok ($code -eq 0) -Seconds $sw.Elapsed.TotalSeconds -Detail $detailText
    return [pscustomobject]@{ Ok = ($code -eq 0); Output = $output; Code = $code }
}

function Get-Match {
    param([string]$Text, [string]$Pattern, [int]$Group = 1)
    $m = [regex]::Match($Text, $Pattern)
    if ($m.Success) { return $m.Groups[$Group].Value }
    return ''
}

# --- 0. 环境前置：清理会静默跳过用例的环境变量 -----------------------------
if ($env:DJANGO_SETTINGS_MODULE) {
    Write-Host ("[WARN] 检测到 DJANGO_SETTINGS_MODULE={0}，本轮已清除。" -f $env:DJANGO_SETTINGS_MODULE) -ForegroundColor Yellow
    Write-Host '       保留它会让 5 条 TTL 用例静默跳过、整轮从 15 秒涨到 200 秒（docs/交接文档.md §5.8）。' -ForegroundColor Yellow
}
Remove-Item Env:DJANGO_SETTINGS_MODULE -ErrorAction SilentlyContinue

if (-not (Test-Path $venvPython)) {
    Write-Host "[FAIL] 找不到 venv 解释器：$venvPython" -ForegroundColor Red
    exit 1
}

$covNote = if ($Fast) { '不校验' } else { "$MinCoverage%" }
Write-Host ("test-all 模式={0} 覆盖率下限={1}" -f $mode, $covNote) -ForegroundColor DarkGray

# --- 1. 冒烟（14 项，约 1 秒）--------------------------------------------
Write-Head '冒烟'
$smoke = Invoke-Step -Name '冒烟 14 项' -Action {
    & pwsh -NoProfile -File (Join-Path $repoRoot 'scripts/smoke.ps1')
} -Detail {
    param($out, $code)
    $line = Get-Match $out '冒烟 (\d+/\d+) 通过'
    if ($line) { "$line 通过" } else { "退出码 $code" }
}

# --- 2. 后端 pytest -------------------------------------------------------
Write-Head '后端 pytest'

if ($Fast) {
    $pytest = Invoke-Step -Name 'pytest（--no-cov 开发循环）' -Action {
        Push-Location $backendDir
        try { & $venvPython -m pytest --no-cov } finally { Pop-Location }
    } -Detail {
        param($out, $code)
        $parts = @()
        $passed = Get-Match $out '(\d+) passed'
        $failed = Get-Match $out '(\d+) failed'
        $skipped = Get-Match $out '(\d+) skipped'
        if ($passed) { $parts += "$passed passed" }
        if ($failed) { $parts += "$failed failed" }
        if ($skipped) { $parts += "$skipped skipped" }
        if ($parts.Count -eq 0) { $parts += "退出码 $code" }
        ($parts -join ' / ') + '（未统计覆盖率）'
    }
} else {
    $pytest = Invoke-Step -Name 'pytest（含覆盖率）' -Action {
        Push-Location $backendDir
        try { & $venvPython -m pytest } finally { Pop-Location }
    } -Detail {
        param($out, $code)
        $parts = @()
        $passed = Get-Match $out '(\d+) passed'
        $failed = Get-Match $out '(\d+) failed'
        $cov = Get-Match $out '(?m)^TOTAL\s+\d+\s+\d+\s+\d+\s+\d+\s+(\d+(?:\.\d+)?)%'
        if ($passed) { $parts += "$passed passed" }
        if ($failed) { $parts += "$failed failed" }
        if ($cov) { $parts += "覆盖率 $cov%" }
        if ($parts.Count -eq 0) { $parts += "退出码 $code" }
        $parts -join ' / '
    }

    # 覆盖率门槛单独记一条，避免和「用例是否全绿」混成一个结论
    $covValue = Get-Match $pytest.Output '(?m)^TOTAL\s+\d+\s+\d+\s+\d+\s+\d+\s+(\d+(?:\.\d+)?)%'
    if ($covValue) {
        $covNum = [double]$covValue
        $ok = $covNum -ge $MinCoverage
        $detail = if ($ok) { "$covNum% ≥ $MinCoverage%" } else { "$covNum% < $MinCoverage%（棘轮：不得低于上一门禁基线）" }
        Add-Step -Name '覆盖率门槛' -Ok $ok -Seconds 0 -Detail $detail
    } else {
        Add-Step -Name '覆盖率门槛' -Ok $false -Seconds 0 -Detail '未能从 pytest 输出解析出 TOTAL 覆盖率'
    }
}

# --- 3. 前端单测 ---------------------------------------------------------
Write-Head '前端单测'
$vitest = Invoke-Step -Name 'Vitest' -Action {
    Push-Location $frontendDir
    try { & npm run test --silent } finally { Pop-Location }
} -Detail {
    param($out, $code)
    $tests = Get-Match $out 'Tests\s+(\d+) passed'
    if ($tests) { "$tests 条通过" } elseif ($out -match 'failed') { '存在失败' } else { "退出码 $code" }
}

if (-not $Fast) {
    # --- 4. 前端类型检查 ---------------------------------------------------
    Write-Head '前端类型检查'
    $null = Invoke-Step -Name 'typecheck' -Action {
        Push-Location $frontendDir
        try { & npm run typecheck } finally { Pop-Location }
    } -Detail {
        param($out, $code)
        if ($code -eq 0) { '无类型错误' } else { '存在类型错误' }
    }

    Write-Head '契约与迁移'
    # --- 5. 契约校验 -------------------------------------------------------
    $null = Invoke-Step -Name 'spectacular --validate' -Action {
        Push-Location $backendDir
        try { & $venvPython manage.py spectacular --validate } finally { Pop-Location }
    } -Detail {
        param($out, $code)
        if ($code -ne 0) { "退出码 $code，需人工查看完整输出" }
        else {
            $errors = ([regex]::Matches($out, '(?m)^\s*Error #\d+')).Count
            $warnings = ([regex]::Matches($out, '(?m)^\s*Warning #\d+')).Count
            "$errors 错误 $warnings 警告"
        }
    }

    # --- 6. 迁移一致性 -----------------------------------------------------
    $null = Invoke-Step -Name 'makemigrations --check' -Action {
        Push-Location $backendDir
        try { & $venvPython manage.py makemigrations --check --dry-run } finally { Pop-Location }
    } -Detail {
        param($out, $code)
        if ($out -match 'No changes detected') { 'No changes detected' } else { '存在未生成的迁移' }
    }

    # --- 7. 进度一致性（数字唯一来源是 count-progress.py） -----------------
    $null = Invoke-Step -Name 'count-progress --check' -Action {
        Push-Location $repoRoot
        try { & python scripts/count-progress.py --check } finally { Pop-Location }
    } -Detail {
        param($out, $code)
        if ($out -match '进度行与逐任务统计一致') { '计划文档与统计一致' } else { '进度行与统计不一致' }
    }

    # --- 8. E2E（只在提交前/发版前跑；开发循环用 Vitest 即可） --------------
    if ($SkipE2E) {
        Write-Host '[SKIP] E2E 按要求跳过（-SkipE2E）' -ForegroundColor DarkYellow
    } else {
        Write-Head 'E2E'
        $null = Invoke-Step -Name 'Playwright E2E' -Action {
            Push-Location $frontendDir
            try { & npm run test:e2e } finally { Pop-Location }
        } -Detail {
            param($out, $code)
            $n = Get-Match $out '(\d+) passed'
            if ($n) { "$n 条通过" } else { "退出码 $code" }
        }
    }
}

if ($Full) {
    # --- 9. 前端生产构建（发版前必做；dist 长期未重建是已知遗留） ----------
    Write-Head '前端构建'
    $null = Invoke-Step -Name 'npm run build' -Action {
        Push-Location $frontendDir
        try { & npm run build } finally { Pop-Location }
    } -Detail {
        param($out, $code)
        if ($code -eq 0) { '构建成功' } else { '构建失败' }
    }
}

# --- 汇总 -----------------------------------------------------------------
$finishedAt = Get-Date
$failed = @($script:steps | Where-Object { -not $_.ok })
$exitCode = if ($failed.Count -gt 0) { 1 } else { 0 }

Write-Host ''
Write-Host '== 汇总 ==' -ForegroundColor Cyan
$script:steps | ForEach-Object {
    $mk = if ($_.ok) { 'PASS' } else { 'FAIL' }
    Write-Host ("  {0} {1,-24} {2,6:N1}s  {3}" -f $mk, $_.name, $_.seconds, $_.detail)
}

if (-not (Test-Path $reportDir)) { New-Item -ItemType Directory -Path $reportDir -Force | Out-Null }
$reportPath = Join-Path $reportDir "test-all-$stamp-$mode.json"
[pscustomobject]@{
    mode         = $mode
    started_at   = $startedAt.ToString('yyyy-MM-dd HH:mm:ss')
    seconds      = [math]::Round(($finishedAt - $startedAt).TotalSeconds, 1)
    min_coverage = if ($Fast) { $null } else { $MinCoverage }
    exit_code    = $exitCode
    steps        = $script:steps
} | ConvertTo-Json -Depth 5 | Set-Content -Path $reportPath -Encoding utf8

$color = if ($exitCode -eq 0) { 'Green' } else { 'Red' }
$verdict = if ($exitCode -eq 0) { '全绿' } else { "$($failed.Count) 项失败" }
Write-Host ("test-all {0}：{1}/{2} 通过，模式 {3}，用时 {4:N1}s" -f $verdict, ($script:steps.Count - $failed.Count), $script:steps.Count, $mode, ($finishedAt - $startedAt).TotalSeconds) -ForegroundColor $color
Write-Host "报告：$reportPath" -ForegroundColor DarkGray

if ($exitCode -ne 0) {
    Write-Host '失败项：' -ForegroundColor Red
    $failed | ForEach-Object { Write-Host ("  - {0}: {1}" -f $_.name, $_.detail) -ForegroundColor Red }
}

exit $exitCode
