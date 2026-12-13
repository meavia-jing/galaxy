"""[I12-T03] 审计日志后台只给管理员/超级管理员。

运营可以进入运营后台，但不能通过直接 URL 读取审计日志；
否则「运营」角色会看到全站操作轨迹，超出职责边界。
"""
from __future__ import annotations

import pytest

from apps.accounts.models import AuditLog

pytestmark = pytest.mark.django_db

CHANGELIST_URL = "/admin/accounts/auditlog/"


def make_audit_log() -> AuditLog:
    return AuditLog.objects.create(
        action="test.action",
        resource_type="test",
        resource_id="1",
        changes={"field": {"from": "a", "to": "b"}},
    )


def test_operator_cannot_open_audit_changelist(client, make_user):
    client.force_login(make_user(role="operator", is_staff=True))

    response = client.get(CHANGELIST_URL)

    assert response.status_code == 403


def test_operator_cannot_open_audit_detail(client, make_user):
    log = make_audit_log()
    client.force_login(make_user(role="operator", is_staff=True))

    response = client.get(f"{CHANGELIST_URL}{log.pk}/change/")

    assert response.status_code == 403


def test_admin_can_open_audit_changelist(client, make_user):
    client.force_login(make_user(role="admin", is_staff=True))

    response = client.get(CHANGELIST_URL)

    assert response.status_code == 200


def test_admin_can_open_audit_detail(client, make_user):
    log = make_audit_log()
    client.force_login(make_user(role="admin", is_staff=True))

    response = client.get(f"{CHANGELIST_URL}{log.pk}/change/")

    assert response.status_code == 200
