/** 站内通知的类型定义（I07-T04），字段与 `notifications.serializers` 一一对齐。 */

/** 通知分类：订单事件 / 领券事件。 */
export type NotificationCategory = 'order' | 'coupon'

/**
 * `GET /api/v1/notifications/` 的一行。
 *
 * `is_read` 由服务端按 `read_at` 推导，前端只看这个布尔，
 * 不自行用 `read_at === null` 判断（避免两套口径）。
 */
export interface NotificationItem {
  id: string
  event_key: string
  category: NotificationCategory
  category_display: string
  title: string
  body: string
  link: string
  order_no: string
  coupon_no: string
  is_read: boolean
  read_at: string | null
  created_at: string
}

/** `GET /api/v1/notifications/unread-count/`：与列表 `is_read=false` 同源。 */
export interface UnreadCount {
  unread_count: number
}

/** `POST /api/v1/notifications/<id>/read/`：`changed=false` 表示重复已读。 */
export interface MarkReadResult {
  id: string
  changed: boolean
  unread_count: number
  notification: NotificationItem
}

/** `POST /api/v1/notifications/read-all/`：只影响 `id <= through_id`。 */
export interface ReadAllResult {
  marked: number
  unread_count: number
  through_id: number
}
