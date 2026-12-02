import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import type { UserProfile } from '@/api/types'

const mocks = vi.hoisted(() => ({
  fetchUnreadCount: vi.fn(),
}))

vi.mock('@/api/notifications', () => ({
  fetchUnreadCount: mocks.fetchUnreadCount,
  markNotificationRead: vi.fn(),
  markAllNotificationsRead: vi.fn(),
}))

import { setAccessToken } from '@/api/http'
import SiteHeader from '@/components/SiteHeader.vue'
import { useAuthStore } from '@/stores/auth'
import { useNotificationStore } from '@/stores/notifications'

const profile: UserProfile = {
  id: '1',
  username: 'demo',
  nickname: '演示用户',
  email: '',
  role: 'user',
  must_change_password: false,
  date_joined: '2026-11-15T00:00:00Z',
}

async function mountHeader() {
  const pinia = createPinia()
  setActivePinia(pinia)
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/:pathMatch(.*)*', name: 'any', component: { template: '<div />' } },
    ],
  })
  await router.push('/')
  await router.isReady()
  const wrapper = mount(SiteHeader, { global: { plugins: [pinia, router] } })
  await flushPromises()
  return { wrapper, router }
}

function login(): void {
  const auth = useAuthStore()
  auth.user = profile
  setAccessToken('access-1')
}

beforeEach(() => {
  setAccessToken(null)
  mocks.fetchUnreadCount.mockReset().mockResolvedValue({ unread_count: 0 })
})

describe('SiteHeader 通知入口', () => {
  it('[UNIT-FE-104][I07-T04] 未登录不显示通知入口，也不请求未读数', async () => {
    const { wrapper } = await mountHeader()

    expect(wrapper.find('.nav__notif').exists()).toBe(false)
    expect(mocks.fetchUnreadCount).not.toHaveBeenCalled()
  })

  it('[UNIT-FE-105][I07-T04] 登录后显示通知入口与未读徽标，超过 99 显示 99+', async () => {
    mocks.fetchUnreadCount.mockResolvedValue({ unread_count: 120 })
    const { wrapper } = await mountHeader()

    login()
    await flushPromises()

    const entry = wrapper.get('.nav__notif')
    expect(entry.attributes('href')).toBe('/notifications')
    expect(wrapper.get('[data-test="notif-badge"]').text()).toBe('99+')
  })

  it('[UNIT-FE-106][I07-T04] 退出登录后入口消失、未读数清零', async () => {
    mocks.fetchUnreadCount.mockResolvedValue({ unread_count: 4 })
    const { wrapper } = await mountHeader()
    login()
    await flushPromises()
    expect(wrapper.get('[data-test="notif-badge"]').text()).toBe('4')

    const auth = useAuthStore()
    auth.user = null
    setAccessToken(null)
    await flushPromises()

    expect(wrapper.find('.nav__notif').exists()).toBe(false)
    expect(useNotificationStore().unreadCount).toBe(0)
  })
})
