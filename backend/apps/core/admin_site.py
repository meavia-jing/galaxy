"""运营后台站点（``/admin/``）。

这里**不重写后台**，只换掉 Django Admin 的外壳。所有能力——模型注册、内联、
列表筛选、搜索、批量动作、字段只读、权限口径、操作日志——仍由
``django.contrib.admin`` 提供，本文件只做四件事：

1. 品牌与配色：``shop-admin/admin.css`` 覆盖 Django 默认的蓝灰配色与顶栏；
2. 登录页：``admin/shop/login.html``；
3. 首页：``admin/shop/index.html``，把「模型清单」升级为运营概览
   （待办数字 + 入口卡片 + 最近操作）；
4. 顶栏快捷导航：``each_context()`` 注入 ``shop_nav``。

刻意不做的事：不新增模型、不改迁移、不动任何 ``ModelAdmin``。
因此 ``python manage.py makemigrations --check`` 仍然无变更，既有验收路径
（``/admin/accounts/user/``、``/admin/reviews/review/`` 等）全部保持原样。

关于权限：Django 的 ``get_app_list()`` 会先按 ``has_module_permission``
过滤掉整个 app。本项目里「运营」账号没有 Django 权限位、靠
``ReviewAdmin.has_change_permission`` 这类自定义判定放行，于是**默认后台首页
对运营账号是一张白纸**（app_list 为空），只能手敲 URL 进去。所以这里的入口
清单改用 ``has_view_or_change_permission`` 逐个模型判定，导航与指标链接也只
给得进去的地址，避免出现点进去 403 的死链。
"""
from __future__ import annotations

from typing import Any

from django.apps import apps as global_apps
from django.contrib.admin import AdminSite
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from django.utils.text import capfirst


