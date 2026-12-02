import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { NotificationItem, UnreadCount } from '@/api/types'

const mocks = vi.hoisted(() => ({
  fetchUnreadCount: vi.fn(),
  markNotificationRead: vi.fn(),
  markAllNotificationsRead: vi.fn(),
}))

vi.mock('@/api/notifications', () => ({
  fetchUnreadCount: mocks.fetchUnreadCount,
  markNotificationRead: mocks.markNotificationRead,
  markAllNotificationsRead: mocks.markAllNotificationsRead,
}))

import { useNotificationStore } from '@/stores/notifications'

function item(overrides: Partial<NotificationItem> = {}): NotificationItem {
  return {
    id: '1',
    event_key: 'order:20261201000000AAA:created',
    category: 'order',
    category_display: '订单',
    title: '订单已创建',
    body: '订单已创建。',
    link: '/orders/20261201000000AAA',
    order_no: '20261201000000AAA',
    coupon_no: '',
    is_read: false,
    read_at: null,
    created_at: '2026-12-02T06:00:00Z',
    ...overrides,
  }
}

beforeEach(() => {
  setActivePinia(createPinia())
  mocks.fetchUnreadCount.mockReset().mockResolvedValue({ unread_count: 3 })
  mocks.markNotificationRead.mockReset()
  mocks.markAllNotificationsRead.mockReset()
})

describe('notification store', () => {
  it('[UNIT-FE-93][I07-T04] 未读数取服务端值，失败不清零', async () => {
    const store = useNotificationStore()
    expect(store.unreadCount).toBe(0)

    await expect(store.fetchUnread()).resolves.toBe(3)
    expect(store.unreadCount).toBe(3)

    mocks.fetchUnreadCount.mockRejectedValueOnce(new Error('网络异常'))
    await expect(store.fetchUnread()).resolves.toBeNull()
    expect(store.unreadCount).toBe(3)
  })

  it('[UNIT-FE-94][I07-T04] 单条已读用响应里的 unread_count 覆盖，不做本地减一', async () => {
    const store = useNotificationStore()
    store.unreadCount = 5

    // 服务端认为仍有 4 条未读：本地从 5 直接减一是 4，看似相同；
    // 这里故意让服务端返回 2，验证前端不会自作主张算成 4。
    mocks.markNotificationRead.mockResolvedValue({
      id: '1',
      changed: true,
      unread_count: 2,
      notification: item({ is_read: true, read_at: '2026-12-02T07:00:00Z' }),
    })

    const result = await store.markRead('1')

    expect(mocks.markNotificationRead).toHaveBeenCalledWith('1')
    expect(result.changed).toBe(true)
    expect(store.unreadCount).toBe(2)

    // 重复已读：changed=false，计数仍以服务端为准。
    mocks.markNotificationRead.mockResolvedValue({
      id: '1',
      changed: false,
      unread_count: 2,
      notification: item({ is_read: true, read_at: '2026-12-02T07:00:00Z' }),
    })
    await store.markRead('1')
    expect(store.unreadCount).toBe(2)
  })

  it('[UNIT-FE-95][I07-T04] 批量已读透传 through_id，迟到的旧响应不覆盖新计数', async () => {
    const store = useNotificationStore()

    let resolveSlow: (value: UnreadCount) => void = () => {}
    mocks.fetchUnreadCount.mockImplementationOnce(
      () => new Promise<UnreadCount>((resolve) => (resolveSlow = resolve)),
    )
    const slow = store.fetchUnread()

    mocks.markAllNotificationsRead.mockResolvedValue({
      marked: 3,
      unread_count: 1,
      through_id: 3,
    })
    await store.markAllRead(3)

    expect(mocks.markAllNotificationsRead).toHaveBeenCalledWith(3)
    expect(store.unreadCount).toBe(1)

    // 先发出的慢请求后返回：必须被丢弃，否则会把计数改回旧值。
    resolveSlow({ unread_count: 9 })
    await slow
    expect(store.unreadCount).toBe(1)
  })

  it('[UNIT-FE-96][I07-T04] 退出登录清零未读数', async () => {
    const store = useNotificationStore()
    await store.fetchUnread()
    expect(store.unreadCount).toBe(3)

    store.reset()
    expect(store.unreadCount).toBe(0)
  })
})
