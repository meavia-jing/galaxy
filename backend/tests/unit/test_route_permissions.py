"""[I12-T03] 路由权限结构门禁。

默认权限改为 IsAuthenticated 后，任何新增接口只要漏写 permission_classes
就自动要求登录；公开接口必须在视图上显式 AllowAny。本测试递归扫描
/api/v1/ 的全部路由，防止“某个视图忘记声明权限”悄悄回归。
"""
from __future__ import annotations

from django.conf import settings
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.views import APIView

from tests.api_matrix import PUBLIC_API_URL_NAMES, iter_api_patterns, view_class


def _collect():
    rows = []
    for route, pattern in iter_api_patterns():
        view_cls = view_class(pattern)
        assert view_cls is not None, f"{route} 不是类视图，无法做权限结构检查"
        rows.append((route, pattern.name, view_cls))
    return rows


def test_every_api_view_declares_permission_classes():
    for route, name, view_cls in _collect():
        assert "permission_classes" in view_cls.__dict__, (
            f"{route} ({name}) 未显式声明 permission_classes；"
            "默认权限虽然已是 IsAuthenticated，但接口必须写明自身口径"
        )


def test_public_allowlist_is_complete_and_explicit():
    rows = _collect()
    names = {name for _, name, _ in rows if name}
    missing = PUBLIC_API_URL_NAMES - names
    assert not missing, f"公开白名单中的 URL 不存在：{sorted(missing)}"

    for route, name, view_cls in rows:
        if name in PUBLIC_API_URL_NAMES:
            assert AllowAny in view_cls.permission_classes, (
                f"{route} ({name}) 是公开接口，必须显式 AllowAny"
            )
        else:
            assert AllowAny not in view_cls.permission_classes, (
                f"{route} ({name}) 不是公开接口，不应允许匿名访问"
            )


def test_default_permission_class_is_authenticated():
    assert settings.REST_FRAMEWORK["DEFAULT_PERMISSION_CLASSES"] == [
        "rest_framework.permissions.IsAuthenticated"
    ]


def test_new_view_without_permission_defaults_to_authenticated():
    class DummyView(APIView):
        pass

    assert list(DummyView.permission_classes) == [IsAuthenticated]
