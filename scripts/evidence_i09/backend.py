"""§1~§3 的 13 个可编程场景：真实数据库 + 真实 HTTP 栈，逐行记录请求与响应原文。"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.db import connection

from apps.accounts.models import AuditLog
from apps.support.models import Conversation, Message

from .common import call, claim, client, code_of, fields_of, mk_conv, mk_order, record, send


# ------------------------------------------------------------------ §1 T01
def t01(env: dict) -> None:
    owner, stranger, admin = env["owner"], env["stranger"], env["admin"]

    own = mk_order(owner, env["sku"])
    others = mk_order(stranger, env["sku"])
    created = call("本人订单发起会话", client(owner), "post", "/api/v1/conversations/", data={"order_no": own.order_no})
    dup = call("同一订单再发一次", client(owner), "post", "/api/v1/conversations/", data={"order_no": own.order_no})
    foreign = call("用他人订单号发起", client(owner), "post", "/api/v1/conversations/", data={"order_no": others.order_no})
    missing = call("用不存在的订单号发起", client(owner), "post", "/api/v1/conversations/", data={"order_no": "NOT-EXIST-000"})
    conv_id = int((created.get("response") or {}).get("id") or 0)
    record(
        "§1-1",
        "T01 会话创建与订单关联",
        "用户只能关联本人订单",
        [
            "选中本人订单发起会话",
            "同一订单再发起一次（模拟双击）",
            "把订单号换成他人的 / 不存在的（两者必须同 404 信封）",
        ],
        "本人 201 waiting；重复 409 CONVERSATION_ALREADY_OPEN 且 fields.conversation_id 指向既有会话；他人与不存在同为 404 ORDER_NOT_FOUND，响应体完全一致",
        [created, dup, foreign, missing],
        (
            f"本人 {created['status']}/{created['response'].get('status')}；"
            f"重复 {dup['status']}/{code_of(dup)}，带回 ID 一致="
            f"{fields_of(dup).get('conversation_id') == str(conv_id)}；"
            f"他人 {foreign['status']}/{code_of(foreign)}；不存在 {missing['status']}/{code_of(missing)}；"
            f"两者 error 完全一致={foreign['response'].get('error') == missing['response'].get('error')}"
        ),
        created["status"] == 201
        and created["response"].get("status") == "waiting"
        and dup["status"] == 409
        and fields_of(dup).get("conversation_id") == str(conv_id)
        and foreign["status"] == 404
        and missing["status"] == 404
        and foreign["response"].get("error") == missing["response"].get("error"),
    )

    race = mk_conv(owner, mk_order(owner, env["sku"]))
    barrier = Barrier(2)

    def worker(agent):
        try:
            barrier.wait(timeout=15)
            return claim(client(agent), race.pk)
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(worker, [env["a1"], env["a2"]]))
    race.refresh_from_db()
    winners = sum(1 for r in results if r["status"] == 200)
    losers = sum(1 for r in results if code_of(r) == "CONVERSATION_ALREADY_CLAIMED")
    env["race_conv"], env["winner"] = race.pk, race.assigned_agent
    record(
        "§1-2",
        "T01 会话创建与订单关联",
        "两客服同时领取只有一人成功",
        ["两个客服账号同时点「领取」（这里用 2 个线程 + Barrier 同刻打接口）", "看谁 200、谁 409", "回查库内 assigned_agent 是否唯一"],
        "恰好一个 200（changed=true），另一个 409 CONVERSATION_ALREADY_CLAIMED；库里 assigned_agent 唯一且 status=active",
        results,
        (
            f"200={winners}，409 CONVERSATION_ALREADY_CLAIMED={losers}；"
            f"库内 status={race.status}，assigned_agent="
            f"{race.assigned_agent.nickname if race.assigned_agent else None}"
        ),
        winners == 1 and losers == 1 and race.status == "active" and race.assigned_agent_id is not None,
    )

    winner = env["winner"]
    url = f"/api/v1/conversations/{race.pk}/messages/"
    detail = call("非成员读详情", client(stranger), "get", f"/api/v1/conversations/{race.pk}/")
    msgs = call("非成员读消息", client(stranger), "get", url)
    post = call("非成员发消息", client(stranger), "post", url, data={"client_message_id": "x-1", "body": "越权"})
    member = call("发起人读详情", client(owner), "get", f"/api/v1/conversations/{race.pk}/")
    agent_read = call("已领取客服读消息", client(winner), "get", url)
    record(
        "§1-3",
        "T01 会话创建与订单关联",
        "非成员无法拉取或发送消息",
        ["用第 4 个账号（陌生人）打开他人会话详情 / 消息 / 发送", "发起人与已领取客服各读一次做对照"],
        "陌生人详情、消息、发送一律 404 CONVERSATION_NOT_FOUND（与不存在同信封）；发起人与客服均 200",
        [detail, msgs, post, member, agent_read],
        (
            f"非成员 详情/消息/发送 = {detail['status']}/{msgs['status']}/{post['status']}"
            f"（{code_of(detail)}）；发起人详情 {member['status']}；客服读消息 {agent_read['status']}"
        ),
        detail["status"] == 404
        and msgs["status"] == 404
        and post["status"] == 404
        and code_of(detail) == "CONVERSATION_NOT_FOUND"
        and member["status"] == 200
        and agent_read["status"] == 200,
        images=["ui/stranger-404.png"],
    )

    admin_detail = call("管理员读详情", client(admin), "get", f"/api/v1/conversations/{race.pk}/")
    admin_msgs = call("管理员读消息", client(admin), "get", url)
    admin_send = call(
        "管理员尝试发消息",
        client(admin),
        "post",
        url,
        data={"client_message_id": "x-2", "body": "管理员不该能发"},
    )
    audits = list(
        AuditLog.objects.filter(
            actor=admin, action="conversation.admin_view", resource_id=str(race.pk)
        ).values("action", "resource_type", "resource_id", "changes")
    )
    record(
        "§1-4",
        "T01 会话创建与订单关联",
        "管理员访问留审计",
        ["用 admin 打开他人会话详情与消息列表", "尝试发一条消息", "查 AuditLog 的 conversation.admin_view"],
        "读 200、发送 403；每次读取写审计，changes 只有状态与订单号，不含消息正文",
        [admin_detail, admin_msgs, admin_send, {"label": "AuditLog 记录", "rows": audits}],
        (
            f"管理员 详情/消息/发送 = {admin_detail['status']}/{admin_msgs['status']}/{admin_send['status']}；"
            f"审计 {len(audits)} 条，changes 含正文="
            f"{any('body' in (a.get('changes') or {}) for a in audits)}"
        ),
        admin_detail["status"] == 200
        and admin_msgs["status"] == 200
        and admin_send["status"] == 403
        and len(audits) >= 2
        and not any("body" in (a.get("changes") or {}) for a in audits),
        images=["ui/admin-readonly.png"],
    )


# ------------------------------------------------------------------ §2 T02
def t02(env: dict) -> None:
    owner, agent = env["owner"], env["a1"]
    conv = mk_conv(owner, mk_order(owner, env["sku"]))
    claim(client(agent), conv.pk)
    conv.refresh_from_db()
    env["t02_conv"] = conv.pk

    first = send(client(owner), conv.pk, "dup-1", "请问什么时候发货？")
    again = send(client(owner), conv.pk, "dup-1", "请问什么时候发货？")
    rows = Message.objects.filter(conversation=conv).count()
    record(
        "§2-1",
        "T02 消息持久化与去重",
        "同 client_message_id 重发只入库一次",
        ["同一账号用同一个 client_message_id 与同一正文发两次（连点 / 断网重试）", "对比两次返回的 id 与 deduplicated", "数库内该会话消息行数"],
        "第一次 201 deduplicated=false；第二次 200 deduplicated=true 且 id 相同；库里只有 1 行",
        [first, again],
        (
            f"首发 {first['status']}/dedup={first['response'].get('deduplicated')}；"
            f"重发 {again['status']}/dedup={again['response'].get('deduplicated')}/同 id="
            f"{again['response'].get('id') == first['response'].get('id')}；库内 {rows} 行"
        ),
        first["status"] == 201
        and first["response"].get("deduplicated") is False
        and again["status"] == 200
        and again["response"].get("deduplicated") is True
        and again["response"].get("id") == first["response"].get("id")
        and rows == 1,
    )

    conflict = send(client(owner), conv.pk, "dup-1", "换了个内容")
    record(
        "§2-2",
        "T02 消息持久化与去重",
        "不同正文复用同 ID 返回 409",
        ["同一个 client_message_id 换成另一段正文再发"],
        "409 CLIENT_MESSAGE_ID_CONFLICT，fields.client_message_id 出现；原消息不被覆盖，库里仍是 1 行",
        [conflict],
        (
            f"{conflict['status']}/{code_of(conflict)}；"
            f"fields.client_message_id={'有' if 'client_message_id' in fields_of(conflict) else '无'}；"
            f"库内仍 {Message.objects.filter(conversation=conv).count()} 行"
        ),
        conflict["status"] == 409
        and code_of(conflict) == "CLIENT_MESSAGE_ID_CONFLICT"
        and Message.objects.filter(conversation=conv).count() == 1,
    )

    for i in range(5):
        send(client(agent), conv.pk, f"page-{i}", f"客服第 {i + 1} 条")
    url = f"/api/v1/conversations/{conv.pk}/messages/"
    p1 = call("首屏 limit=2", client(owner), "get", url, params={"limit": 2})
    p2 = call(
        "次屏 after_id=首屏末条",
        client(owner),
        "get",
        url,
        params={"after_id": p1["response"].get("next_after_id"), "limit": 2},
    )
    p3 = call("末屏 after_id=次屏末条", client(owner), "get", url, params={"after_id": p2["response"].get("next_after_id")})
    id1 = [int(x["id"]) for x in p1["response"].get("items") or []]
    id2 = [int(x["id"]) for x in p2["response"].get("items") or []]
    record(
        "§2-3",
        "T02 消息持久化与去重",
        "断网恢复可补齐消息",
        ["客服连发 5 条", "按 after_id + limit 分批拉取，模拟断网期间积压的补齐"],
        "按 id 升序、无空洞、无重复；有积压时 has_more=true，补完变 false",
        [p1, p2, p3],
        f"首屏 ids={id1} has_more={p1['response'].get('has_more')}；次屏 ids={id2}；末屏 has_more={p3['response'].get('has_more')}",
        p1["status"] == 200
        and p1["response"].get("has_more") is True
        and len(id1) == 2
        and bool(id2)
        and min(id2) > max(id1)
        and not (set(id1) & set(id2))
        and p3["response"].get("has_more") is False,
    )

    ok2000 = send(client(owner), conv.pk, "len-2000", "字" * 2000)
    over = send(client(owner), conv.pk, "len-2001", "字" * 2001)
    blank = send(client(owner), conv.pk, "len-0", "   ")
    no_id = call("缺 client_message_id", client(owner), "post", url, data={"body": "没有客户端 ID"})
    record(
        "§2-4",
        "T02 消息持久化与去重",
        "长度超过 2000 字拒绝",
        ["发恰好 2000 字（应成功）", "发 2001 字、纯空白、缺 client_message_id（都应 400 并指明字段）"],
        "2000 字 201；2001 字与纯空白 400 INVALID_MESSAGE_BODY 且 fields.body；缺 ID 400 CLIENT_MESSAGE_ID_REQUIRED",
        [ok2000, over, blank, no_id],
        (
            f"2000 字 {ok2000['status']}；2001 字 {over['status']}/{code_of(over)}；"
            f"纯空白 {blank['status']}/{code_of(blank)}；缺 ID {no_id['status']}/{code_of(no_id)}"
        ),
        ok2000["status"] == 201
        and over["status"] == 400
        and code_of(over) == "INVALID_MESSAGE_BODY"
        and "body" in fields_of(over)
        and blank["status"] == 400
        and no_id["status"] == 400
        and code_of(no_id) == "CLIENT_MESSAGE_ID_REQUIRED",
    )

    twice = call("同一段再拉一次（模拟轮询重复）", client(owner), "get", url, params={"after_id": 0, "limit": 100})
    twice_ids = [x["id"] for x in twice["response"].get("items") or []]
    listing = call("会话列表（看未读）", client(owner), "get", "/api/v1/conversations/")
    matched = next((r for r in (listing["response"].get("items") or []) if r.get("id") == str(conv.pk)), None)
    record(
        "§2-5",
        "T02 消息持久化与去重",
        "轮询不重复展示",
        ["对同一段消息反复拉取", "对比 id 序列是否稳定、是否重复", "查列表未读数是否只算对方消息"],
        "两次返回同一批 id（稳定顺序、无重复）；unread_count 只统计他人消息（本人发的 4 条不计，客服 5 条）",
        [p1, twice, listing],
        (
            f"全量拉取 {len(twice_ids)} 条，无重复={len(twice_ids) == len(set(twice_ids))}；"
            f"未读 unread_count={(matched or {}).get('unread_count')}（应为 5）"
        ),
        len(twice_ids) == len(set(twice_ids)) and (matched or {}).get("unread_count") == 5,
    )


# ------------------------------------------------------------------ §3 T03
