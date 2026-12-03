"""T02：消息持久化、发送去重与增量拉取（5 行）。"""
from __future__ import annotations

from apps.support.models import Message

from .common import api, code_of, fields_of, make_conversation, make_order, make_product, make_user, record


def _setup(users: list):
    """一条已领取会话：发起人 + 客服都能发消息。"""
    owner = make_user("t02")
    agent = make_user("t02a", role="agent")
    users.extend([owner, agent])
    _product, sku = make_product("t02")
    conversation = make_conversation(owner, make_order(owner, sku))
    claimed = api(agent).post(f"/api/v1/support/conversations/{conversation.pk}/claim/")
    if claimed.status_code != 200:
        raise RuntimeError(f"复核造数失败：客服领取返回 {claimed.status_code} {claimed.data}")
    conversation.refresh_from_db()
    return owner, agent, conversation


def _dedup_checks(owner, conversation) -> None:
    url = f"/api/v1/conversations/{conversation.pk}/messages/"
    first = api(owner).post(
        url, {"client_message_id": "dup-1", "body": "请问什么时候发货？"}, format="json"
    )
    again = api(owner).post(
        url, {"client_message_id": "dup-1", "body": "请问什么时候发货？"}, format="json"
    )
    rows = Message.objects.filter(conversation=conversation).count()
    record(
        "T02-1 同 client_message_id 同正文重发只入库一次",
        first.status_code == 201
        and first.data.get("deduplicated") is False
        and again.status_code == 200
        and again.data.get("deduplicated") is True
        and again.data.get("id") == first.data.get("id")
        and rows == 1,
        f"首发 {first.status_code}/dedup={first.data.get('deduplicated')}，"
        f"重发 {again.status_code}/dedup={again.data.get('deduplicated')}/同 id="
        f"{again.data.get('id') == first.data.get('id')}，库内 {rows} 行",
    )

    conflict = api(owner).post(
        url, {"client_message_id": "dup-1", "body": "换了个内容"}, format="json"
    )
    record(
        "T02-2 不同正文复用同 ID 返回 409",
        conflict.status_code == 409
        and code_of(conflict) == "CLIENT_MESSAGE_ID_CONFLICT"
        and "client_message_id" in fields_of(conflict)
        and Message.objects.filter(conversation=conversation).count() == 1,
        f"{conflict.status_code}/{code_of(conflict)}，"
        f"fields.client_message_id={'有' if 'client_message_id' in fields_of(conflict) else '无'}，"
        f"库内仍 {Message.objects.filter(conversation=conversation).count()} 行",
    )


def _length_checks(owner, conversation) -> None:
    url = f"/api/v1/conversations/{conversation.pk}/messages/"
    exact = api(owner).post(
        url, {"client_message_id": "len-2000", "body": "字" * 2000}, format="json"
    )
    over = api(owner).post(
        url, {"client_message_id": "len-2001", "body": "字" * 2001}, format="json"
    )
    empty = api(owner).post(url, {"client_message_id": "len-0", "body": "   "}, format="json")
    no_id = api(owner).post(url, {"body": "没有客户端 ID"}, format="json")
    record(
        "T02-3 正文 2000 字可发、2001 字拒绝",
        exact.status_code == 201
        and over.status_code == 400
        and code_of(over) == "INVALID_MESSAGE_BODY"
        and "body" in fields_of(over)
        and empty.status_code == 400
        and code_of(empty) == "INVALID_MESSAGE_BODY"
        and no_id.status_code == 400
        and code_of(no_id) == "CLIENT_MESSAGE_ID_REQUIRED",
        f"2000 字 {exact.status_code}；2001 字 {over.status_code}/{code_of(over)}；"
        f"空正文 {empty.status_code}/{code_of(empty)}；缺 ID {no_id.status_code}/"
        f"{code_of(no_id)}",
    )


def _catch_up_checks(owner, agent, conversation) -> None:
    url = f"/api/v1/conversations/{conversation.pk}/messages/"
    for index in range(5):
        resp = api(agent).post(
            url, {"client_message_id": f"page-{index}", "body": f"第 {index} 条"}, format="json"
        )
        if resp.status_code != 201:
            raise RuntimeError(f"复核造数失败：第 {index} 条返回 {resp.status_code}")

    first = api(owner).get(url, {"limit": 2})
    body = first.data or {}
    ids = [int(item["id"]) for item in body.get("items") or []]
    second = api(owner).get(url, {"after_id": body.get("next_after_id"), "limit": 2})
    second_ids = [int(item["id"]) for item in (second.data or {}).get("items") or []]
    tail = api(owner).get(url, {"after_id": (second.data or {}).get("next_after_id")})
    record(
        "T02-4 断网恢复可按 after_id 补齐（升序、无空洞）",
        first.status_code == 200
        and body.get("has_more") is True
        and len(ids) == 2
        and second_ids
        and min(second_ids) > max(ids)
        and not (set(ids) & set(second_ids))
        and (tail.data or {}).get("has_more") is False,
        f"首屏 ids={ids} has_more={body.get('has_more')}；"
        f"次屏 ids={second_ids}；末屏 has_more={(tail.data or {}).get('has_more')}",
    )


def _no_duplicate_checks(owner, conversation) -> None:
    url = f"/api/v1/conversations/{conversation.pk}/messages/"
    # 轮询会反复拉同一段：服务端必须稳定返回同一批 id，前端按 id 合并才不重复。
    once = [item["id"] for item in (api(owner).get(url, {"after_id": 0, "limit": 100}).data or {}).get("items") or []]
    twice = [item["id"] for item in (api(owner).get(url, {"after_id": 0, "limit": 100}).data or {}).get("items") or []]
    after_last = (api(owner).get(url, {"after_id": once[-1] if once else 0}).data or {})
    listing = api(owner).get("/api/v1/conversations/")
    rows = (listing.data or {}).get("items") or []
    matched = next((row for row in rows if row.get("id") == str(conversation.pk)), None)
    record(
        "T02-5 重复拉取结果稳定，未读数只算他人消息",
        once == twice
        and len(once) == len(set(once))
        and (after_last.get("items") or []) == []
        and listing.status_code == 200
        and matched is not None
        # 本人 3 条（dup-1 / len-2000 / 等），客服 5 条 → 未读只能是 5。
        and int(matched.get("unread_count") or 0) == 5,
        f"两次拉取 id 列表一致={once == twice}，去重后 {len(set(once))} 条；"
        f"末页 after_id 为空增量={((after_last.get('items') or []) == [])}；"
        f"unread_count={(matched or {}).get('unread_count')}（应为 5，本人消息不计）",
    )


def t02_checks(users: list) -> None:
    owner, agent, conversation = _setup(users)
    _dedup_checks(owner, conversation)
    _length_checks(owner, conversation)
    _catch_up_checks(owner, agent, conversation)
    _no_duplicate_checks(owner, conversation)
