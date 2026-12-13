"""Request id propagation and per-request log context."""
import logging
import uuid
from contextvars import ContextVar

from django.http import HttpResponseForbidden, JsonResponse
from django.template.loader import render_to_string
from django.utils.deprecation import MiddlewareMixin

from .errors import DEFAULT_CODES, is_dependency_failure

request_id_ctx: ContextVar[str] = ContextVar("request_id", default="-")


def get_request_id() -> str:
    return request_id_ctx.get()


class RequestIDMiddleware(MiddlewareMixin):
    """Attach a request id to the request, the log context and the response."""

    header = "HTTP_X_REQUEST_ID"

    def process_request(self, request):
        incoming = request.META.get(self.header, "").strip()
        request_id = incoming[:64] if incoming else uuid.uuid4().hex
        request.request_id = request_id
        request_id_ctx.set(request_id)

    def process_response(self, request, response):
        request_id = getattr(request, "request_id", "-")
        response["X-Request-ID"] = request_id
        return response

    def process_exception(self, request, exception):
        logging.getLogger("django.request").exception(
            "unhandled exception request_id=%s path=%s",
            getattr(request, "request_id", "-"),
            request.path,
        )
        return None


class BrowserAPIGuardMiddleware(MiddlewareMixin):
    """Refuse browser navigation to API endpoints with a friendly HTML page.

    Only browser navigation is intercepted: ``GET``/``HEAD`` requests whose
    ``Accept`` header explicitly prefers ``text/html``. JSON clients, ``*/*``
    callers and missing ``Accept`` headers keep the normal DRF behaviour, so
    Axios, monitoring and command-line clients are unaffected. API docs live
    under ``/api/docs/`` and are intentionally outside this guard; they are
    protected by their own staff-only permission.
    """

    api_prefixes = ("/api/v1/", "/api/schema/")
    navigation_methods = frozenset({"GET", "HEAD"})

    def process_request(self, request):
        if request.method not in self.navigation_methods:
            return None
        if not request.path.startswith(self.api_prefixes):
            return None
        if not self._prefers_html(request.META.get("HTTP_ACCEPT", "")):
            return None

        request_id = getattr(request, "request_id", "-")
        html = render_to_string(
            "api/browser_access_blocked.html", {"request_id": request_id}
        )
        response = HttpResponseForbidden(
            html, content_type="text/html; charset=utf-8"
        )
        response["Cache-Control"] = "no-store"
        # Inline styles are part of the refusal page itself. Keep a minimal CSP
        # here so the page still renders when the API-wide CSP is enabled later.
        response["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'unsafe-inline'; "
            "base-uri 'none'; frame-ancestors 'none'"
        )
        return response

    @staticmethod
    def _prefers_html(accept: str) -> bool:
        """Return True when ``Accept`` contains ``text/html`` with q > 0."""
        for item in accept.split(","):
            media_type, *parameters = item.split(";")
            if media_type.strip().lower() != "text/html":
                continue
            quality = 1.0
            for parameter in parameters:
                key, _, value = parameter.partition("=")
                if key.strip().lower() != "q":
                    continue
                try:
                    quality = float(value.strip())
                except ValueError:
                    quality = 0.0
            if quality > 0:
                return True
        return False


class SecurityHeadersMiddleware(MiddlewareMixin):
    """Inject baseline security headers plus a per-path CSP.

    Nginx owns CSP for the SPA and static assets; Django owns every response it
    serves itself (API, health probes, schema, admin, API docs). A response that
    already carries ``Content-Security-Policy`` — the browser guard's refusal
    page — is never overridden, and existing header values are kept as-is.
    """

    api_prefixes = ("/api/v1/", "/health/", "/api/schema/")
    docs_prefixes = ("/api/docs/",)
    admin_prefixes = ("/admin/",)

    api_csp = (
        "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; "
        "form-action 'none'"
    )
    admin_csp = (
        "default-src 'self'; script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "font-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
        "base-uri 'self'; form-action 'self'; object-src 'none'"
    )
    # Swagger UI 默认从 jsDelivr 加载，文档页单独放行该源。
    docs_csp = (
        "default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
        "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
        "img-src 'self' data: https://cdn.jsdelivr.net; "
        "font-src 'self' data: https://cdn.jsdelivr.net; connect-src 'self'; "
        "frame-ancestors 'none'; base-uri 'self'; form-action 'self'; "
        "object-src 'none'"
    )

    common_headers = {
        "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
        "Cross-Origin-Opener-Policy": "same-origin-allow-popups",
        "Cross-Origin-Resource-Policy": "same-origin",
        "X-Permitted-Cross-Domain-Policies": "none",
        "Referrer-Policy": "same-origin",
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
    }

    def process_response(self, request, response):
        for header, value in self.common_headers.items():
            if header not in response:
                response[header] = value
        if "Content-Security-Policy" not in response:
            csp = self.csp_for_path(request.path)
            if csp:
                response["Content-Security-Policy"] = csp
        return response

    def csp_for_path(self, path: str) -> str:
        # 文档优先判定：Swagger UI 需要 CDN，不能落到 API 的 deny-all 策略。
        if path.startswith(self.docs_prefixes):
            return self.docs_csp
        if path.startswith(self.api_prefixes):
            return self.api_csp
        if path == "/admin" or path.startswith(self.admin_prefixes):
            return self.admin_csp
        # SPA 与静态资源由 Nginx 下发 CSP；Django 开发服务器不重复注入。
        return ""


class EnvelopeErrorMiddleware(MiddlewareMixin):
    """Last-resort JSON envelope for API paths, outside DRF's exception handler.

    DRF covers everything inside a view; this catches failures raised before the
    view (middleware, URL resolution) so an API client never receives Django's
    HTML error page. Non-API paths keep Django's default behaviour.
    """

    api_prefixes = ("/api/", "/health/")

    def process_exception(self, request, exception):
        if not request.path.startswith(self.api_prefixes):
            return None

        request_id = getattr(request, "request_id", "-")
        status_code = 503 if is_dependency_failure(exception) else 500
        code, message = DEFAULT_CODES[status_code]
        logging.getLogger("django.request").exception(
            "unhandled exception request_id=%s path=%s status=%s",
            request_id,
            request.path,
            status_code,
        )
        response = JsonResponse(
            {
                "error": {"code": code, "message": message, "fields": {}},
                "request_id": request_id,
            },
            status=status_code,
        )
        response["X-Request-ID"] = request_id
        return response
