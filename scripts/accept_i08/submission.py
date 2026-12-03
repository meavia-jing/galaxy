"""T01：评价提交与购买资格（签署清单 §1 的 4 行）。"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.db import connection

from apps.orders.models import Order
from apps.reviews.models import Review

from .common import api, code_of, fields_of, make_order, make_product, make_user, record


def _submission_checks(owner, stranger, product, sku, client) -> None:
    order = make_order(owner, sku, status=Order.Status.COMPLETED)
    item = order.items.first()
    url = f"/api/v1/orders/{order.order_no}/items/{item.pk}/reviews/"
    response = client.post(url, {"rating": 5, "content": "很好"}, format="json")
    body = response.data or {}
    record(
        "T01-1 本人 completed 订单项可评价",
        response.status_code == 201
        and body.get("status") == "pending"
        and body.get("product_title") == item.product_title
        and body.get("sku_code") == item.sku_code,
        f"{response.status_code}，status={body.get('status')}，"
        f"快照={body.get('product_title')}/{body.get('sku_code')}",
    )

    # 并发：12 个线程同时打同一订单项，只应成 1 条。
    race_order = make_order(owner, sku, status=Order.Status.COMPLETED)
    race_item = race_order.items.first()
    race_url = f"/api/v1/orders/{race_order.order_no}/items/{race_item.pk}/reviews/"
    barrier = Barrier(12)

    def worker(index: int):
        try:
            thread_client = api(owner)
            barrier.wait(timeout=15)
            resp = thread_client.post(
                race_url, {"rating": 5, "content": f"并发 {index}"}, format="json"
            )
            return resp.status_code, code_of(resp)
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=12) as pool:
        outcomes = list(pool.map(worker, range(12)))
    created = sum(1 for status_code, _ in outcomes if status_code == 201)
    conflicts = sum(
        1
        for status_code, code in outcomes
        if status_code == 409 and code == "REVIEW_ALREADY_EXISTS"
    )
    rows = Review.objects.filter(order_item=race_item).count()
    record(
        "T01-2 同订单项并发只有一条",
        created == 1 and conflicts == 11 and rows == 1,
        f"201={created}，409 REVIEW_ALREADY_EXISTS={conflicts}，库内 {rows} 行",
    )

    # 参数边界：每个用例一个订单项，避免互相占用。
    edge_order = make_order(owner, sku, status=Order.Status.COMPLETED, count=7)
    edge_items = list(edge_order.items.all())

    def post_edge(index: int, payload: dict):
        return api(owner).post(
            f"/api/v1/orders/{edge_order.order_no}/items/{edge_items[index].pk}/reviews/",
            payload,
            format="json",
        )

    cases = {
        "rating=0": (post_edge(0, {"rating": 0, "content": "x"}), "rating"),
        "rating=6": (post_edge(1, {"rating": 6, "content": "x"}), "rating"),
        "rating=abc": (post_edge(2, {"rating": "abc", "content": "x"}), "rating"),
        "缺 rating": (post_edge(3, {"content": "x"}), "rating"),
        "content 1001": (post_edge(4, {"rating": 5, "content": "字" * 1001}), "content"),
    }
    bad = [
        f"{name}={resp.status_code}/fields.{key}={'有' if key in fields_of(resp) else '无'}"
        for name, (resp, key) in cases.items()
        if not (resp.status_code == 400 and key in fields_of(resp))
    ]
    full = post_edge(5, {"rating": 5, "content": "字" * 1000})
    empty = post_edge(6, {"rating": 4, "content": ""})
    record(
        "T01-3 星级 1~5 且正文 ≤1000 字",
        not bad and full.status_code == 201 and empty.status_code == 201,
        f"非法项异常={bad or '无'}；1000 字={full.status_code}，空正文={empty.status_code}",
    )

    unpaid = make_order(owner, sku, status=Order.Status.PENDING_PAYMENT)
    unpaid_resp = api(owner).post(
        f"/api/v1/orders/{unpaid.order_no}/items/{unpaid.items.first().pk}/reviews/",
        {"rating": 5, "content": "未支付"},
        format="json",
    )
    foreign_resp = api(stranger).post(url, {"rating": 5, "content": "他人"}, format="json")
    missing_resp = api(stranger).post(
        "/api/v1/orders/NOT-EXIST-000/items/999999/reviews/",
        {"rating": 5, "content": "不存在"},
        format="json",
    )
    record(
        "T01-4 未支付 409、他人与不存在同 404",
        unpaid_resp.status_code == 409
        and code_of(unpaid_resp) == "ORDER_NOT_COMPLETED"
        and foreign_resp.status_code == 404
        and code_of(foreign_resp) == "ORDER_NOT_FOUND"
        and foreign_resp.data.get("error") == missing_resp.data.get("error"),
        f"未支付 {unpaid_resp.status_code}/{code_of(unpaid_resp)}；他人 {foreign_resp.status_code}/"
        f"{code_of(foreign_resp)}；同信封="
        f"{foreign_resp.data.get('error') == missing_resp.data.get('error')}",
    )


def t01_checks(users: list) -> None:
    owner = make_user("t01")
    stranger = make_user("t01b")
    users.extend([owner, stranger])
    product, sku = make_product("t01")
    _submission_checks(owner, stranger, product, sku, api(owner))
