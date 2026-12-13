"""员工专用的 OpenAPI Schema 与 Swagger 文档入口。

文档暴露完整接口面，不能对公网匿名开放。这里同时支持两种身份：

* 管理员在 ``/admin/`` 登录后，同源 Cookie 让 Swagger UI 直接可用；
* 自动化或命令行可用 JWT Bearer 访问。

权限口径与运营后台一致：仅 ``is_staff_allowed``（管理员/超级管理员）。
"""
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework.authentication import SessionAuthentication

from common.authentication import DatabaseBackedJWTAuthentication
from common.permissions import IsStaff


class StaffSchemaView(SpectacularAPIView):
    """OpenAPI Schema：仅员工可见。"""

    authentication_classes = [DatabaseBackedJWTAuthentication, SessionAuthentication]
    permission_classes = [IsStaff]


class StaffSwaggerView(SpectacularSwaggerView):
    """Swagger UI：仅员工可见。"""

    authentication_classes = [DatabaseBackedJWTAuthentication, SessionAuthentication]
    permission_classes = [IsStaff]
