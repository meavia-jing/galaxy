"""[I12-T01] 浏览器直访 API 的友好拒绝。

口径：
* 只有 GET/HEAD 且 Accept 明确偏好 text/html 才拦截；
* application/json、``*/*``、缺省 Accept 一律放行；
* /api/docs/、/health/ 与普通页面不在拦截范围。
"""
from __future__ import annotations

import pytest
from django.http import HttpResponse
from django.test import RequestFactory

from common.middleware import BrowserAPIGuardMiddleware

BROWSER_ACCEPT = (
    "text/html,application/xhtml+xml,application/xml;q=0.9,"
    "image/avif,image/webp,*/*;q=0.8"
)
API_PATH = "/api/v1/products/"


@pytest.fixture
def factory() -> RequestFactory:
    return RequestFactory()


@pytest.fixture
def guard() -> BrowserAPIGuardMiddleware:
    return BrowserAPIGuardMiddleware(lambda request: HttpResponse("ok"))


def make_request(factory, *, path=API_PATH, method="get", accept=BROWSER_ACCEPT):
    kwargs = {} if accept is None else {"HTTP_ACCEPT": accept}
    request = getattr(factory, method)(path, **kwargs)
    request.request_id = "req-i12-t01"
    return request


def run(guard, request):
    return guard.process_request(request)


class TestBrowserNavigation:
    """浏览器地址栏导航必须得到友好 403。"""

    def test_browser_navigation_gets_friendly_403(self, factory, guard):
        response = run(guard, make_request(factory))

        assert response is not None
        assert response.status_code == 403
        assert response["Content-Type"].startswith("text/html")
        assert response["Cache-Control"] == "no-store"
        assert response["Content-Security-Policy"].startswith("default-src 'none'")

        body = response.content.decode()
        assert "403" in body
        assert "接口" in body
        assert "req-i12-t01" in body
        assert 'href="/"' in body

    def test_schema_browser_navigation_is_guarded(self, factory, guard):
        response = run(guard, make_request(factory, path="/api/schema/"))
        assert response is not None
        assert response.status_code == 403

    @pytest.mark.parametrize(
        "accept",
        ["text/html;q=0.1", "TEXT/HTML", "text/html; q=0.9"],
    )
    def test_html_with_positive_quality_is_guarded(self, factory, guard, accept):
        response = run(guard, make_request(factory, accept=accept))
        assert response is not None
        assert response.status_code == 403

    def test_head_is_guarded(self, factory, guard):
        response = run(guard, make_request(factory, method="head"))
        assert response is not None
        assert response.status_code == 403


class TestNonBrowserClients:
    """前端 Axios、监控与命令行客户端不得被误拦。"""

    @pytest.mark.parametrize(
        "accept",
        ["application/json", "application/json, text/plain, */*", "*/*", None],
    )
    def test_json_and_wildcard_are_not_guarded(self, factory, guard, accept):
        assert run(guard, make_request(factory, accept=accept)) is None

    @pytest.mark.parametrize("accept", ["text/html;q=0", "text/html;q=0.0"])
    def test_html_with_zero_quality_is_not_guarded(self, factory, guard, accept):
        assert run(guard, make_request(factory, accept=accept)) is None

    def test_post_is_not_guarded(self, factory, guard):
        assert run(guard, make_request(factory, method="post")) is None

    @pytest.mark.parametrize("path", ["/api/docs/", "/health/", "/", "/products"])
    def test_docs_health_and_pages_are_not_guarded(self, factory, guard, path):
        assert run(guard, make_request(factory, path=path)) is None


@pytest.mark.django_db
class TestMiddlewareWiring:
    """中间件必须真的挂在 MIDDLEWARE 里，而不是只存在于文件里。"""

    def test_browser_navigation_is_blocked_through_full_stack(self, client):
        response = client.get(API_PATH, HTTP_ACCEPT=BROWSER_ACCEPT)

        assert response.status_code == 403
        assert response["X-Request-ID"]
        assert response["Content-Type"].startswith("text/html")

    def test_json_request_still_reaches_api(self, client):
        response = client.get(API_PATH, HTTP_ACCEPT="application/json")

        assert response.status_code == 200
        assert "data" in response.json()

    def test_request_id_header_is_echoed_on_refusal(self, client):
        response = client.get(
            API_PATH,
            HTTP_ACCEPT=BROWSER_ACCEPT,
            HTTP_X_REQUEST_ID="i12-t01",
        )

        assert response.status_code == 403
        assert response["X-Request-ID"] == "i12-t01"
