"""把 ROWS 渲染成一本可翻看的 HTML 证据图册，并写出 UI 截图要用的 fixtures.json。"""
from __future__ import annotations

import html
import json
from datetime import datetime

from .common import ASSETS, ROWS, UI, dump

CSS = """
:root { --ink:#111827; --muted:#6b7280; --line:#e5e7eb; --bg:#f8fafc; --brand:#2f6bff;
        --ok:#047857; --okbg:#ecfdf5; --bad:#b91c1c; --badbg:#fef2f2; --warn:#b45309; --warnbg:#fffbeb; }
* { box-sizing: border-box; }
body { margin:0; padding:0 0 60px; background:var(--bg); color:var(--ink);
       font: 14px/1.65 "Segoe UI", "Microsoft YaHei", system-ui, sans-serif; }
.wrap { max-width: 1080px; margin: 0 auto; padding: 0 20px; }
header { background:#fff; border-bottom:1px solid var(--line); padding: 28px 0 20px; margin-bottom: 22px; }
h1 { margin:0 0 6px; font-size: 24px; }
h2 { margin: 34px 0 12px; font-size: 19px; padding-left: 10px; border-left: 4px solid var(--brand); }
h3 { margin: 0; font-size: 16px; }
.sub { color: var(--muted); font-size: 13px; }
.card { background:#fff; border:1px solid var(--line); border-radius:14px; padding:18px 20px; margin:14px 0 22px; }
.card__head { display:flex; align-items:flex-start; justify-content:space-between; gap:14px; margin-bottom:10px; }
.rid { display:inline-block; font-size:12px; font-weight:700; color:var(--brand); background:#eef2ff;
       border-radius:6px; padding:1px 7px; margin-right:8px; vertical-align:2px; }
.badge { font-size:12px; font-weight:700; border-radius:999px; padding:3px 11px; white-space:nowrap; }
.badge--pass { color:var(--ok); background:var(--okbg); }
.badge--fail { color:var(--bad); background:var(--badbg); }
.badge--pending { color:var(--warn); background:var(--warnbg); }
dl { margin: 8px 0 0; }
dt { font-weight:700; font-size:12.5px; color:var(--muted); margin-top:12px; letter-spacing:.3px; }
dd { margin:4px 0 0; }
ol, ul { margin: 4px 0 0; padding-left: 22px; }
li { margin: 2px 0; }
.expect { background:#f9fafb; border-left:3px solid var(--line); padding:8px 12px; border-radius:0 8px 8px 0; }
.actual { background:#f0f6ff; border:1px solid #dbe6ff; border-radius:10px; padding:10px 13px; font-weight:600; }
.call { border:1px solid var(--line); border-radius:10px; margin:8px 0; overflow:hidden; }
.call__head { display:flex; flex-wrap:wrap; align-items:center; gap:10px; padding:8px 12px;
              background:#f9fafb; border-bottom:1px solid var(--line); font-size:12.5px; }
.call__label { font-weight:700; }
code { font-family: Consolas, "Cascadia Mono", monospace; font-size:12.5px; }
pre { margin:0; padding:10px 13px; background:#0f172a; color:#e2e8f0; overflow-x:auto;
      font-family: Consolas, "Cascadia Mono", monospace; font-size:12px; line-height:1.5; }
pre.light { background:#fff; color:#111827; border-top:1px solid var(--line); }
.st { font-weight:700; padding:1px 8px; border-radius:6px; background:#e5e7eb; }
.st--2 { background:var(--okbg); color:var(--ok); }
.st--4 { background:var(--badbg); color:var(--bad); }
figure { margin: 12px 0 0; }
figure img { max-width:100%; border:1px solid var(--line); border-radius:10px; display:block; }
figcaption { color:var(--muted); font-size:12px; margin-top:6px; }
table.sum { width:100%; border-collapse:collapse; background:#fff; border:1px solid var(--line);
            border-radius:12px; overflow:hidden; font-size:13px; }
table.sum th, table.sum td { padding:8px 12px; border-bottom:1px solid var(--line); text-align:left; }
table.sum th { background:#f9fafb; font-size:12.5px; color:var(--muted); }
table.sum tr:last-child td { border-bottom:0; }
.tip { background:#fffbeb; border:1px solid #fde68a; border-radius:10px; padding:12px 14px; font-size:13px; }
a { color: var(--brand); }
"""

BADGES = {
    "pass": ('badge--pass', "脚本实测通过"),
    "fail": ('badge--fail', "脚本实测失败"),
    "pending": ('badge--pending', "待浏览器补测"),
}


def esc(value) -> str:
    return html.escape(str(value), quote=False)


def render_call(entry: dict) -> str:
    label = esc(entry.get("label", ""))
    head = [f'<span class="call__label">{label}</span>']
    if "method" in entry:
        head.append(f'<code>{esc(entry["method"])} {esc(entry.get("url", ""))}</code>')
    if "status" in entry:
        head.append(f'<span class="st st--{str(entry["status"])[0]}">{esc(entry["status"])}</span>')

    body = []
    if entry.get("query"):
        body.append(f'<pre class="light">query: {esc(json.dumps(entry["query"], ensure_ascii=False))}</pre>')
    if entry.get("request") is not None:
        body.append(f'<pre class="light">request body:{esc(chr(10))}{esc(dump(entry["request"]))}</pre>')
    if "response" in entry:
        body.append(f'<pre>response:{esc(chr(10))}{esc(dump(entry["response"]))}</pre>')
    if "method" not in entry and "rows" not in entry and "response" not in entry:
        rest = {k: v for k, v in entry.items() if k != "label"}
        body.append(f'<pre>{esc(dump(rest))}</pre>')
    elif "rows" in entry:
        body.append(f'<pre>{esc(dump(entry["rows"]))}</pre>')
        rest = {k: v for k, v in entry.items() if k not in ("label", "rows")}
        if rest:
            body.append(f'<pre class="light">{esc(dump(rest))}</pre>')
    return f'<div class="call"><div class="call__head">{"".join(head)}</div>{"".join(body)}</div>'


