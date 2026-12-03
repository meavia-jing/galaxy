"""T01：会话创建与订单关联、客服领取并发、成员权限与管理员审计（4 行）。"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.db import connection

from apps.accounts.models import AuditLog
from apps.support.models import Conversation

from .common import (
    api,
    code_of,
    fields_of,
    make_conversation,
    make_order,
    make_product,
    make_user,
    record,
)


def _order_scope_checks(users: list) -> None:
    owner = make_user("t01")
    stranger = make_user("t01b")
    users.extend([owner, stranger])
    _product, sku = make_product("t01")
    order = make_order(owner, sku)
    foreign_order = make_order(stranger, sku)

    created = api(owner).post(
        "/api/v1/conversations/", {"order_no": order.order_no}, format="json"
    )
    body = created.data or {}
    duplicate = api(owner).post(
        "/api/v1/conversations/", {"order_no": order.order_no}, format="json"
    )
    foreign = api(owner).post(
        "/api/v1/conversations/", {"order_no": foreign_order.order_no}, format="json"
    )
    missing = api(owner).post(
        "/api/v1/conversations/", {"order_no": "NOT-EXIST-000"}, format="json"
    )
    record(
        "T01-1 用户只能关联本人订单（他人与不存在同 404）",
        created.status_code == 201
        and body.get("status") == Conversation.Status.WAITING
        and body.get("viewer_role") == "user"
        and (body.get("order") or {}).get("order_no") == order.order_no
        and duplicate.status_code == 409
        and code_of(duplicate) == "CONVERSATION_ALREADY_OPEN"
        and fields_of(duplicate).get("conversation_id") == body.get("id")
        and foreign.status_code == 404
        and code_of(foreign) == "ORDER_NOT_FOUND"
        and foreign.data.get("error") == missing.data.get("error"),
        f"本人 {created.status_code}/{body.get('status')}；"
        f"同单重复 {duplicate.status_code}/{code_of(duplicate)}；"
        f"他人 {foreign.status_code}/{code_of(foreign)}，同信封="
        f"{foreign.data.get('error') == missing.data.get('error')}"
        "（订单摘要不含收货人地址）",
    )


def _claim_race_checks(users: list) -> tuple:
    owner = make_user("t01c")
    first_agent = make_user("t01d", role="agent")
    second_agent = make_user("t01e", role="agent")
    users.extend([owner, first_agent, second_agent])
    _product, sku = make_product("t01c")
    race = make_conversation(owner, make_order(owner, sku))

    barrier = Barrier(2)

    def worker(agent):
        try:
            barrier.wait(timeout=15)
            resp = api(agent).post(f"/api/v1/support/conversations/{race.pk}/claim/")
            return resp.status_code, code_of(resp)
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(worker, [first_agent, second_agent]))
    winners = sum(1 for status_code, _ in outcomes if status_code == 200)
    losers = sum(
        1
        for status_code, code in outcomes
        if status_code == 409 and code == "CONVERSATION_ALREADY_CLAIMED"
    )
    race.refresh_from_db()
    record(
        "T01-2 两客服同时领取只有一人成功",
        winners == 1
        and losers == 1
        and race.status == Conversation.Status.ACTIVE
        and race.assigned_agent_id is not None,
        f"200={winners}，409 CONVERSATION_ALREADY_CLAIMED={losers}，"
        f"库内 status={race.status}，assigned={race.assigned_agent_id is not None}",
    )
    return owner, race


def _access_checks(users: list, owner, race) -> None:
    winner = race.assigned_agent
    outsider = make_user("t01f")
    users.append(outsider)
    message_url = f"/api/v1/conversations/{race.pk}/messages/"

    owner_read = api(owner).get(message_url)
    agent_read = api(winner).get(message_url)
    outsider_read = api(outsider).get(message_url)
    outsider_send = api(outsider).post(
        message_url, {"client_message_id": "x-1", "body": "越权"}, format="json"
    )
    outsider_detail = api(outsider).get(f"/api/v1/conversations/{race.pk}/")
    record(
        "T01-3 非成员无法拉取或发送消息（一律 404）",
        owner_read.status_code == 200
        and agent_read.status_code == 200
        and outsider_read.status_code == 404
        and outsider_send.status_code == 404
        and outsider_detail.status_code == 404
        and code_of(outsider_detail) == "CONVERSATION_NOT_FOUND",
        f"发起人 {owner_read.status_code}，客服 {agent_read.status_code}；"
        f"非成员 列表/详情/发送 = {outsider_read.status_code}/"
        f"{outsider_detail.status_code}/{outsider_send.status_code}",
    )

    admin = make_user("t01g", role="admin")
    users.append(admin)
    admin_read = api(admin).get(message_url)
    admin_detail = api(admin).get(f"/api/v1/conversations/{race.pk}/")
    admin_send = api(admin).post(
        message_url, {"client_message_id": "x-2", "body": "管理员不该能发"}, format="json"
    )
    audits = AuditLog.objects.filter(
        actor=admin, action="conversation.admin_view", resource_id=str(race.pk)
    )
    record(
        "T01-4 管理员只读，每次访问写审计且不含正文",
        admin_read.status_code == 200
        and admin_detail.status_code == 200
        and admin_send.status_code == 403
        and audits.count() >= 2
        and all("body" not in (row.changes or {}) for row in audits),
        f"管理员读消息 {admin_read.status_code}、读详情 {admin_detail.status_code}、"
        f"发送 {admin_send.status_code}；审计 {audits.count()} 条，"
        f"changes 是否含正文={any('body' in (row.changes or {}) for row in audits)}",
    )


def t01_checks(users: list) -> None:
    _order_scope_checks(users)
    owner, race = _claim_race_checks(users)
    _access_checks(users, owner, race)
