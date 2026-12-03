"""I09-T01 客服领取：角色门槛、并发唯一成功与重复领取。

* 两客服同时领取只有一人成功 → ``INT-CHAT-07``；
* 非客服（含管理员只读）不能领取 → ``INT-CHAT-08``；
* 同一客服双击重复领取是幂等 200 → ``INT-CHAT-09``。

并发用例必须 ``transaction=True``（独立事务、每线程各自连接）并配合 ``Barrier``。
"""
from __future__ import annotations

import threading

import pytest
from django.contrib.auth import get_user_model
from django.db import connections

from apps.support.models import Conversation
from apps.support.services import claim_conversation
from common.exceptions import BusinessError
from tests.integration.support_factories import make_order

pytestmark = pytest.mark.django_db

THREADS = 12


def claim_url(pk: int) -> str:
    return f"/api/v1/support/conversations/{pk}/claim/"


def make_conversation(user, *, status: str = Conversation.Status.WAITING) -> Conversation:
    return Conversation.objects.create(user=user, order=make_order(user), status=status)


@pytest.mark.concurrency
@pytest.mark.django_db(transaction=True)
def test_concurrent_claim_has_exactly_one_winner(user):
    """[INT-CHAT-07][I09-T01] 12 个客服并发领取：1 个 changed=true，其余 409，库里只有 1 个客服。"""
    conversation = make_conversation(user)
    User = get_user_model()
    agents = [
        User.objects.create_user(
            username=f"agent_conc_{index:02d}", password="TestPass2026", role="agent"
        )
        for index in range(THREADS)
    ]
    agent_ids = [agent.pk for agent in agents]
    conversation_id = conversation.pk
    barrier = threading.Barrier(THREADS)
    results: list[tuple[str, object]] = []
    lock = threading.Lock()

    def worker(agent_id: int) -> None:
        actor = User.objects.get(pk=agent_id)
        barrier.wait()
        try:
            _, changed = claim_conversation(conversation_id, agent=actor)
            outcome = ("ok", changed)
        except BusinessError as exc:
            outcome = ("err", exc.detail["error"]["code"])
        except Exception as exc:  # noqa: BLE001 - 明确失败而不是线程静默退出
            outcome = ("boom", repr(exc))
        finally:
            connections.close_all()
        with lock:
            results.append(outcome)

    threads = [
        threading.Thread(target=worker, args=(agent_id,)) for agent_id in agent_ids
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    winners = [outcome for outcome in results if outcome[0] == "ok"]
    errors = [outcome for outcome in results if outcome[0] == "err"]
    assert len(results) == THREADS
    assert len(winners) == 1, results
    assert winners[0][1] is True
    assert len(errors) == THREADS - 1
    assert {code for _, code in errors} == {"CONVERSATION_ALREADY_CLAIMED"}
    assert not [outcome for outcome in results if outcome[0] == "boom"]

    row = Conversation.objects.get(pk=conversation_id)
    assert row.status == Conversation.Status.ACTIVE
    assert row.assigned_agent_id in agent_ids
    assert row.claimed_at is not None


def test_non_agent_cannot_claim(auth_client, user):
    """[INT-CHAT-08][I09-T01] 普通用户与管理员领取均 403 FORBIDDEN（管理员只读）。"""
    conversation = make_conversation(user)
    made = auth_client.post(claim_url(conversation.pk))
    assert made.status_code == 403
    assert made.data["error"]["code"] == "FORBIDDEN"

    admin = get_user_model().objects.create_user(
        username="claim_admin", password="TestPass2026", role="admin"
    )
    client = auth_client
    client.force_authenticate(user=admin)
    response = client.post(claim_url(conversation.pk))
    assert response.status_code == 403
    assert Conversation.objects.get(pk=conversation.pk).status == (
        Conversation.Status.WAITING
    )


def test_same_agent_reclaim_is_idempotent(auth_client, make_user):
    """[INT-CHAT-09][I09-T01] 同一客服重复领取返回 200 changed=false，不重复计时。"""
    agent = make_user(role="agent")
    conversation = make_conversation(make_user())
    auth_client.force_authenticate(user=agent)

    first = auth_client.post(claim_url(conversation.pk))
    assert first.status_code == 200
    assert first.data["changed"] is True
    assert first.data["assigned_agent"] == agent.display_name
    claimed_at = first.data["claimed_at"]

    again = auth_client.post(claim_url(conversation.pk))
    assert again.status_code == 200
    assert again.data["changed"] is False
    assert again.data["claimed_at"] == claimed_at


def test_closed_conversation_cannot_be_claimed(auth_client, make_user):
    """[INT-CHAT-09][I09-T01] 已关闭会话领取返回 409 CONVERSATION_NOT_CLAIMABLE。"""
    agent = make_user(role="agent")
    conversation = make_conversation(make_user(), status=Conversation.Status.CLOSED)
    auth_client.force_authenticate(user=agent)

    response = auth_client.post(claim_url(conversation.pk))

    assert response.status_code == 409
    assert response.data["error"]["code"] == "CONVERSATION_NOT_CLAIMABLE"


def test_claim_unknown_conversation_is_not_found(auth_client, make_user):
    """[INT-CHAT-09][I09-T01] 领取不存在的会话返回 404 CONVERSATION_NOT_FOUND。"""
    auth_client.force_authenticate(user=make_user(role="agent"))

    response = auth_client.post(claim_url(999999))

    assert response.status_code == 404
    assert response.data["error"]["code"] == "CONVERSATION_NOT_FOUND"