def render_card(row: dict) -> str:
    cls, text = BADGES.get(row["status"], BADGES["pending"])
    steps = "".join(f"<li>{esc(s)}</li>" for s in row["steps"])
    calls = "".join(render_call(c) for c in row["calls"])
    figs = ""
    for rel in row["images"]:
        path = ASSETS / rel
        caption = path.name
        figs += (
            f'<figure><img src="{esc(rel)}" alt="{esc(row["id"])} {esc(caption)}" loading="lazy">'
            f"<figcaption>{esc(caption)}</figcaption></figure>"
        )
    note = f'<dt>备注</dt><dd>{esc(row["note"])}</dd>' if row["note"] else ""
    return (
        f'<article class="card" id="row-{esc(row["id"]).replace("§", "s").replace("-", "-")}">'
        f'<div class="card__head"><h3><span class="rid">{esc(row["id"])}</span>{esc(row["title"])}</h3>'
        f'<span class="badge {cls}">{text}</span></div>'
        f"<dl><dt>怎么做</dt><dd><ol>{steps}</ol></dd>"
        f'<dt>预期</dt><dd class="expect">{esc(row["expect"])}</dd>'
        f"<dt>证据（请求 / 响应原文）</dt><dd>{calls}</dd>"
        f'<dt>实测</dt><dd class="actual">{esc(row["actual"])}</dd>{note}'
        f"<dt>判定（留给你填写）</dt><dd>□ 通过　　□ 退回：______________</dd></dl>"
        f"{figs}</article>"
    )


def render(meta: dict) -> str:
    tasks: dict[str, list[dict]] = {}
    for row in ROWS:
        tasks.setdefault(row["task"], []).append(row)
    counts = {key: sum(1 for r in ROWS if r["status"] == key) for key in ("pass", "fail", "pending")}

    summary = "".join(
        f"<tr><td>{esc(r['id'])}</td><td>{esc(r['title'])}</td>"
        f'<td><span class="badge {BADGES[r["status"]][0]}">{BADGES[r["status"]][1]}</span></td></tr>'
        for r in ROWS
    )
    sections = ""
    for task, rows in tasks.items():
        sections += f"<h2>{esc(task)}</h2>" + "".join(render_card(r) for r in rows)

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>I09 判定证据图册</title><style>{CSS}</style></head>
<body>
<header><div class="wrap">
<h1>I09 客服对话 · 判定证据图册</h1>
<p class="sub">生成时间 {esc(meta['generated_at'])}｜环境 {esc(meta['env'])}｜临时数据前缀 <code>i09ev_</code>
（跑完 <code>scripts/evidence_i09.py --cleanup</code> 清理）</p>
<p class="sub">共 {len(ROWS)} 张卡：脚本实测通过 <b>{counts['pass']}</b>、失败 <b>{counts['fail']}</b>、
待浏览器补测 <b>{counts['pending']}</b>。每张卡的「判定」是空的——那是你的签字位，AI 不预填。</p>
</div></header>
<div class="wrap">
<p class="tip"><b>怎么用</b>：先翻下面的总表，再逐卡看「怎么做 / 预期 / 证据原文 / 实测」。
证据里的绿底 <code>200/201</code> 是成功响应，红底是脚本<b>故意</b>制造的拒绝（409/403/404），用来证明边界生效。
看完把结果写进 <code>docs/acceptance/I09/签署清单.md</code> 的 18 行判定列。</p>
<h2>总表</h2>
<table class="sum"><thead><tr><th style="width:70px">卡号</th><th>检查项</th><th style="width:130px">脚本结论</th></tr></thead>
<tbody>{summary}</tbody></table>
{sections}
</div></body></html>
"""


def write_html(meta: dict) -> "object":
    ASSETS.mkdir(parents=True, exist_ok=True)
    UI.mkdir(parents=True, exist_ok=True)
    path = ASSETS / "evidence-i09.html"
    path.write_text(render(meta), encoding="utf-8")
    return path


def write_fixtures(env: dict) -> "object":
    UI.mkdir(parents=True, exist_ok=True)
    data = {
        "base": "http://127.0.0.1:5173",
        "password": env["password"],
        "owner": env["owner"].username,
        "stranger": env["stranger"].username,
        "admin": env["admin"].username,
        "agent": env["a1"].username,
        "conversations": {
            "active_for_poll": int(env.get("poll_conv") or 0),
            "closed": int(env.get("t03_conv") or 0),
            "for_stranger": int(env.get("race_conv") or 0),
        },
    }
    path = UI / "fixtures.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def meta_now(env: dict) -> dict:
    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M (UTC+8)"),
        "env": f"MariaDB + DRF 进程内调用；Python {env['py']}",
    }
