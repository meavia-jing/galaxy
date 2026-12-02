import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  apiGet: vi.fn(),
  apiPost: vi.fn(),
}))

vi.mock('@/api/http', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/http')>()
  return { ...actual, ...mocks }
})

import {
  fetchNotifications,
  fetchUnreadCount,
  markAllNotificationsRead,
  markNotificationRead,
} from '@/api/notifications'

beforeEach(() => {
  mocks.apiGet.mockReset().mockResolvedValue({ items: [], total: 0 })
  mocks.apiPost.mockReset().mockResolvedValue({ unread_count: 0 })
})

describe('notifications API', () => {
  it('[UNIT-FE-90][I07-T04] 列表打到 /notifications/，is_read 只在明确传入时携带', async () => {
    await fetchNotifications()
    expect(mocks.apiGet).toHaveBeenCalledWith('/notifications/', undefined)

    await fetchNotifications({ is_read: false })
    expect(mocks.apiGet).toHaveBeenLastCalledWith('/notifications/', { is_read: false })
  })

  it('[UNIT-FE-91][I07-T04] 分页只在第二页起带 page，未读数走独立端点', async () => {
    await fetchNotifications({ page: 1 })
    expect(mocks.apiGet).toHaveBeenLastCalledWith('/notifications/', undefined)

    await fetchNotifications({ page: 2, is_read: true })
    expect(mocks.apiGet).toHaveBeenLastCalledWith('/notifications/', { is_read: true, page: 2 })

    await fetchUnreadCount()
    expect(mocks.apiGet).toHaveBeenLastCalledWith('/notifications/unread-count/')
  })

  it('[UNIT-FE-92][I07-T04] 已读与批量已读的路径、方法、载荷', async () => {
    await markNotificationRead('42')
    expect(mocks.apiPost).toHaveBeenCalledWith('/notifications/42/read/')

    await markAllNotificationsRead(42)
    expect(mocks.apiPost).toHaveBeenLastCalledWith('/notifications/read-all/', {
      through_id: 42,
    })
  })
})
