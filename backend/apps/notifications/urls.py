"""站内通知路由（I07-T03）。

四条路径都要求登录；``read-all`` 必须在 ``<int:pk>/read/`` 之前声明，
否则 ``read-all`` 会被当作 ``pk`` 解析（DRF 的 ``int`` 转换器不会匹配到，
但仍然按书写顺序保证可读性）。
"""
from django.urls import path

from .views import (
    NotificationListView,
    NotificationMarkReadView,
    NotificationReadAllView,
    NotificationUnreadCountView,
)

urlpatterns = [
    path("notifications/", NotificationListView.as_view(), name="notification-list"),
    path(
        "notifications/unread-count/",
        NotificationUnreadCountView.as_view(),
        name="notification-unread-count",
    ),
    path(
        "notifications/read-all/",
        NotificationReadAllView.as_view(),
        name="notification-read-all",
    ),
    path(
        "notifications/<int:pk>/read/",
        NotificationMarkReadView.as_view(),
        name="notification-mark-read",
    ),
]
