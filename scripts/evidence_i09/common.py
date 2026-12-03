"""证据包共用：结果表、造数、清理。

临时数据统一带 ``i09ev_`` 用户名前缀与 ``i09ev-`` 商品 slug 前缀，
``cleanup()`` 按「会话 → 通知 → 订单 → 商品 → 用户」的顺序删（会话对订单是 PROTECT）。
"""
from __future__ import annotations

import json
import uuid
from decimal import Decimal
from pathlib import Path

from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.accounts.models import AuditLog
from apps.catalog.models import Category, Product, SKU
from apps.notifications.models import Notification, NotificationOutbox
from apps.orders.models import Order, OrderItem
from apps.support.models import Conversation

ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / "docs" / "acceptance" / "I09" / "assets"
UI = ASSETS / "ui"

PREFIX = "i09ev_"
PWD = "Pass2026!"
TAG = uuid.uuid4().hex[:6]
ROWS: list[dict] = []


def client(user) -> APIClient:
    api = APIClient()
    api.force_authenticate(user=user)
    return api


def dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


def call(label: str, api: APIClient, method: str, url: str, *, data=None, params=None) -> dict:
    fn = getattr(api, method)
    resp = fn(url, data, format="json") if data is not None else fn(url, params)
    entry = {"label": label, "method": method.upper(), "url": url}
    if data is not None:
        entry["request"] = data
    if params:
        entry["query"] = params
    entry["status"] = resp.status_code
    entry["response"] = resp.data
    return entry


def code_of(entry: dict) -> str:
    return ((entry.get("response") or {}).get("error") or {}).get("code", "")


def fields_of(entry: dict) -> dict:
    return ((entry.get("response") or {}).get("error") or {}).get("fields") or {}


def record(
    row_id, task, title, steps, expect, calls, actual, ok, *, images=(), note="", status=None
) -> None:
    ROWS.append(
        {
            "id": row_id,
            "task": task,
            "title": title,
            "steps": list(steps),
            "expect": expect,
            "calls": list(calls),
            "actual": actual,
            "ok": bool(ok),
            "status": status or ("pass" if ok else "fail"),
            "images": list(images),
            "note": note,
        }
    )


# ------------------------------------------------------------------ 造数
def mk_user(name: str, role: str = "user"):
    return get_user_model().objects.create_user(
        username=f"{PREFIX}{name}_{TAG}", password=PWD, nickname=f"证据{name}", role=role
    )


def mk_sku(tag: str):
    category = Category.objects.order_by("pk").first()
    if category is None:
        raise RuntimeError("没有可用分类，请先执行 manage.py seed_demo")
    product = Product.objects.create(
        category=category,
        title=f"证据商品-{tag}-{TAG}",
        slug=f"i09ev-{tag}-{TAG}",
        status=Product.Status.ACTIVE,
    )
    return SKU.objects.create(
        product=product, sku_code=f"I09EV-{tag}-{TAG}", price=Decimal("19.90"), stock_total=50
    )


def mk_order(user, sku) -> Order:
    total = sku.price
    order = Order.objects.create(
        user=user,
        subtotal=total,
        payable_amount=total,
        address_snapshot={"recipient": "证据", "phone": "13800138000", "detail": "证据路 1 号"},
    )
    OrderItem.objects.create(
        order=order,
        sku=sku,
        product_title=sku.product.title,
        sku_code=sku.sku_code,
        attributes=sku.attributes or {},
        unit_price=sku.price,
        quantity=1,
        line_amount=sku.price,
    )
    return order


def mk_conv(owner, order) -> Conversation:
    return Conversation.objects.create(user=owner, order=order)


def claim(api: APIClient, conv_id: int) -> dict:
    return call("客服领取", api, "post", f"/api/v1/support/conversations/{conv_id}/claim/")


def send(api: APIClient, conv_id: int, cid: str, body: str) -> dict:
    return call(
        f"发送消息（client_message_id={cid}）",
        api,
        "post",
        f"/api/v1/conversations/{conv_id}/messages/",
        data={"client_message_id": cid, "body": body},
    )


# ------------------------------------------------------------------ 清理
def cleanup(users: list) -> None:
    User = get_user_model()
    pks = [u.pk for u in users if u and u.pk]
    conv_pks = list(Conversation.objects.filter(user_id__in=pks).values_list("pk", flat=True))

    def safe(label, fn):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - 清理失败必须暴露
            print(f"[WARN] 清理 {label} 失败：{exc}")

    safe(
        "审计",
        lambda: AuditLog.objects.filter(
            resource_type="conversation", resource_id__in=[str(p) for p in conv_pks]
        ).delete(),
    )
    safe("会话", lambda: Conversation.objects.filter(pk__in=conv_pks).delete())
    safe("通知", lambda: Notification.objects.filter(user_id__in=pks).delete())
    safe("投递任务", lambda: NotificationOutbox.objects.filter(user_id__in=pks).delete())
    safe("订单", lambda: Order.objects.filter(user_id__in=pks).delete())
    safe("商品", lambda: Product.objects.filter(slug__endswith=TAG).delete())
    safe("用户", lambda: User.objects.filter(pk__in=pks).delete())

    leftover = {
        "会话": Conversation.objects.filter(pk__in=conv_pks).count(),
        "订单": Order.objects.filter(user_id__in=pks).count(),
        "商品": Product.objects.filter(slug__endswith=TAG).count(),
        "用户": User.objects.filter(pk__in=pks).count(),
    }
    remaining = {k: v for k, v in leftover.items() if v}
    print("[cleanup] " + ("零残留" if not remaining else f"残留 {remaining}"))


def sweep_stale() -> None:
    stale = list(get_user_model().objects.filter(username__startswith=PREFIX))
    if stale:
        print(f"[cleanup] 清扫上次中断的 {len(stale)} 个临时账号")
        cleanup(stale)
    Product.objects.filter(slug__startswith="i09ev-").delete()


def poll_fixture(env: dict) -> None:
    """专供浏览器轮询实测的干净会话：已领取、无历史消息。"""
    conv = mk_conv(env["owner"], mk_order(env["owner"], env["sku"]))
    claim(client(env["a1"]), conv.pk)
    env["poll_conv"] = conv.pk
