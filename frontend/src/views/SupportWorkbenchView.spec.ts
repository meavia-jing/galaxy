import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import type { ConversationSummary } from '@/api/conversationTypes'
import { ApiRequestError } from '@/api/http'
import type { PageResult } from '@/api/types'

const mocks = vi.hoisted(() => ({
  fetchSupportQueue: vi.fn(),
  claimSupportConversation: vi.fn(),
  user: { value: { role: 'agent' } as { role: string } | null },
}))

vi.mock('@/api/conversations', () => ({
  fetchSupportQueue: mocks.fetchSupportQueue,
  claimSupportConversation: mocks.claimSupportConversation,
}))

vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({ get user() { return mocks.user.value } }),
}))

import SupportWorkbenchView from '@/views/SupportWorkbenchView.vue'

/** 客服工作台（I09-T04）：角色闸门、队列切换、领取与并发失败。 */

function conversation(overrides: Partial<ConversationSummary> = {}): ConversationSummary {
  const id = overrides.id ?? '1'
  return {
    id,
    status: 'waiting',
    status_display: '待领取',
    viewer_role: 'agent',
    order: {
      order_no: '20261203000000BB0002',
      status: 'paid',
      status_display: '已支付',
      created_at: '2026-12-02T03:00:00Z',
      payable_amount: '120.00',
    },
    assigned_agent: null,
    unread_count: 0,
    last_message_at: null,
    created_at: '2026-12-03T03:00:00Z',
    claimed_at: null,
    closed_at: null,
    ...overrides,
  }
}

function page(items: ConversationSummary[]): PageResult<ConversationSummary> {
  return { items, page: 1, page_size: 20, total: items.length }
}

async function mountView() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/support/workbench', name: 'support-workbench', component: { template: '<div />' } },
      { path: '/conversations/:id', name: 'conversation-detail', component: { template: '<div />' } },
    ],
  })
  await router.push('/support/workbench')
  await router.isReady()
  const wrapper = mount(SupportWorkbenchView, { global: { plugins: [router] } })
  await flushPromises()
  return { wrapper, router }
}

beforeEach(() => {
  mocks.user.value = { role: 'agent' }
  mocks.fetchSupportQueue.mockReset().mockResolvedValue(page([conversation()]))
  mocks.claimSupportConversation.mockReset()
})

describe('SupportWorkbenchView', () => {
  it('[UNIT-FE-148][I09-T04] 非客服角色只看到无权限提示，一次队列请求都不发', async () => {
    mocks.user.value = { role: 'user' }
    const { wrapper } = await mountView()

    expect(wrapper.text()).toContain('仅对客服角色开放')
    expect(mocks.fetchSupportQueue).not.toHaveBeenCalled()
  })

  it('[UNIT-FE-149][I09-T04] 默认打开待领取池，切换标签按 status 重新拉取', async () => {
    const { wrapper } = await mountView()
    expect(mocks.fetchSupportQueue).toHaveBeenLastCalledWith({ status: 'waiting' })

    const activeTab = wrapper.findAll('button').find((btn) => btn.text() === '处理中')
    await activeTab!.trigger('click')
    await flushPromises()

    expect(mocks.fetchSupportQueue).toHaveBeenLastCalledWith({ status: 'active' })
  })

  it('[UNIT-FE-150][I09-T04] 领取成功后跳转到该会话详情', async () => {
    mocks.claimSupportConversation.mockResolvedValue({
      ...conversation({ id: '31', status: 'active', status_display: '处理中' }),
      changed: true,
    })
    const { wrapper, router } = await mountView()

    await wrapper.get('[data-test="claim-button"]').trigger('click')
    await flushPromises()

    expect(mocks.claimSupportConversation).toHaveBeenCalledWith('1')
    expect(router.currentRoute.value.name).toBe('conversation-detail')
    expect(router.currentRoute.value.params.id).toBe('31')
  })

  it('[UNIT-FE-151][I09-T04] 领取被抢（409）时提示并刷新队列，不跳转', async () => {
    mocks.claimSupportConversation.mockRejectedValue(
      new ApiRequestError({
        code: 'CONVERSATION_ALREADY_CLAIMED',
        message: '会话已被其他客服领取',
      }),
    )
    const { wrapper, router } = await mountView()
    const before = mocks.fetchSupportQueue.mock.calls.length

    await wrapper.get('[data-test="claim-button"]').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('会话已被其他客服领取')
    expect(mocks.fetchSupportQueue.mock.calls.length).toBe(before + 1)
    expect(router.currentRoute.value.name).toBe('support-workbench')
  })

  it('[UNIT-FE-152][I09-T04] 处理中/已关闭不显示领取按钮，改为打开会话', async () => {
    mocks.fetchSupportQueue.mockResolvedValue(
      page([conversation({ id: '9', status: 'active', status_display: '处理中' })]),
    )
    const { wrapper } = await mountView()

    expect(wrapper.find('[data-test="claim-button"]').exists()).toBe(false)
    const open = wrapper.findAll('button').find((btn) => btn.text() === '打开会话')
    expect(open).toBeTruthy()
  })

  it('[UNIT-FE-153][I09-T04] 队列为空时按标签给不同空态文案', async () => {
    mocks.fetchSupportQueue.mockResolvedValue(page([]))
    const { wrapper } = await mountView()
    expect(wrapper.text()).toContain('暂时没有待领取会话')

    const closedTab = wrapper.findAll('button').find((btn) => btn.text() === '已关闭')
    await closedTab!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('这里还没有你的会话')
  })
})
