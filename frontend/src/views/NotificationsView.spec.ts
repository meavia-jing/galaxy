import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import { ApiRequestError } from '@/api/http'
import type { NotificationItem, PageResult } from '@/api/types'

const mocks = vi.hoisted(() => ({
  fetchNotifications: vi.fn(),
  fetchUnreadCount: vi.fn(),
  markNotificationRead: vi.fn(),
  markAllNotificationsRead: vi.fn(),
}))

vi.mock('@/api/notifications', () => ({
  fetchNotifications: mocks.fetchNotifications,
  fetchUnreadCount: mocks.fetchUnreadCount,
  markNotificationRead: mocks.markNotificationRead,
  markAllNotificationsRead: mocks.markAllNotificationsRead,
}))

import NotificationsView from '@/views/NotificationsView.vue'

function item(overrides: Partial<NotificationItem> = {}): NotificationItem {
  const id = overrides.id ?? '1'
  return {
    id,
    event_key: `order:20261201000000AA${id}:created`,
    category: 'order',
    category_display: '订单',
    title: '订单已创建',
    body: `订单 20261201000000AA${id} 已创建，请尽快完成支付。`,
    link: `/orders/20261201000000AA${id}`,
    order_no: `20261201000000AA${id}`,
    coupon_no: '',
    is_read: false,
    read_at: null,
    created_at: '2026-12-02T06:00:00Z',
    ...overrides,
  }
}

function page(items: NotificationItem[]): PageResult<NotificationItem> {
  return { items, page: 1, page_size: 20, total: items.length }
}

async function mountView() {
  const pinia = createPinia()
  setActivePinia(pinia)
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/notifications', name: 'notifications', component: { template: '<div />' } },
      { path: '/orders/:orderNo', name: 'order-detail', component: { template: '<div />' } },
      { path: '/coupons', name: 'coupons', component: { template: '<div />' } },
    ],
  })
  await router.push('/notifications')
  await router.isReady()
  const wrapper = mount(NotificationsView, { global: { plugins: [pinia, router] } })
  await flushPromises()
  return { wrapper, router }
}

function buttonByText(wrapper: Awaited<ReturnType<typeof mountView>>['wrapper'], text: string) {
  return wrapper.findAll('button').find((btn) => btn.text() === text)
}

beforeEach(() => {
  mocks.fetchNotifications.mockReset().mockResolvedValue(page([item()]))
  mocks.fetchUnreadCount.mockReset().mockResolvedValue({ unread_count: 1 })
  mocks.markNotificationRead.mockReset()
  mocks.markAllNotificationsRead.mockReset()
})

