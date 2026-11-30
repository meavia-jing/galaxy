"""Token helpers: embed auth_version so tokens die on logout/password change."""
from django.contrib.auth import get_user_model
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework_simplejwt.tokens import RefreshToken

from .serializers import UserSerializer


def tokens_for_user(user):
    refresh = RefreshToken.for_user(user)
    refresh["auth_version"] = user.auth_version
    access = refresh.access_token
    access["auth_version"] = user.auth_version
    return refresh, access


class ShopTokenObtainPairSerializer(TokenObtainPairSerializer):
    """Login by username + password; adds auth_version claims and user payload."""

    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        token["auth_version"] = user.auth_version
        return token

    def validate(self, attrs):
        username = (attrs.get("username") or "").strip().lower()
        User = get_user_model()
        user = User.objects.filter(username=username).first()
        data = super().validate({"username": username, "password": attrs.get("password")})
        if user is not None and user.must_change_password:
            # 顶层保留该标志：前端 LoginView 直接判 payload.must_change_password 决定跳转。
            data["must_change_password"] = True
        # user 字段与 GET /users/me/ 用同一个序列化器，避免两处契约漂移
        # （此前这里是手写的小字典，缺 email / date_joined / must_change_password）。
        data["user"] = (
            UserSerializer(user).data
            if user is not None
            else {"id": None, "username": username, "nickname": "", "email": "", "role": "user"}
        )
        return data
