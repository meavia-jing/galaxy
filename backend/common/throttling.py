"""Throttles that fail open when their cache backend is unavailable."""
import hashlib
import logging
import math

from rest_framework.throttling import ScopedRateThrottle, SimpleRateThrottle

logger = logging.getLogger(__name__)


class FailOpenMixin:
    """Rate limiting must never take authentication down with it.

    ``ScopedRateThrottle`` reads and writes the Django cache. With Redis down
    those calls raise ``ConnectionError`` and DRF turns the request into a 500
    before the view (and its exception handler) ever runs. Failing open keeps
    the endpoint usable; the outage is visible in the WARNING log.
    """

    def allow_request(self, request, view):
        try:
            return super().allow_request(request, view)
        except Exception as exc:  # noqa: BLE001 - cache outages must fail open
            logger.warning(
                "throttle bypassed scope=%s path=%s error=%r",
                getattr(self, "scope", "-"),
                request.path,
                exc,
            )
            return True


class ResilientScopedRateThrottle(FailOpenMixin, ScopedRateThrottle):
    """View-declared ``throttle_scope``, fail-open on cache errors."""


class FixedScopeThrottle(FailOpenMixin, SimpleRateThrottle):
    """Throttle whose scope is fixed per class instead of per view.

    ``ScopedRateThrottle`` can only serve one scope per view (it reads
    ``view.throttle_scope``), so a view that needs two limits at the same time
    declares two classes instead.
    """

    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


class AuthIpThrottle(FixedScopeThrottle):
    """30/min per client IP — stops a single-source password guesser."""

    scope = "auth_ip"


class AuthAccountThrottle(FixedScopeThrottle):
    """5/min per account name — stops guessers that rotate source IPs.

    ``auth_ip`` alone is bypassed by anyone with a proxy pool, so the submitted
    username gets its own bucket. Normalisation matches
    ``ShopTokenObtainPairSerializer`` (trim + lower); without it `` Alice `` and
    ``alice`` would be two buckets and the limit could be multiplied at will.
    The name is hashed so cache keys stay free of PII and of arbitrary user
    input (Redis keys must not receive raw ``username`` values).
    """

    scope = "auth_account"

    def get_cache_key(self, request, view):
        username = self._submitted_username(request)
        if username is None:
            return None
        digest = hashlib.sha256(username.encode("utf-8")).hexdigest()
        return self.cache_format % {"scope": self.scope, "ident": f"u{digest}"}

    @staticmethod
    def _submitted_username(request):
        data = getattr(request, "data", None)
        if not isinstance(data, dict):
            return None
        raw = data.get("username")
        if not isinstance(raw, str):
            return None
        return raw.strip().lower() or None


def login_throttled_message(wait) -> str:
    """429 message for login.

    DRF's default mixes a translated head with an untranslated tail
    （``请求超过了限速。 Expected available in 60 seconds.``）, which reaches the
    login page verbatim. Round up like ``Throttled`` does so the wording and the
    ``Retry-After`` header never disagree.
    """
    seconds = math.ceil(wait) if wait else 0
    if seconds > 0:
        return f"登录尝试过于频繁，请 {seconds} 秒后再试"
    return "登录尝试过于频繁，请稍后再试"