describe('NotificationsView', () => {
  it('[UNIT-FE-97][I07-T04] 渲染列表，未读数与列表未读项数都取服务端值', async () => {
    mocks.fetchNotifications.mockResolvedValue(
      page([item({ id: '3' }), item({ id: '2' }), item({ id: '1', is_read: true, read_at: '2026-12-02T07:00:00Z' })]),
    )
    mocks.fetchUnreadCount.mockResolvedValue({ unread_count: 2 })
    const { wrapper } = await mountView()

    expect(mocks.fetchNotifications).toHaveBeenCalledWith({ is_read: undefined, page: 1 })
    expect(wrapper.get('[data-test="unread-count"]').text()).toBe('未读 2 条')
    expect(wrapper.findAll('[data-test="unread-dot"]')).toHaveLength(2)
    expect(wrapper.text()).toContain('订单已创建')
    expect(wrapper.text()).toContain('未读')
  })

  it('[UNIT-FE-98][I07-T04] 切到未读页签按 is_read=false 请求，只展示未读项', async () => {
    mocks.fetchNotifications.mockResolvedValueOnce(page([item({ id: '2' }), item({ id: '1' })]))
    const { wrapper } = await mountView()

    mocks.fetchNotifications.mockResolvedValueOnce(page([item({ id: '2' })]))
    await buttonByText(wrapper, '未读')?.trigger('click')
    await flushPromises()

    expect(mocks.fetchNotifications).toHaveBeenLastCalledWith({ is_read: false, page: 1 })
    expect(wrapper.findAll('[data-test="unread-dot"]')).toHaveLength(1)
  })

  it('[UNIT-FE-99][I07-T04] 单条已读后刷新列表，计数以服务端返回为准', async () => {
    mocks.fetchNotifications.mockResolvedValueOnce(page([item({ id: '2' }), item({ id: '1' })]))
    mocks.fetchUnreadCount.mockResolvedValueOnce({ unread_count: 2 })
    const { wrapper } = await mountView()
    expect(wrapper.get('[data-test="unread-count"]').text()).toBe('未读 2 条')

    mocks.markNotificationRead.mockResolvedValue({
      id: '2',
      changed: true,
      unread_count: 1,
      notification: item({ id: '2', is_read: true, read_at: '2026-12-02T07:30:00Z' }),
    })
    mocks.fetchNotifications.mockResolvedValueOnce(
      page([item({ id: '2', is_read: true, read_at: '2026-12-02T07:30:00Z' }), item({ id: '1' })]),
    )
    mocks.fetchUnreadCount.mockResolvedValueOnce({ unread_count: 1 })

    await wrapper.get('[data-test="notif-2"] .notif__action').trigger('click')
    await flushPromises()

    expect(mocks.markNotificationRead).toHaveBeenCalledWith('2')
    expect(wrapper.get('[role="status"]').text()).toContain('已标记为已读')
    expect(wrapper.get('[data-test="unread-count"]').text()).toBe('未读 1 条')
    expect(wrapper.get('[data-test="notif-2"]').findAll('[data-test="unread-dot"]')).toHaveLength(0)
  })

  it('[UNIT-FE-100][I07-T04] 全部已读用当前列表最大 ID 作 through_id，之后新到的通知仍未读', async () => {
    mocks.fetchNotifications.mockResolvedValueOnce(
      page([item({ id: '3' }), item({ id: '2' }), item({ id: '1' })]),
    )
    mocks.fetchUnreadCount.mockResolvedValueOnce({ unread_count: 3 })
    const { wrapper } = await mountView()

    mocks.markAllNotificationsRead.mockResolvedValue({ marked: 3, unread_count: 1, through_id: 3 })
    // 服务端在两次列表请求之间多出一条 id=4 的新通知，它不在本次截止 ID 之内。
    mocks.fetchNotifications.mockResolvedValueOnce(
      page([
        item({ id: '4' }),
        item({ id: '3', is_read: true, read_at: '2026-12-02T08:00:00Z' }),
        item({ id: '2', is_read: true, read_at: '2026-12-02T08:00:00Z' }),
        item({ id: '1', is_read: true, read_at: '2026-12-02T08:00:00Z' }),
      ]),
    )
    mocks.fetchUnreadCount.mockResolvedValueOnce({ unread_count: 1 })

    await buttonByText(wrapper, '全部已读')?.trigger('click')
    await flushPromises()

    expect(mocks.markAllNotificationsRead).toHaveBeenCalledWith(3)
    expect(wrapper.get('[role="status"]').text()).toContain('已将 3 条通知标记为已读')
    expect(wrapper.get('[data-test="unread-count"]').text()).toBe('未读 1 条')
    expect(wrapper.findAll('[data-test="unread-dot"]')).toHaveLength(1)
    expect(wrapper.get('[data-test="notif-4"]').findAll('[data-test="unread-dot"]')).toHaveLength(1)
  })

  it('[UNIT-FE-101][I07-T04] 空态区分「全部」与「未读」，不伪造通知', async () => {
    mocks.fetchNotifications.mockResolvedValueOnce(page([]))
    mocks.fetchUnreadCount.mockResolvedValueOnce({ unread_count: 0 })
    const { wrapper } = await mountView()

    expect(wrapper.get('.empty').text()).toContain('还没有通知')
    expect(wrapper.findAll('.notif')).toHaveLength(0)
    expect(wrapper.get('[data-test="unread-count"]').text()).toBe('未读 0 条')

    mocks.fetchNotifications.mockResolvedValueOnce(page([]))
    await buttonByText(wrapper, '未读')?.trigger('click')
    await flushPromises()

    expect(wrapper.get('.empty').text()).toContain('没有未读通知')
  })

  it('[UNIT-FE-102][I07-T04] 加载失败展示错误并可重试', async () => {
    mocks.fetchNotifications
      .mockRejectedValueOnce(new ApiRequestError({ code: 'NETWORK_ERROR', message: '服务不可用' }))
      .mockResolvedValueOnce(page([item({ id: '9' })]))
    mocks.fetchUnreadCount.mockResolvedValue({ unread_count: 1 })
    const { wrapper } = await mountView()

    expect(wrapper.get('.empty').text()).toContain('服务不可用')
    await buttonByText(wrapper, '重新加载')?.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('订单已创建')
  })

  it('[UNIT-FE-103][I07-T04] 点开通知先标已读，再按快照链接跳转', async () => {
    mocks.fetchNotifications.mockResolvedValueOnce(page([item({ id: '2' })]))
    const { wrapper, router } = await mountView()

    mocks.markNotificationRead.mockResolvedValue({
      id: '2',
      changed: true,
      unread_count: 0,
      notification: item({ id: '2', is_read: true, read_at: '2026-12-02T08:10:00Z' }),
    })
    mocks.fetchNotifications.mockResolvedValueOnce(
      page([item({ id: '2', is_read: true, read_at: '2026-12-02T08:10:00Z' })]),
    )
    mocks.fetchUnreadCount.mockResolvedValueOnce({ unread_count: 0 })

    await wrapper.get('[data-test="notif-2"] .notif__main').trigger('click')
    await flushPromises()

    expect(mocks.markNotificationRead).toHaveBeenCalledWith('2')
    expect(router.currentRoute.value.fullPath).toBe('/orders/20261201000000AA2')
  })
})
