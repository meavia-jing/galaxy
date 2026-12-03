import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiRequestError } from '@/api/http'

const mocks = vi.hoisted(() => ({
  createConversation: vi.fn(),
  fetchOrders: vi.fn(),
}))

vi.mock('@/api/conversations', () => ({ createConversation: mocks.createConversation }))
vi.mock('@/api/orders', () => ({ fetchOrders: mocks.fetchOrders }))

import ConversationCreatePanel from '@/components/ConversationCreatePanel.vue'

/** 发起会话面板（I09-T04）：订单选择、创建、已有会话复用、错误态。 */

const ORDER_NO = '20261203000000AA0001'

const order = {
  id: '1',
  order_no: ORDER_NO,
  status: 'completed',
  status_display: '已完成',
  payable_amount: '88.00',
  item_count: 1,
  titles: ['测试商品'],
  created_at: '2026-12-02T02:00:00Z',
}

async function mountPanel() {
  const wrapper = mount(ConversationCreatePanel)
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  mocks.createConversation.mockReset()
  mocks.fetchOrders.mockReset().mockResolvedValue({
    items: [order],
    page: 1,
    page_size: 20,
    total: 1,
  })
})

describe('ConversationCreatePanel', () => {
  it('[UNIT-FE-165][I09-T04] 默认选中第一笔订单，创建成功后把会话 ID 上抛', async () => {
    mocks.createConversation.mockResolvedValue({ id: '42' })
    const wrapper = await mountPanel()

    expect((wrapper.get('[data-test="order-select"]').element as HTMLSelectElement).value).toBe(
      ORDER_NO,
    )

    await wrapper.get('[data-test="create-button"]').trigger('click')
    await flushPromises()

    expect(mocks.createConversation).toHaveBeenCalledWith(ORDER_NO)
    expect(wrapper.emitted('open')).toEqual([['42']])
  })

  it('[UNIT-FE-166][I09-T04] 已有未关闭会话时直接打开既有会话，不当成错误', async () => {
    mocks.createConversation.mockRejectedValue(
      new ApiRequestError({
        code: 'CONVERSATION_ALREADY_OPEN',
        message: '该订单已有进行中的会话',
        fields: { conversation_id: '55' },
      }),
    )
    const wrapper = await mountPanel()

    await wrapper.get('[data-test="create-button"]').trigger('click')
    await flushPromises()

    expect(wrapper.emitted('open')).toEqual([['55']])
    expect(wrapper.text()).not.toContain('发起会话失败')
  })

  it('[UNIT-FE-167][I09-T04] 其他错误在面板内提示，不上抛', async () => {
    mocks.createConversation.mockRejectedValue(
      new ApiRequestError({ code: 'ORDER_NOT_FOUND', message: '订单不存在' }),
    )
    const wrapper = await mountPanel()

    await wrapper.get('[data-test="create-button"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('[role="alert"]').text()).toBe('订单不存在')
    expect(wrapper.emitted('open')).toBeUndefined()
  })

  it('[UNIT-FE-168][I09-T04] 订单拉取失败时仍可渲染，创建前提示先选订单', async () => {
    mocks.fetchOrders.mockRejectedValue(new ApiRequestError({ code: 'NETWORK_ERROR', message: '网络异常' }))
    const wrapper = await mountPanel()

    expect(wrapper.findAll('[data-test="order-select"] option')).toHaveLength(1)
    await wrapper.get('[data-test="create-button"]').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('请先选择要咨询的订单')
    expect(mocks.createConversation).not.toHaveBeenCalled()
  })
})
