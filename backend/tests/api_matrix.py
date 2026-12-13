"""API 路由枚举与权限矩阵共享工具（测试专用，不被 pytest 收集）。"""
from __future__ import annotations

import re

from django.urls import URLPattern, URLResolver, get_resolver

# 允许匿名访问的 /api/v1/ 路由；新增公开接口时必须同时更新这里与视图。
PUBLIC_API_URL_NAMES = frozenset(
    {
        "auth-register",
        "auth-login",
        "auth-refresh",
        "auth-logout",
        "auth-csrf",
        "category-list",
        "product-list",
        "product-detail",
        "banner-list",
        "content-page",
        "product-review-list",
        "product-review-summary",
        "coupon-template-list",
    }
)


def api_root() -> URLResolver:
    for entry in get_resolver().url_patterns:
        if isinstance(entry, URLResolver) and str(entry.pattern) == "api/v1/":
            return entry
    raise AssertionError("未找到 /api/v1/ 路由")


def iter_api_patterns(resolver: URLResolver | None = None, prefix: str = ""):
    """递归产出 ``(route, URLPattern)``，route 不含 /api/v1/ 前缀。"""
    resolver = resolver or api_root()
    for entry in resolver.url_patterns:
        route = prefix + str(entry.pattern)
        if isinstance(entry, URLResolver):
            yield from iter_api_patterns(entry, route)
        elif isinstance(entry, URLPattern):
            yield route, entry


def view_class(pattern: URLPattern):
    callback = pattern.callback
    return getattr(callback, "cls", None) or getattr(callback, "view_class", None)


def concrete_route(route: str) -> str:
    """把路由模式转成可请求的具体 URL 片段。

    同时兼容 path 转换器 ``<int:pk>`` 与 DRF Router 的正则
    ``^addresses/(?P<pk>[^/.]+)/$``，参数统一替换成 0。
    """
    route = route.strip("^$")
    route = re.sub(r"\(\?P<[^>]+>[^)]+\)", "0", route)
    route = re.sub(r"<[^>]+>", "0", route)
    return route.replace("\\", "")
