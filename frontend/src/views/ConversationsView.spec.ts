import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import { ApiRequestError } from '@/api/http'
import type { ConversationSummary } from '@/api/conversationTypes'
import type { PageResult } from '@/api/types'

const mocks = vi.hoisted(() => ({
  fetchConversations: vi.fn(),
  createConversation: vi.fn(),
  fetchOrders: vi.fn(),
}))

vi.mock('@/api/conversations', () => ({
  fetchConversations: mocks.fetchConversations,
  createConversation: mocks.createConversation,
}))

vi.mock('@/api/orders', () => ({ fetchOrders: mocks.fetchOrders }))

import ConversationsView from '@/views/ConversationsView.vue'

/** 用户会话列表 + 发起会话（I09-T04）。 */

function conversation(overrides: Partial<ConversationSummary> = {}): ConversationSummary {
  const id = overrides.id ?? '1'
  return {
    id,
    status: 'waiting',
    status_display: '待领取',
    viewer_role: 'user',
    order: {
      order_no: '20261203000000AA0001',
      status: 'completed',
      status_display: '已完成',
      created_at: '2026-12-02T02:00:00Z',
      payable_amount: '88.00',
    },
    assigned_agent: null,
    unread_count: 0,
    last_message_at: null,
    created_at: '2026-12-03T02:00:00Z',
    claimed_at: null,
    closed_at: null,
    ...overrides,
  }
}

function page(items: ConversationSummary[]): PageResult<ConversationSummary> {
  return { items, page: 1, page_size: 20, total: items.length }
}

function order(orderNo: string) {
  return {
    id: orderNo,
    order_no: orderNo,
    status: 'completed',
    status_display: '已完成',
    payable_amount: '88.00',
    item_count: 1,
    titles: ['测试商品'],
    created_at: '2026-12-02T02:00:00Z',
  }
}

async function mountView() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/conversations', name: 'conversations', component: { template: '<div />' } },
      { path: '/conversations/:id', name: 'conversation-detail', component: { template: '<div />' } },
    ],
  })
  await router.push('/conversations')
  await router.isReady()
  const wrapper = mount(ConversationsView, { global: { plugins: [router] } })
  await flushPromises()
  return { wrapper, router }
}

beforeEach(() => {
  mocks.fetchConversations.mockReset().mockResolvedValue(page([conversation()]))
  mocks.createConversation.mockReset()
  mocks.fetchOrders.mockReset().mockResolvedValue(page([order('20261203000000AA0001')] as never))
})

describe('ConversationsView', () => {
  it('[UNIT-FE-142][I09-T04] 渲染会话列表与未读徽标，未读为 0 时不显示徽标', async () => {
    mocks.fetchConversations.mockResolvedValue(
      page([
        conversation({ id: '2', unread_count: 3, status: 'active', status_display: '处理中' }),
        conversation({ id: '1', unread_count: 0 }),
      ]),
    )
    const { wrapper } = await mountView()

    expect(wrapper.text()).toContain('20261203000000AA0001')
    const badges = wrapper.findAll('[data-test="unread-badge"]')
    expect(badges).toHaveLength(1)
    expect(badges[0].text()).toBe('3')
  })

  it('[UNIT-FE-143][I09-T04] 创建会话成功后跳到详情页', async () => {
    mocks.createConversation.mockResolvedValue(conversation({ id: '77' }))
    const { wrapper, router } = await mountView()

    await wrapper.get('[data-test="order-select"]').setValue('20261203000000AA0001')
    await wrapper.get('[data-test="create-button"]').trigger('click')
    await flushPromises()

    expect(mocks.createConversation).toHaveBeenCalledWith('20261203000000AA0001')
    expect(router.currentRoute.value.name).toBe('conversation-detail')
    expect(router.currentRoute.value.params.id).toBe('77')
  })

  it('[UNIT-FE-144][I09-T04] 已有未关闭会话时 409 直接打开既有会话，不报错', async () => {
    mocks.createConversation.mockRejectedValue(
      new ApiRequestError({
        code: 'CONVERSATION_ALREADY_OPEN',
        message: '该订单已有进行中的会话',
        fields: { conversation_id: '55' },
      }),
    )
    const { wrapper, router } = await mountView()

    await wrapper.get('[data-test="create-button"]').trigger('click')
    await flushPromises()

    expect(router.currentRoute.value.name).toBe('conversation-detail')
    expect(router.currentRoute.value.params.id).toBe('55')
  })

  it('[UNIT-FE-145][I09-T04] 创建失败保留当前页并显示错误，不跳转', async () => {
    mocks.createConversation.mockRejectedValue(
      new ApiRequestError({ code: 'ORDER_NOT_FOUND', message: '订单不存在' }),
    )
    const { wrapper, router } = await mountView()

    await wrapper.get('[data-test="create-button"]').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('订单不存在')
    expect(router.currentRoute.value.name).toBe('conversations')
  })

  it('[UNIT-FE-146][I09-T04] 列表为空时显示空态，且不显示分页', async () => {
    mocks.fetchConversations.mockResolvedValue(page([]))
    const { wrapper } = await mountView()

    expect(wrapper.text()).toContain('还没有会话')
    expect(wrapper.text()).not.toContain('上一页')
  })

  it('[UNIT-FE-147][I09-T04] 列表加载失败显示重试按钮，点击后重新请求', async () => {
    mocks.fetchConversations
      .mockRejectedValueOnce(new ApiRequestError({ code: 'NETWORK_ERROR', message: '网络异常' }))
      .mockResolvedValueOnce(page([conversation()]))
    const { wrapper } = await mountView()

    expect(wrapper.text()).toContain('网络异常')
    const retry = wrapper.findAll('button').find((btn) => btn.text() === '重新加载')
    await retry!.trigger('click')
    await flushPromises()

    expect(mocks.fetchConversations).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('20261203000000AA0001')
  })
})
