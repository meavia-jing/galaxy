"""[I12-T05] 安全响应头与按路径 CSP。

口径：
* API/健康/Schema → ``default-src 'none'``；
* 后台 → 放宽 ``'unsafe-inline'``；
* 文档 → 额外放行 Swagger UI 的 jsDelivr CDN；
* SPA 与静态资源由 Nginx 负责，Django 不重复下发 CSP；
* 响应上已有的 CSP（浏览器直访拒绝页）不得被覆盖。
"""
from __future__ import annotations

import pytest
from django.http import HttpResponse
from django.test import RequestFactory

from common.middleware import SecurityHeadersMiddleware

COMMON_HEADERS = {
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
    "Cross-Origin-Opener-Policy": "same-origin-allow-popups",
    "Cross-Origin-Resource-Policy": "same-origin",
    "X-Permitted-Cross-Domain-Policies": "none",
    "Referrer-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
}

API_PATHS = ["/api/v1/products/", "/health/live/", "/health/ready/", "/api/schema/"]
ADMIN_PATHS = ["/admin/", "/admin/login/"]


@pytest.fixture
def factory() -> RequestFactory:
    return RequestFactory()


@pytest.fixture
def middleware() -> SecurityHeadersMiddleware:
    return SecurityHeadersMiddleware(lambda request: HttpResponse("ok"))


def apply(middleware, factory, path, response=None):
    request = factory.get(path)
    request.request_id = "req-i12-t05"
    return middleware.process_response(request, response or HttpResponse("ok"))


class TestPerPathCSP:
    @pytest.mark.parametrize("path", API_PATHS)
    def test_api_paths_get_deny_all_csp(self, middleware, factory, path):
        csp = apply(middleware, factory, path)["Content-Security-Policy"]

        assert csp.startswith("default-src 'none'")
        assert "frame-ancestors 'none'" in csp
        assert "base-uri 'none'" in csp
        assert "form-action 'none'" in csp

    @pytest.mark.parametrize("path", ADMIN_PATHS)
    def test_admin_paths_allow_inline(self, middleware, factory, path):
        csp = apply(middleware, factory, path)["Content-Security-Policy"]

        assert "script-src 'self' 'unsafe-inline'" in csp
        assert "style-src 'self' 'unsafe-inline'" in csp
        assert "object-src 'none'" in csp
        assert "cdn.jsdelivr.net" not in csp

    def test_docs_path_allows_swagger_cdn(self, middleware, factory):
        csp = apply(middleware, factory, "/api/docs/")["Content-Security-Policy"]

        assert "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net" in csp
        assert "font-src 'self' data: https://cdn.jsdelivr.net" in csp

    @pytest.mark.parametrize("path", ["/", "/products/42", "/orders"])
    def test_spa_paths_leave_csp_to_nginx(self, middleware, factory, path):
        assert "Content-Security-Policy" not in apply(middleware, factory, path)


class TestCommonHeaders:
    @pytest.mark.parametrize("path", ["/", "/api/v1/products/", "/admin/login/", "/api/docs/"])
    def test_common_headers_present_everywhere(self, middleware, factory, path):
        response = apply(middleware, factory, path)

        for header, value in COMMON_HEADERS.items():
            assert response[header] == value

    def test_existing_csp_is_never_overridden(self, middleware, factory):
        guard_csp = (
            "default-src 'none'; style-src 'unsafe-inline'; "
            "base-uri 'none'; frame-ancestors 'none'"
        )
        response = HttpResponse("blocked", status=403)
        response["Content-Security-Policy"] = guard_csp

        result = apply(middleware, factory, "/api/v1/products/", response)

        assert result["Content-Security-Policy"] == guard_csp

    def test_existing_header_values_are_kept(self, middleware, factory):
        response = HttpResponse("ok")
        response["X-Frame-Options"] = "SAMEORIGIN"

        result = apply(middleware, factory, "/api/v1/products/", response)

        assert result["X-Frame-Options"] == "SAMEORIGIN"


class TestWiring:
    """真实请求走完整中间件链，确认 settings 里已注册。"""

    def test_health_probe_carries_headers(self, client):
        response = client.get("/health/live/")

        assert response.status_code == 200
        assert response["Content-Security-Policy"].startswith("default-src 'none'")
        assert response["X-Permitted-Cross-Domain-Policies"] == "none"

    def test_public_api_carries_headers(self, client, db):
        response = client.get("/api/v1/products/")

        assert response.status_code == 200
        assert response["Content-Security-Policy"].startswith("default-src 'none'")
        assert response["Cross-Origin-Resource-Policy"] == "same-origin"

    def test_admin_login_page_gets_admin_csp(self, client, db):
        response = client.get("/admin/login/")

        assert response.status_code == 200
        assert "script-src 'self' 'unsafe-inline'" in response["Content-Security-Policy"]

    def test_docs_401_still_carries_docs_csp(self, client, db):
        response = client.get("/api/docs/")

        assert response.status_code == 401
        assert "cdn.jsdelivr.net" in response["Content-Security-Policy"]

    def test_browser_guard_page_keeps_its_own_csp(self, client, db):
        response = client.get(
            "/api/v1/products/",
            HTTP_ACCEPT="text/html,application/xhtml+xml",
        )

        assert response.status_code == 403
        csp = response["Content-Security-Policy"]
        assert "style-src 'unsafe-inline'" in csp
        assert "form-action 'none'" not in csp
