"""Liveness and readiness probes.

Liveness only reports the process; readiness checks DB and cache so a failing
dependency is visible without exposing configuration.
"""
import logging

from django.db import connection
from django.core.cache import cache
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from common.errors import DEFAULT_CODES

logger = logging.getLogger(__name__)


class LivenessSerializer(serializers.Serializer):
    status = serializers.CharField()
    service = serializers.CharField()


class ReadinessSerializer(serializers.Serializer):
    status = serializers.CharField()
    checks = serializers.DictField(child=serializers.CharField())


class ErrorDetailSerializer(serializers.Serializer):
    code = serializers.CharField()
    message = serializers.CharField()
    fields = serializers.DictField(child=serializers.CharField(), required=False)


class ErrorEnvelopeSerializer(serializers.Serializer):
    error = ErrorDetailSerializer()
    request_id = serializers.CharField()


class LiveView(APIView):
    permission_classes = [AllowAny]
    authentication_classes: list = []

    @extend_schema(responses=LivenessSerializer, summary="存活探针：只代表进程在跑")
    def get(self, request):
        return Response({"status": "ok", "service": "shop-api"})


class ReadyView(APIView):
    permission_classes = [AllowAny]
    authentication_classes: list = []

    @extend_schema(
        responses={200: ReadinessSerializer, 503: ErrorEnvelopeSerializer},
        summary="就绪探针：数据库或缓存不可用时返回 503 DEPENDENCY_UNAVAILABLE",
        description=(
            "200 返回 `data.status/checks`；503 走统一错误信封，`code=DEPENDENCY_UNAVAILABLE`，"
            "`fields` 只列不可用的依赖（如 `cache=unavailable`），方便监控按 code/字段分支。"
        ),
    )
    def get(self, request):
        checks = {}
        ok = True

        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                cursor.fetchone()
            checks["database"] = "ok"
        except Exception:  # noqa: BLE001
            logger.exception("readiness: database check failed")
            checks["database"] = "unavailable"
            ok = False

        try:
            cache.set("shop:health:ping", "1", 10)
            checks["cache"] = "ok" if cache.get("shop:health:ping") == "1" else "unavailable"
            if checks["cache"] != "ok":
                ok = False
        except Exception:  # noqa: BLE001
            logger.exception("readiness: cache check failed")
            checks["cache"] = "unavailable"
            ok = False

        if ok:
            return Response({"status": "ok", "checks": checks})

        # 降级时不套 200 的 data 形状：503 必须是标准错误信封，否则监控拿不到稳定 code。
        code, message = DEFAULT_CODES[status.HTTP_503_SERVICE_UNAVAILABLE]
        failed = {name: value for name, value in checks.items() if value != "ok"}
        return Response(
            {
                "error": {
                    "code": code,
                    "message": f"{message}：{'、'.join(sorted(failed))}",
                    "fields": failed,
                }
            },
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
