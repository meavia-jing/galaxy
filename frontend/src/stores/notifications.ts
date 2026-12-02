import { defineStore } from 'pinia'
import { ref } from 'vue'

import {
  fetchUnreadCount,
  markAllNotificationsRead,
  markNotificationRead,
} from '@/api/notifications'
import type { MarkReadResult, ReadAllResult } from '@/api/types'

/**
 * 未读数只有一个来源：服务端返回的 `unread_count`。
 *
 * 刻意不做「本地减一」的乐观更新——列表与徽标各自请求时，本地加减会与
 * 服务端计数漂移；这里所有写操作的结果都用响应里的 `unread_count` 覆盖。
 * `seq` 用来丢弃迟到的旧响应：连续刷新时以最后一次请求为准。
 */
export const useNotificationStore = defineStore('notifications', () => {
  const unreadCount = ref(0)
  const seq = ref(0)

  function applyUnread(count: number, token: number): void {
    if (token !== seq.value) return
    unreadCount.value = Math.max(0, count)
  }

  /** 拉取未读数；未登录或网络失败时返回 null，不把错误抛给头部组件。 */
  async function fetchUnread(): Promise<number | null> {
    const token = ++seq.value
    try {
      const payload = await fetchUnreadCount()
      applyUnread(payload.unread_count, token)
      return payload.unread_count
    } catch {
      return null
    }
  }

  /** 单条已读：重复已读时 `changed=false`，计数仍是服务端返回的那个值。 */
  async function markRead(id: string): Promise<MarkReadResult> {
    const token = ++seq.value
    const result = await markNotificationRead(id)
    applyUnread(result.unread_count, token)
    return result
  }

  /** 批量已读：`throughId` 之后的新通知由服务端保证不被误标。 */
  async function markAllRead(throughId: number): Promise<ReadAllResult> {
    const token = ++seq.value
    const result = await markAllNotificationsRead(throughId)
    applyUnread(result.unread_count, token)
    return result
  }

  /** 退出登录时清零，避免下一个账号看到上一个账号的徽标。 */
  function reset(): void {
    seq.value += 1
    unreadCount.value = 0
  }

  return { unreadCount, fetchUnread, markRead, markAllRead, reset }
})
