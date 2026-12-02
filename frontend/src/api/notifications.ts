import { apiGet, apiPost } from '@/api/http'
import type {
  MarkReadResult,
  NotificationItem,
  PageResult,
  ReadAllResult,
  UnreadCount,
} from '@/api/types'

export interface NotificationQuery {
  /** 留空返回全部；`false` 只看未读，`true` 只看已读。 */
  is_read?: boolean
  page?: number
}

/**
 * 通知列表：服务端固定按 ID 倒序并只返回本人通知。
 * 前端不传 `user_id`，也没有这个入口。
 */
export function fetchNotifications(
  query: NotificationQuery = {},
): Promise<PageResult<NotificationItem>> {
  const params: Record<string, unknown> = {}
  if (query.is_read !== undefined) params.is_read = query.is_read
  if (query.page && query.page > 1) params.page = query.page
  return apiGet<PageResult<NotificationItem>>(
    '/notifications/',
    Object.keys(params).length ? params : undefined,
  )
}

/** 未读数：徽标与列表都以后端返回值为准，前端不做乐观加减。 */
export function fetchUnreadCount(): Promise<UnreadCount> {
  return apiGet<UnreadCount>('/notifications/unread-count/')
}

/** 单条已读：重复调用返回 `changed=false`，未读数不二次减少。 */
export function markNotificationRead(id: string): Promise<MarkReadResult> {
  return apiPost<MarkReadResult>(`/notifications/${id}/read/`)
}

/**
 * 批量已读：`throughId` 必须是调用方当前列表的最大 ID。
 * 服务端只更新 `id <= throughId`，调用期间新到的通知仍保持未读。
 */
export function markAllNotificationsRead(throughId: number): Promise<ReadAllResult> {
  return apiPost<ReadAllResult>('/notifications/read-all/', { through_id: throughId })
}
