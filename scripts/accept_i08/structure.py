"""L0：评价表结构、订单项唯一键、星级 CHECK 与迁移是否在位（只读）。"""
from __future__ import annotations

from django.db import connection

from .common import record


def l0_checks() -> None:
    tables = set(connection.introspection.table_names())
    has_table = "reviews_review" in tables
    record("L0-1 评价表存在", has_table, f"reviews_review={'有' if has_table else '缺失'}")

    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT COUNT(*) FROM information_schema.statistics WHERE table_schema = DATABASE() "
            "AND table_name = 'reviews_review' AND column_name = 'order_item_id' AND non_unique = 0"
        )
        unique_item = cursor.fetchone()[0]
        cursor.execute(
            "SELECT COUNT(*) FROM information_schema.table_constraints WHERE table_schema = DATABASE() "
            "AND table_name = 'reviews_review' AND constraint_type = 'CHECK' "
            "AND constraint_name = 'review_rating_between_1_and_5'"
        )
        rating_check = cursor.fetchone()[0]
        cursor.execute(
            "SELECT COUNT(*) FROM django_migrations WHERE app = 'reviews' AND name = '0001_initial'"
        )
        migration = cursor.fetchone()[0]

    record(
        "L0-2 订单项唯一键在位",
        unique_item >= 1,
        f"order_item_id 唯一索引={unique_item}（一条订单项最多一条评价）",
    )
    record(
        "L0-3 星级约束与迁移在位",
        rating_check >= 1 and migration == 1,
        f"CHECK review_rating_between_1_and_5={rating_check}，reviews.0001 已应用={migration == 1}",
    )
