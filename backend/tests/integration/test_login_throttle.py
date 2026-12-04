"""[INT-AUTH-13~17][I02-T01] 登录限流的两个作用域。

覆盖 I02-T01 留下的缺口：``auth_account`` 只在设置里定义、登录视图只消费
``auth_ip``。补上后有两件事必须同时成立：

1. 单点爆破被 ``auth_ip`` 30/min 挡住；
2. 换 IP 猜同一个账号被 ``auth_account`` 5/min 挡住——这正是只靠 IP 限流时
   最大的漏洞（攻击者只要有代理池就能无限试）。

另外两条是这次一并发现的真实缺陷：
- ``NUM_PROXIES`` 未配置时 DRF 把整个 ``X-Forwarded-For`` 串当标识，而 Nginx
  用的是 ``$proxy_add_x_forwarded_for``（客户端自带值 + 真实 IP），于是客户端
  改一个伪造前缀就换一个限流桶，``auth_ip`` 形同不存在。
- DRF 的 429 默认消息是半中半英（``请求超过了限速。 Expected available in 60
  seconds.``），会原样显示在登录页。
"""
from __future__ import annotations

import pytest
from django.core.cache import cache

from tests.support.broken_cache import BROKEN_CACHES

pytestmark = pytest.mark.django_db

LOGIN_URL = "/api/v1/auth/login/"
# 真实拓扑是「客户端 → Nginx → Gunicorn」：Nginx 把客户端自带值追加在前面、
# 真实 IP 放在最后一跳。``NUM_PROXIES=1`` 只信这一跳。
REAL_IP = "203.0.113.9"


def _xff(forged: str) -> str:
    return f"{forged}, {REAL_IP}"


@pytest.fixture(autouse=True)
def _clean_cache():
    cache.clear()
    yield
    cache.clear()


def _login(api_client, username: str, ip: str | None = None, password: str = "wrong-password"):
    extra = {"HTTP_X_FORWARDED_FOR": ip} if ip else {}
    return api_client.post(
        LOGIN_URL,
        {"username": username, "password": password},
        format="json",
        **extra,
    )


def test_ip_scope_allows_30_then_429(api_client):
    """[INT-AUTH-13] 同一来源 IP 30/min：不同账号也要被 IP 桶拦住。"""
    codes = [_login(api_client, f"nobody{i:02d}", _xff("198.51.100.7")).status_code
             for i in range(31)]

    assert codes[:30] == [401] * 30, codes
    assert codes[-1] == 429, codes


def test_429_uses_contract_code_and_chinese_message(api_client, make_user):
    """[INT-AUTH-14] 429 信封是 RATE_LIMITED，消息全中文，并带 Retry-After。"""
    user = make_user()
    last = None
    for _ in range(6):
        last = _login(api_client, user.username, _xff("198.51.100.8"))

    body = last.json()
    assert last.status_code == 429, body
    assert body["error"]["code"] == "RATE_LIMITED"
    assert body["error"]["message"] == "登录尝试过于频繁，请 60 秒后再试"
    assert "Expected available" not in body["error"]["message"]
    assert last.headers["Retry-After"] == "60"


def test_account_scope_survives_ip_rotation(api_client, make_user):
    """[INT-AUTH-15] 同一账号换 8 个 IP：第 6 次起 429（auth_account 生效）。"""
    user = make_user()
    codes = [_login(api_client, user.username, _xff(f"10.0.{i}.1")).status_code
             for i in range(8)]

    assert codes == [401] * 5 + [429] * 3, codes


@pytest.mark.parametrize(
    "variant",
    [
        lambda name: name.upper(),
        lambda name: f"  {name}  ",
        lambda name: name.title(),
    ],
    ids=["upper", "padded", "title"],
)
def test_account_scope_normalizes_case_and_space(api_client, make_user, variant):
    """[INT-AUTH-16] 大小写/前后空格不能各自开一个新桶。"""
    user = make_user()
    # 前 5 次用变体写，第 6 次用原样写；若是不同桶，第 6 次会是 401 而不是 429。
    codes = [
        _login(api_client, variant(user.username), _xff(f"10.1.{i}.1")).status_code
        for i in range(5)
    ]
    codes.append(_login(api_client, user.username, _xff("10.1.9.1")).status_code)

    assert codes == [401] * 5 + [429], codes


def test_account_scope_ignores_blank_username(api_client, make_user):
    """[INT-AUTH-17] 没提交用户名的请求只受 IP 桶约束（账号桶不建空键）。"""
    codes = [_login(api_client, "", _xff(f"10.2.{i}.1"), password="x").status_code
             for i in range(4)]

    assert codes == [400] * 4, codes


def test_forged_xff_prefix_does_not_create_new_buckets(api_client):
    """[INT-AUTH-18] 客户端伪造 XFF 前缀换桶的老漏洞（NUM_PROXIES=1 已堵）。"""
    codes = [_login(api_client, f"nobody{i:02d}", _xff(f"10.0.0.{i}")).status_code
             for i in range(40)]

    assert codes.count(429) == 10, codes
    assert codes[:30] == [401] * 30


@pytest.mark.parametrize("scope", ["auth_ip", "auth_account"])
def test_throttles_fail_open_when_cache_is_down(api_client, make_user, scope, settings):
    """[INT-AUTH-19] Redis 停机时两个作用域都放行，认证不跟着挂。"""
    settings.CACHES = BROKEN_CACHES
    user = make_user()
    name = user.username if scope == "auth_account" else f"nobody{scope}"
    codes = [_login(api_client, name, _xff("10.3.0.1")).status_code for _ in range(12)]

    assert set(codes) == {401}, codes
