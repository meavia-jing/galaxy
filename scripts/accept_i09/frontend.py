"""T04：会话页、客服工作台与轮询控制——静态结构证据（不依赖浏览器）。

为什么用静态检查：这 5 条验收的「5 秒 / 隐藏停表 / 退避 30 秒 / 回前台补拉 / 390 px」
在 `UNIT-FE-119~168` 与 `E2E-16` 里已实跑；本模块只补一组能在验收现场一条命令复现的
结构证据（文件在位、常量正确、无富文本出口、路由与入口已挂），
避免「代码被人改回去但没人发现」。390 px 仍需签署时用浏览器复核一次（见签署清单 §4）。
"""
from __future__ import annotations

import re
from pathlib import Path

from .common import record

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"

REQUIRED_FILES = {
    "接口层": "src/api/conversations.ts",
    "类型定义": "src/api/conversationTypes.ts",
    "轮询内核": "src/composables/useMessagePolling.ts",
    "用户会话列表": "src/views/ConversationsView.vue",
    "会话详情": "src/views/ConversationDetailView.vue",
    "发起会话面板": "src/components/ConversationCreatePanel.vue",
    "消息列表": "src/components/ConversationMessageList.vue",
    "消息输入框": "src/components/ConversationComposer.vue",
    "客服工作台": "src/views/SupportWorkbenchView.vue",
}

# 会话相关的前端源文件：正文一律文本插值，禁止富文本出口。
PLAIN_TEXT_FILES = (
    "src/components/ConversationMessageList.vue",
    "src/components/ConversationComposer.vue",
    "src/views/ConversationDetailView.vue",
)

# 390 px 下最容易撑破视口的页面。
NARROW_SCREEN_FILES = (
    "src/views/ConversationsView.vue",
    "src/views/ConversationDetailView.vue",
    "src/views/SupportWorkbenchView.vue",
    "src/components/ConversationMessageList.vue",
    "src/components/ConversationComposer.vue",
    "src/components/ConversationCreatePanel.vue",
)

FORBIDDEN_MARKERS = ("v-html", "innerHTML", "insertAdjacentHTML", "outerHTML")
POLLER = "src/composables/useMessagePolling.ts"


def _read(relative: str) -> str:
    path = FRONTEND / relative
    return path.read_text(encoding="utf-8") if path.exists() else ""


def _strip_comments(source: str) -> str:
    """注释里会写「禁止 v-html」，只有真实代码才算命中。"""
    source = re.sub(r"<!--.*?-->", "", source, flags=re.DOTALL)
    source = re.sub(r"/\*.*?\*/", "", source, flags=re.DOTALL)
    return re.sub(r"^\s*//.*$", "", source, flags=re.MULTILINE)


def _line(relative: str, pattern: str) -> str:
    match = re.search(pattern, _read(relative), re.MULTILINE)
    return match.group(0) if match else ""


def files_check() -> None:
    missing = [
        f"{label}({path})" for label, path in REQUIRED_FILES.items() if not (FRONTEND / path).exists()
    ]
    hits = []
    for relative in PLAIN_TEXT_FILES:
        source = _strip_comments(_read(relative))
        hits.extend(f"{relative}:{marker}" for marker in FORBIDDEN_MARKERS if marker in source)
    record(
        "L0-5 会话前端文件齐备且无富文本出口",
        not missing and not hits,
        f"{len(REQUIRED_FILES)} 个文件，missing={missing or '无'}；"
        f"v-html/innerHTML 命中={hits or '无'}（已排除注释）",
    )


def _interval_check() -> None:
    interval = _line(POLLER, r"POLL_INTERVAL_MS\s*=\s*[\d_]+")
    detail = _read("src/views/ConversationDetailView.vue")
    record(
        "T04-1 5 秒增量轮询（正常网络显示延迟 ≤10 秒）",
        "5_000" in interval
        and "useMessagePolling" in detail
        and "after_id" in _read("src/api/conversations.ts"),
        f"{interval or '缺 POLL_INTERVAL_MS'}；详情页接入={('useMessagePolling' in detail)}；"
        f"接口支持 after_id={'after_id' in _read('src/api/conversations.ts')}"
        "（E2E-16 实测对端 20 秒内可见）",
    )


def _hidden_check() -> None:
    poller = _read(POLLER)
    record(
        "T04-2 页面隐藏停止轮询",
        "visibilityState === 'hidden'" in poller
        and "if (isHidden())" in poller
        and poller.count("clearTimer()") >= 3
        and "visibilitychange" in poller,
        f"isHidden={'有' if 'function isHidden' in poller else '缺失'}，"
        f"tick 内命中停止分支={('if (isHidden())' in poller)}，"
        f"clearTimer 调用 {poller.count('clearTimer()')} 处",
    )


def _backoff_check() -> None:
    steps = _line(POLLER, r"BACKOFF_STEPS_MS\s*=\s*\[[^\]]+\]")
    cap = "Math.min(failures, BACKOFF_STEPS_MS.length) - 1" in _read(POLLER)
    record(
        "T04-3 网络错误退避不超过 30 秒",
        "30_000" in steps and steps.count("_000") == 4 and cap,
        f"{steps or '缺 BACKOFF_STEPS_MS'}；封顶取下标={cap}"
        "（连续失败 ≥4 次固定 30 秒，成功后 tick 重置 failures=0）",
    )


def _resume_check() -> None:
    poller = _read(POLLER)
    handle = re.search(
        r"function handleVisibilityChange\(\).*?\n  \}", poller, re.S | re.M
    )
    body = handle.group(0) if handle else ""
    record(
        "T04-4 返回页面立即补拉（按 id 合并，不重复展示）",
        "clearTimer()" in body and "void tick()" in body and "mergeMessages" in poller,
        f"visibilitychange 处理={'有' if body else '缺失'}，"
        f"回前台立即 tick={('void tick()' in body)}，"
        f"按 id 合并={'new Map' in _read(POLLER)}",
    )


def _narrow_check() -> None:
    wide = []
    wrapped = 0
    for relative in NARROW_SCREEN_FILES:
        source = _read(relative)
        wrapped += 1 if "flex-wrap: wrap" in source else 0
        wide.extend(
            f"{relative}:width {value}px"
            for value in re.findall(r"(?<!max-)(?<!min-)width:\s*(\d{3,})px", source)
            if int(value) > 390
        )
    global_media = "@media (max-width: 390px)" in _read("src/styles.css")
    record(
        "T04-5 390 px 宽度可操作（无固定超宽、关键行可换行）",
        not wide and wrapped >= 4 and global_media and "min-width: 0" in _read(
            "src/components/ConversationCreatePanel.vue"
        ),
        f"固定宽度 >390px={wide or '无'}；flex-wrap 页面 {wrapped}/{len(NARROW_SCREEN_FILES)}；"
        f"全局 390 断点={global_media}（签署时仍建议浏览器 390×844 复核一次）",
    )


def t04_checks() -> None:
    files_check()
    _interval_check()
    _hidden_check()
    _backoff_check()
    _resume_check()
    _narrow_check()
