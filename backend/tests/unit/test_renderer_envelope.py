"""[UNIT-ENV-01~03][I10 收尾后补] 信封渲染器对裸 dict 的 4xx/5xx 兜底。

为什么单独测：DRF 的异常处理器会自己组装 `{"error": ...}`，但**不是所有**错误都走它——
就绪探针这类直接 `Response(<裸 dict>, status=503)` 的视图会落到渲染器兜底分支。
兜底分支原先硬编码 `code="ERROR"`，监控按 code 分支时永远匹配不上，故改为按
`DEFAULT_CODES` 映射，并在此钉住行为。
"""
from __future__ import annotations

import json

import pytest
from rest_framework import status
from rest_framework.response import Response

from common.renderers import EnvelopeJSONRenderer


def _render(data, status_code):
    response = Response(data, status=status_code)
    renderer = EnvelopeJSONRenderer()
    raw = renderer.render(data, renderer_context={"response": response})
    return json.loads(raw)


@pytest.mark.parametrize(
    ("status_code", "expected_code"),
    [
        (status.HTTP_400_BAD_REQUEST, "INVALID_REQUEST"),
        (status.HTTP_404_NOT_FOUND, "NOT_FOUND"),
        (status.HTTP_503_SERVICE_UNAVAILABLE, "DEPENDENCY_UNAVAILABLE"),
    ],
)
def test_bare_dict_error_uses_contract_code(status_code, expected_code):
    """[UNIT-ENV-01] 裸 dict 的 4xx/5xx 使用 DEFAULT_CODES，而不是一律 `ERROR`。"""
    body = _render({"detail": "boom"}, status_code)

    assert body["error"]["code"] == expected_code
    assert body["error"]["message"] != "请求失败"
    assert body["error"]["fields"] == {"detail": "boom"}
    assert body["request_id"]


def test_unknown_status_keeps_fallback_code():
    """[UNIT-ENV-02] 未登记的 4xx（405）仍回落到 `ERROR`，不臆造新码。"""
    body = _render({"detail": "method not allowed"}, status.HTTP_405_METHOD_NOT_ALLOWED)

    assert body["error"]["code"] == "ERROR"
    assert body["error"]["message"] == "请求失败"


def test_explicit_error_payload_is_not_rewritten():
    """[UNIT-ENV-03] 已是 `{"error": ...}` 的响应原样保留，渲染器只补 request_id。"""
    original = {"error": {"code": "PRICE_CHANGED", "message": "价格变化", "fields": {"a": "1"}}}
    body = _render(original, status.HTTP_409_CONFLICT)

    assert body["error"] == original["error"]
    assert body["request_id"]
