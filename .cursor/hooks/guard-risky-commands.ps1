#!/usr/bin/env pwsh
<#
.SYNOPSIS
    Cursor beforeShellExecution 钩子：硬拦「远端写入 / 不可逆破坏」，其余一律放行。

.DESCRIPTION
    输入：Cursor 通过 stdin 传入 JSON（含 command 字段）。
    输出：{"permission":"deny",...} 或 {"permission":"allow"}

    为什么用 deny 而不是 ask（2026-12-01 实测结论）
    -----------------------------------------------
    开了全自动（permissions.json 的 approvalMode=unrestricted）之后，
    beforeShellExecution 返回 "ask" **不会**弹出确认，命令照样执行
    （实测：`git tag -d zzz-nonexistent-probe` 钩子回 ask，命令仍然跑完）。
    也就是说 ask 在剪贴板里是"提示性"的，不是"强制性"的。
    因此需要人确认的动作只能用 deny 硬拦：Agent 无法执行，必须由本人动手。

    分工：
      - Cursor 全自动（approvalMode=unrestricted）负责「不要一直点同意」；
      - 本钩子负责「推送 / 打标签 / 删库 这类必须人来做」的硬边界。

    放行范围（构建产物清理、本地数据库导入导出、日常 git）都在规则之外，
    不参与判断，所以日常命令零额外确认。

.EXAMPLE
    '{"command":"git push origin main"}' | pwsh -NoProfile -File .cursor/hooks/guard-risky-commands.ps1
#>
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$ErrorActionPreference = 'Stop'

function Out-Allow {
    [Console]::Out.WriteLine('{"permission":"allow"}')
    exit 0
}

function Out-Deny {
    param([string]$Reason, [string]$Command)

    $payload = [ordered]@{
        permission    = 'deny'
        user_message  = ("已被项目钩子硬拦截：{0}`n`n命令：{1}`n`n这类操作需要你本人执行（Agent 侧不代跑）。" -f $Reason, $Command)
        agent_message = ("Hook 硬拦截：{0}。不要改写命令绕过；请把命令原样交给用户，由用户本人执行。" -f $Reason)
    }
    [Console]::Out.WriteLine(($payload | ConvertTo-Json -Compress -Depth 3))
    exit 0
}

# --- 读输入 ---------------------------------------------------------------
try {
    $raw = [Console]::In.ReadToEnd()
    $payload = $raw | ConvertFrom-Json -ErrorAction Stop
} catch {
    # 解析失败就放行：钩子自己坏掉不该把终端卡死，真正的兜底是 deny 规则本身。
    Out-Allow
}

$command = ''
foreach ($name in @('command', 'shell_command', 'cmd')) {
    $value = $payload.$name
    if ($value -is [string] -and $value.Trim().Length -gt 0) { $command = $value; break }
}
if ([string]::IsNullOrWhiteSpace($command)) { Out-Allow }

# --- 规则表 ---------------------------------------------------------------
# 用单引号字符串，避免 PowerShell 把 $ 当变量。
# 只列「必须人来做」的动作；其余不匹配即放行。
#
# 受保护的「目录根」：仓库根、用户目录（其子路径不受保护）
$ROOT = '(D:\\myProject\\?|C:\\Users(\\[^\\\s"'']+)?\\?)'
# 用户目录下这几个「数据目录」整删同样不可接受（临时目录/AppData 不在其中，避免误伤日常清理）
$USERDATA = '(C:\\Users\\[^\\\s"'']+\\(Documents|Desktop|Downloads|Pictures|Videos|Music|OneDrive)\b|\$HOME\b)'
# 命令位前缀：行首，或 ; && || 管道 换行之后
$CMD = '(^|[;&|]+|\r?\n)\s*'

$rules = @(
    @{
        regex  = $CMD + 'git(\s+-C\s+\S+)?\s+push(\s|$)'
        reason = 'git push 会写远端共享分支，按项目纪律由本人推送'
    },
    @{
        regex  = $CMD + 'git(\s+-C\s+\S+)?\s+tag\s+(-a|-s|-d|--annotate|--delete)'
        reason = '打标签或删标签会改动基线记录，baseline-* 只能由本人确认后打'
    },
    @{
        regex  = $CMD + 'git(\s+-C\s+\S+)?\s+(reset\s+--hard|clean\s+-[a-zA-Z]*f)'
        reason = 'reset --hard / clean -f 会丢弃未提交改动，不可逆'
    },
    @{
        regex  = $CMD + '(npm\s+publish|docker\s+push|gh\s+release\s+create|twine\s+upload)\b'
        reason = '发布产物会被外部消费，需本人确认版本与内容'
    },
    @{
        regex  = $CMD + 'ssh\b'
        reason = '登录远端主机可能影响部署现场，需本人执行'
    },
    @{
        regex  = $CMD + 'systemctl\s+(restart|stop|disable|mask)'
        reason = '停止或重启系统服务会中断线上可用性'
    },
    @{
        # 递归删除「仓库根 / 用户目录根」：参数顺序两种都覆盖。
        # 删构建产物（dist、test-results、.pytest_cache、node_modules）与用户目录下的子路径（如临时文件）不在此列。
        regex  = $CMD + 'Remove-Item\b[^\r\n;|]*(-recurse\b|-r\b)[^\r\n;|]*' + $ROOT + '(\s|$|["''])'
        reason = '递归删除仓库根目录或用户目录根不可恢复'
    },
    @{
        regex  = $CMD + 'Remove-Item\s+([''"]?)' + $ROOT + '\1[^\r\n;|]*(-recurse\b|-r\b)'
        reason = '递归删除仓库根目录或用户目录根不可恢复'
    },
    @{
        # 无论是否递归，删掉 .git / .env 都不可恢复
        regex  = $CMD + 'Remove-Item\b[^\r\n;|]*(\\\.git\b|[\\/]\.env\b|\s\.git\b|\s\.env\b)'
        reason = '删除 .git 或 .env 不可恢复'
    },
    @{
        # 用户目录下的文档/桌面/下载等数据目录，整删也不可接受（顺序无关）
        regex  = $CMD + 'Remove-Item\b[^\r\n;|]*' + $USERDATA
        reason = '删除用户数据目录（文档/桌面/下载等）不可恢复'
    },
    @{
        regex  = $CMD + 'rm\s+-[a-zA-Z]*r[a-zA-Z]*f?\s+(/|~|\$HOME)(\s|$)'
        reason = 'rm -rf 到根目录或用户目录不可恢复'
    },
    @{
        # 这两个片段常出现在命令中间（`mysql -e "DROP DATABASE ..."`、`python manage.py flush`），
        # 因此 **不锚命令位**：它们是数据库层破坏，误伤面（提交信息里提到这两个词）小于漏拦面。
        regex  = '\b(DROP\s+DATABASE|manage\.py\s+flush)\b'
        reason = '删库或清空数据不可恢复，需先备份并由本人执行'
    }
)

foreach ($rule in $rules) {
    if ($command -match $rule.regex) {
        Out-Deny -Reason $rule.reason -Command $command
    }
}

Out-Allow
