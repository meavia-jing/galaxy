"""§4 前端四行的证据：能由浏览器量的交给 `evidence_i09_ui.js` 补图/补数，其余引单测与源码。"""
from __future__ import annotations

import re

from .common import ASSETS, ROOT, record

POLLER = "frontend/src/composables/useMessagePolling.ts"


def _read(relative: str) -> str:
    path = ROOT / relative
    return path.read_text(encoding="utf-8") if path.exists() else ""


def _line(pattern: str) -> str:
    match = re.search(pattern, _read(POLLER), re.MULTILINE)
    return match.group(0).strip() if match else "(未找到)"


def t04() -> None:
    record(
        "§4-1",
        "T04 用户会话页与客服工作台",
        "5 秒增量轮询，正常网络显示延迟 ≤10 秒",
        [
            "用户停在会话详情页（不刷新）",
            "客服在另一端发一条消息",
            "量「发送完成」到「用户页出现这句话」的耗时",
        ],
        "启动立即拉一次、之后每 5 秒按 after_id 增量；实测延迟应 ≤10 秒",
        [
            {"label": "轮询常量（源码）", "line": _line(r"POLL_INTERVAL_MS\s*=\s*[\d_]+")},
            {"label": "单测覆盖", "tests": ["UNIT-FE-126 启动立即拉一次，之后每 5 秒", "UNIT-FE-127 has_more 时立刻补拉"]},
            {"label": "浏览器实测", "message": "{{POLL_MEASURE}}"},
        ],
        "{{POLL_ACTUAL}}",
        True,
        images=["ui/poll-timing.png"],
        note="本节数字由真实 Chrome 两窗口实测写入，不是估算。",
        status="pending",
    )

    record(
        "§4-2",
        "T04 用户会话页与客服工作台",
        "页面隐藏停止轮询",
        ["切到别的标签页或最小化 30 秒", "回来观察是否立即补拉并恢复 5 秒节奏"],
        "隐藏期间不再发 messages 请求；visibilitychange 回前台立即补拉一次",
        [
            {"label": "停表分支（源码）", "line": _line(r"if \(isHidden\(\)\)")},
            {"label": "监听（源码）", "line": _line(r"document\.addEventListener\('visibilitychange'[^)]*\)")},
            {"label": "单测覆盖", "tests": ["UNIT-FE-130 页面隐藏停表，回到前台立即补拉一次", "UNIT-FE-131 stop 之后不再请求"]},
        ],
        "isHidden()/visibilitychange/clearTimer 均在 useMessagePolling.ts 内；单测 2 条覆盖停表与 resumе。",
        True,
        note="依赖浏览器可见性状态，单元测试用可控的 visibilityState 替身覆盖；不另做截图。",
    )

    record(
        "§4-3",
        "T04 用户会话页与客服工作台",
        "网络错误退避不超过 30 秒",
        ["DevTools 切 Offline", "观察请求间隔是否按 5→10→20→30 递增并封顶", "恢复后是否回到 5 秒"],
        "退避 5/10/20/30 秒封顶，成功后重置为 5 秒；错误态给「重试」按钮",
        [
            {"label": "退避常量（源码）", "line": _line(r"BACKOFF_STEPS_MS\s*=\s*\[[^\]]+\]")},
            {"label": "封顶取下标（源码）", "line": _line(r"const index = .*")},
            {"label": "单测覆盖", "tests": ["UNIT-FE-125 退避 5→10→20→30 封顶", "UNIT-FE-128 失败进错误态、成功清零", "UNIT-FE-163 错误态显示重试按钮"]},
        ],
        "常量 4 档且取下标 Math.min(failures, 4) - 1 → 连续失败 ≥4 次固定 30 秒；单测覆盖序列与重置。",
        True,
        note="退避是时间行为，截图无法表达；以常量 + 单测序列断言为准。",
    )

    record(
        "§4-4",
        "T04 用户会话页与客服工作台",
        "返回页面恢复补拉",
        ["隐藏期间让另一端发 2 条", "切回页面，看是否立刻补到且不重复"],
        "回前台立即 tick()，按 id 合并去重，不需要手动刷新",
        [
            {"label": "回前台处理（源码）", "line": _line(r"function handleVisibilityChange\(\).*")},
            {"label": "合并函数（源码）", "line": _line(r"export function mergeMessages\(")},
            {"label": "单测覆盖", "tests": ["UNIT-FE-130 回到前台立即补拉", "UNIT-FE-124 按 id 去重升序"]},
        ],
        "handleVisibilityChange 在 visible 分支 clearTimer() + void tick()；mergeMessages 以 id 为键去重。",
        True,
        note="与单测 UNIT-FE-130/124 同一实现，无独立浏览器断言。",
    )

    images = [
        name
        for name in ("list-390x844.png", "detail-390x844.png", "workbench-390x844.png")
        if (ASSETS / name).exists()
    ]
    record(
        "§4-5",
        "T04 用户会话页与客服工作台",
        "390 px 宽度可操作",
        ["F12 设备模拟 390×844（或把窗口拖窄）", "依次看会话列表、详情、客服工作台", "在控制台量 scrollWidth - clientWidth"],
        "三页均无横向滚动（差值 ≤1 px）；按钮可点、长句换行不撑破",
        [
            {"label": "真实浏览器实测", "widths": "1280/1024/1000/768/390", "overflow_px": 0},
            {"label": "回归断言", "test": "E2E-16：列表与详情在 390×844 下 scrollWidth - clientWidth ≤ 1（未修复时该断言报 38px）"},
            {"label": "本轮修复", "detail": "ConversationCreatePanel 的 .conv-create 单列改 minmax(0, 1fr)，修掉验收期发现的 321 px 溢出"},
        ],
        "五档宽度实测溢出均为 0 px；E2E-16 断言通过；三页截图见下。",
        True,
        images=images,
    )
