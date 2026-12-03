"""L0：会话三表、消息去重键、已读游标唯一键、通知切点字段与迁移是否在位（只读）。"""
from __future__ import annotations

from django.db import connection

from apps.notifications.models import Notification, NotificationOutbox

from .common import record

SUPPORT_TABLES = ("support_conversation", "support_message", "support_conversation_read")


def _scalar(cursor, sql: str, params=None) -> int:
    cursor.execute(sql, params)
    row = cursor.fetchone()
    return int(row[0] or 0) if row else 0


def l0_checks() -> None:
    tables = set(connection.introspection.table_names())
    missing = [name for name in SUPPORT_TABLES if name not in tables]
    record(
        "L0-1 会话三表存在",
        not missing,
        f"missing={missing or '无'}（conversation / message / read）",
    )

    with connection.cursor() as cursor:
        unique_message = _scalar(
            cursor,
            "SELECT COUNT(*) FROM information_schema.statistics WHERE table_schema = DATABASE() "
            "AND table_name = 'support_message' AND index_name = 'message_client_id_uniq' "
            "AND non_unique = 0",
        )
        unique_read = _scalar(
            cursor,
            "SELECT COUNT(*) FROM information_schema.statistics WHERE table_schema = DATABASE() "
            "AND table_name = 'support_conversation_read' AND index_name = 'conv_read_user_uniq' "
            "AND non_unique = 0",
        )
        record(
            "L0-2 消息去重键与已读唯一键在位",
            unique_message >= 3 and unique_read >= 2,
            f"message_client_id_uniq 列数={unique_message}（应为 3：会话+发送者+ID），"
            f"conv_read_user_uniq 列数={unique_read}（应为 2）",
        )

        cutoff_field = _scalar(
            cursor,
            "SELECT COUNT(*) FROM information_schema.columns WHERE table_schema = DATABASE() "
            "AND table_name = 'notifications_cutoff' AND column_name = 'message_max_id'",
        )
        migrations = _scalar(
            cursor,
            "SELECT COUNT(*) FROM django_migrations WHERE app = 'support' AND name = '0001_initial'",
        )
        migrate_notif = _scalar(
            cursor,
            "SELECT COUNT(*) FROM django_migrations WHERE app = 'notifications' "
            "AND name = '0003_notificationcutoff_message_max_id_and_more'",
        )
    # 枚举是应用层口径（DB 只存 varchar），所以用模型而不是 information_schema 判断。
    has_source = NotificationOutbox.Source.CONVERSATION in NotificationOutbox.Source.values
    has_category = Notification.Category.SUPPORT in Notification.Category.values
    record(
        "L0-3 通知切点、来源与分类在位",
        cutoff_field == 1
        and has_source
        and has_category
        and migrations == 1
        and migrate_notif == 1,
        f"message_max_id={cutoff_field}，Source.CONVERSATION={has_source}，"
        f"Category.SUPPORT={has_category}，support.0001={migrations == 1}，"
        f"notifications.0003={migrate_notif == 1}",
    )

    with connection.cursor() as cursor:
        status_check = _scalar(
            cursor,
            "SELECT COUNT(*) FROM information_schema.table_constraints WHERE table_schema = DATABASE() "
            "AND table_name = 'support_conversation' AND constraint_type = 'CHECK' "
            "AND constraint_name = 'conversation_status_agent_consistent'",
        )
        record(
            "L0-4 会话状态与领取人一致性约束在位",
            status_check >= 1,
            f"CHECK conversation_status_agent_consistent={status_check}"
            "（active/closed 必须有领取人，waiting 必须没有）",
        )
