"""[I12-T02] API 文档与 Schema 的员工可见性。

口径：
* 匿名 401；
* 普通用户与运营（即使 is_staff=True）403；
* 管理员会话可打开 Swagger UI 并拉取 Schema；
* 文档入口不受 I12-T01 浏览器拦截中间件影响。
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.django_db

DOCS_URL = "/api/docs/"
SCHEMA_URL = "/api/schema/"


@pytest.mark.parametrize("path", [DOCS_URL, SCHEMA_URL])
def test_anonymous_is_rejected(client, path):
    response = client.get(path)
    assert response.status_code == 401


@pytest.mark.parametrize("path", [DOCS_URL, SCHEMA_URL])
def test_normal_user_is_forbidden(client, make_user, path):
    client.force_login(make_user())
    response = client.get(path)
    assert response.status_code == 403


@pytest.mark.parametrize("path", [DOCS_URL, SCHEMA_URL])
def test_operator_is_forbidden(client, make_user, path):
    """运营可以进后台，但文档按最小权限只给 is_staff_allowed。"""
    client.force_login(make_user(role="operator", is_staff=True))
    response = client.get(path)
    assert response.status_code == 403


def test_admin_session_can_open_docs_and_schema(client, make_user):
    admin = make_user(role="admin", is_staff=True)
    client.force_login(admin)

    docs = client.get(DOCS_URL)
    assert docs.status_code == 200
    assert b"swagger" in docs.content.lower()

    schema = client.get(SCHEMA_URL, HTTP_ACCEPT="application/json")
    assert schema.status_code == 200
    assert "openapi" in schema.json()


def test_docs_browser_navigation_is_not_guard_page(client):
    """T01 只拦 /api/v1/ 与 /api/schema/ 的浏览器导航，不拦文档页。"""
    response = client.get(DOCS_URL, HTTP_ACCEPT="text/html")

    assert response.status_code == 401
    assert "接口地址不可直接访问".encode() not in response.content


def test_admin_jwt_can_open_docs(client, make_user):
    """冒烟脚本与命令行使用 JWT Bearer 访问文档，不能被 SessionAuthentication 挡住。"""
    admin = make_user(username="docs_admin_i12", role="admin", is_staff=True)

    login = client.post(
        "/api/v1/auth/login/",
        {"username": admin.username, "password": "TestPass2026"},
        content_type="application/json",
    )
    assert login.status_code == 200
    token = login.json()["data"]["access"]

    response = client.get(DOCS_URL, HTTP_AUTHORIZATION=f"Bearer {token}")
    assert response.status_code == 200
