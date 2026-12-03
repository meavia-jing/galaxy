"""客服会话权限类（I09-T01）。

成员资格（发起人 / 已领取客服）依赖对象数据，在服务层用 ``viewer_role`` 判定；
这里只放与对象无关的角色门槛：客服工作台与领取仅 ``role=agent``。
"""
from rest_framework.permissions import BasePermission


class IsAgent(BasePermission):
    """仅 ``role=agent``；管理员是只读角色，不能领取会话。"""

    message = "需要客服权限"

    def has_permission(self, request, view):
        user = getattr(request, "user", None)
        if not (user and getattr(user, "is_authenticated", False)):
            return False
        # 用 getattr 兜底：缺少该属性时拒绝，而不是 500。
        return bool(getattr(user, "is_agent", False))
