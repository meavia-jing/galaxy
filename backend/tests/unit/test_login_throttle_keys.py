"""[UNIT-THR-01~05] 登录限流的键构造与作用域隔离。

放在单元层是因为这些断言不关心 HTTP 与数据库，只关心「键怎么算」：
换一个键就等于换一个限流桶，键算错时限流等于不存在（正是这次修的两个缺陷）。
"""
from __future__ import annotations

import hashlib

import pytest
from django.test import RequestFactory, override_settings

from common.throttling import (
    AuthAccountThrottle,
    AuthIpThrottle,
    login_throttled_message,
)

pytestmark = pytest.mark.django_db

REAL_IP = "203.0.113.9"


def _request(username=None, xff=None):
    factory = RequestFactory()
    data = {} if username is None else {"username": username}
    extra = {} if xff is None else {"HTTP_X_FORWARDED_FOR": xff}
    request = factory.post("/api/v1/auth/login/", data, content_type="application/json", **extra)
    request.data = data  # 与 DRF 解析后的 dict 等形，避免 unit 层依赖解析器
    return request


def _key(throttle_cls, username=None, xff=None):
    return throttle_cls().get_cache_key(_request(username, xff), view=None)


def test_ip_key_uses_last_forwarded_hop_only():
    """[UNIT-THR-01] NUM_PROXIES=1 时，伪造前缀不改变 IP 键。"""
    a = _key(AuthIpThrottle, xff=f"10.0.0.1, {REAL_IP}")
    b = _key(AuthIpThrottle, xff=f"192.0.2.7, {REAL_IP}")

    assert a == b
    assert REAL_IP in a


def test_ip_key_differs_for_different_clients():
    """[UNIT-THR-02] 换真实客户端 IP 必须换桶，否则全站共用一个 30/min。"""
    a = _key(AuthIpThrottle, xff=f"10.0.0.1, {REAL_IP}")
    b = _key(AuthIpThrottle, xff=f"10.0.0.1, 203.0.113.10")

    assert a != b


def test_account_key_is_hashed_and_normalized():
    """[UNIT-THR-03] 账号键 = sha256(trim+lower)，缓存里不出现明文用户名。"""
    raw = _key(AuthAccountThrottle, username="Alice")
    padded = _key(AuthAccountThrottle, username="  ALICE  ")
    other = _key(AuthAccountThrottle, username="alice2")

    expected = hashlib.sha256(b"alice").hexdigest()
    assert raw.startswith("throttle_auth_account_u")
    assert expected in raw
    assert "alice" not in raw.replace(expected, "")
    assert raw == padded
    assert raw != other


@pytest.mark.parametrize("username", [None, "", "   ", 123])
def test_account_key_is_none_without_usable_username(username):
    """[UNIT-THR-04] 没有可用用户名时不建空桶（交给 IP 桶兜住）。"""
    assert _key(AuthAccountThrottle, username=username) is None


def test_scopes_never_collide():
    """[UNIT-THR-05] 两个作用域用同一个 ident 也不能撞键。"""
    assert _key(AuthIpThrottle, xff=REAL_IP) != _key(AuthAccountThrottle, username=REAL_IP)


@override_settings(LANGUAGE_CODE="zh-hans")
def test_throttled_message_is_chinese_and_has_no_english_tail():
    """[UNIT-THR-06] DRF 默认消息半中半英，这里必须是整句中文。"""
    assert login_throttled_message(59.4) == "登录尝试过于频繁，请 60 秒后再试"
    assert login_throttled_message(None) == "登录尝试过于频繁，请稍后再试"
    assert "Expected available" not in login_throttled_message(60)