class ShopAdminSite(AdminSite):
    """云集商城的运营后台站点。"""

    site_header = "云集商城 · 运营后台"
    site_title = "云集商城 运营后台"
    index_title = "运营概览"
    index_template = "admin/shop/index.html"
    login_template = "admin/shop/login.html"

    # 顶栏快捷入口：(URL name, 文案)。取不到或没权限的自动跳过，
    # 所以以后给订单/支付补 ModelAdmin 时这里不用改。
    nav_items = (
        ("admin:index", "概览"),
        ("admin:catalog_product_changelist", "商品"),
        ("admin:orders_order_changelist", "订单"),
        ("admin:reviews_review_changelist", "评价"),
        ("admin:support_conversation_changelist", "客服会话"),
        ("admin:accounts_user_changelist", "用户"),
        ("admin:accounts_auditlog_changelist", "审计日志"),
    )

    # 首页「管理入口」的 app 排列顺序：运营最常用的在前，Django 自带的收在最后。
    app_order = (
        "catalog",
        "orders",
        "coupons",
        "reviews",
        "support",
        "cms",
        "notifications",
        "accounts",
        "cart",
        "payments",
        "auth",
        "token_blacklist",
    )

    def each_context(self, request) -> dict[str, Any]:
        context = super().each_context(request)
        context["shop_apps"] = self._shop_apps(request)
        context["shop_nav"] = self._build_nav(request)
        return context

    def index(self, request, extra_context=None):
        extra_context = dict(extra_context or {})
        extra_context.setdefault("shop_stats", self._build_stats(request))
        return super().index(request, extra_context=extra_context)

    # ------------------------------------------------------------------ 内部

    def _admin_url(self, url_name: str) -> str:
        try:
            return reverse(url_name, current_app=self.name)
        except NoReverseMatch:
            return ""

    def _shop_apps(self, request) -> list[dict[str, Any]]:
        """当前账号能进的后台模块，按 app 分组（同一个请求内只算一次）。

        判定口径与 changelist 视图一致：``has_view_or_change_permission``。
        """
        cached = getattr(request, "_shop_apps_cache", None)
        if cached is not None:
            return cached

        grouped: dict[str, dict[str, Any]] = {}
        order: list[str] = []
        for model, model_admin in self._registry.items():
            if not model_admin.has_view_or_change_permission(request):
                continue
            opts = model._meta
            app_label = opts.app_label
            if app_label not in grouped:
                try:
                    app_name = str(global_apps.get_app_config(app_label).verbose_name)
                except LookupError:  # pragma: no cover - 注册了但 app 不在 INSTALLED_APPS
                    app_name = app_label
                grouped[app_label] = {
                    "name": app_name,
                    "app_label": app_label,
                    "models": [],
                }
                order.append(app_label)
            grouped[app_label]["models"].append(
                {
                    "name": capfirst(str(opts.verbose_name_plural)),
                    "admin_url": self._admin_url(
                        f"admin:{app_label}_{opts.model_name}_changelist"
                    ),
                    "add_url": (
                        self._admin_url(f"admin:{app_label}_{opts.model_name}_add")
                        if model_admin.has_add_permission(request)
                        else ""
                    ),
                }
            )

        apps = [grouped[label] for label in order]
        rank = {label: index for index, label in enumerate(self.app_order)}
        apps.sort(key=lambda app: rank.get(app["app_label"], len(rank)))
        request._shop_apps_cache = apps
        return apps

    def _allowed_urls(self, request) -> set[str]:
        """当前账号真正进得去的 admin 列表页，用来给导航/指标卡把关。"""
        allowed: set[str] = set()
        for app in self._shop_apps(request):
            for model in app["models"]:
                if model["admin_url"]:
                    allowed.add(model["admin_url"])
        return allowed

    def _build_nav(self, request) -> list[dict[str, str]]:
        if not getattr(request.user, "is_active", False):
            return []
        allowed = self._allowed_urls(request)
        nav = []
        for url_name, label in self.nav_items:
            url = self._admin_url(url_name)
            # 概览页永远可进；其余按权限过滤。
            if url and (url_name == "admin:index" or url in allowed):
                nav.append({"url": url, "label": label})
        return nav

    def _build_stats(self, request) -> list[dict[str, Any]]:
        """首页顶部的六个指标。

        * 有权限的指标可点进对应列表页；没权限时只显示数字，不给死链接；
        * 任何一次查询失败（例如数据库还没 migrate）都退化成空列表，
          后台首页不能因为统计挂掉。
        """
        try:
            return self._query_stats(request)
        except Exception:  # noqa: BLE001 - 统计失败绝不影响后台首页
            return []

    def _query_stats(self, request) -> list[dict[str, Any]]:
        User = global_apps.get_model("accounts", "User")
        Product = global_apps.get_model("catalog", "Product")
        Order = global_apps.get_model("orders", "Order")
        Review = global_apps.get_model("reviews", "Review")
        Conversation = global_apps.get_model("support", "Conversation")

        allowed = self._allowed_urls(request)

        def link(url_name: str) -> str:
            url = self._admin_url(url_name)
            return url if url in allowed else ""

        today = timezone.localdate()
        pending_reviews = Review.objects.filter(status=Review.Status.PENDING).count()
        waiting_conversations = Conversation.objects.filter(
            status=Conversation.Status.WAITING
        ).count()

        return [
            {
                "label": "在售商品",
                "value": Product.objects.filter(status=Product.Status.ACTIVE).count(),
                "hint": f"全部 {Product.objects.count()} 个",
                "url": link("admin:catalog_product_changelist"),
                "tone": "brand",
            },
            {
                "label": "今日订单",
                "value": Order.objects.filter(created_at__date=today).count(),
                "hint": "按下单时间统计",
                "url": link("admin:orders_order_changelist"),
                "tone": "info",
            },
            {
                "label": "待发货",
                "value": Order.objects.filter(status=Order.Status.PAID).count(),
                "hint": "已支付未发货",
                "url": link("admin:orders_order_changelist"),
                "tone": "warn",
            },
            {
                "label": "待审评价",
                "value": pending_reviews,
                "hint": "待审核的评价" if pending_reviews else "没有积压",
                "url": link("admin:reviews_review_changelist"),
                "tone": "warn" if pending_reviews else "ok",
            },
            {
                "label": "待领取会话",
                "value": waiting_conversations,
                "hint": "客服尚未领取" if waiting_conversations else "没有排队",
                "url": link("admin:support_conversation_changelist"),
                "tone": "warn" if waiting_conversations else "ok",
            },
            {
                "label": "用户总数",
                "value": User.objects.count(),
                "hint": f"其中员工 {User.objects.filter(is_staff=True).count()} 人",
                "url": link("admin:accounts_user_changelist"),
                "tone": "neutral",
            },
        ]
