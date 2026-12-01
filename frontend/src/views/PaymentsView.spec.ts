import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import { ApiRequestError } from '@/api/http'
import type { PaymentRecord } from '@/api/types'

const mocks = vi.hoisted(() => ({ fetchPayments: vi.fn() }))

vi.mock('@/api/payments', () => ({ fetchPayments: mocks.fetchPayments }))

import PaymentsView from '@/views/PaymentsView.vue'

function record(overrides: Partial<PaymentRecord> = {}): PaymentRecord {
  return {
    id: '1',
    attempt_no: 'PAY20261201100000000001',
    order_no: '20261201000000ABC123',
    order_status: 'paid',
    order_status_display: '已支付',
    result: 'success',
    result_display: '模拟支付成功',
    amount: '39.80',
    is_mock: true,
    note: '',
    created_at: '2026-12-01T10:00:30Z',
    replayed: false,
    ...overrides,
  }
}

function page(items: PaymentRecord[], total = items.length) {
  return { items, page: 1, page_size: 20, total }
}

async function mountView(query: Record<string, string> = {}) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/payments', name: 'payments', component: { template: '<div />' } },
      { path: '/orders', name: 'orders', component: { template: '<div />' } },
    ],
  })
  await router.push({ name: 'payments', query })
  await router.isReady()
  const wrapper = mount(PaymentsView, { global: { plugins: [router] } })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  mocks.fetchPayments.mockReset().mockResolvedValue(
    page([record(), record({ id: '2', attempt_no: 'PAY2', result: 'failed', result_display: '模拟支付失败', amount: '19.90' })]),
  )
})

describe('PaymentsView（交易记录）', () => {
  it('[UNIT-FE-75][I05-T04] 只展示服务端返回的本人流水，并标注模拟支付', async () => {
    const wrapper = await mountView()

    expect(mocks.fetchPayments).toHaveBeenCalledWith({})
    expect(wrapper.get('[role="note"]').text()).toContain('模拟支付，不发生资金交易')
    expect(wrapper.get('[role="note"]').text()).toContain('不采集银行卡信息')
    expect(wrapper.findAll('.pay-row')).toHaveLength(2)
    expect(wrapper.text()).toContain('PAY20261201100000000001')
    expect(wrapper.text()).toContain('¥39.80')
    expect(wrapper.text()).toContain('模拟支付成功')
    expect(wrapper.text()).toContain('模拟支付失败')
    expect(wrapper.text()).toContain('订单状态：已支付')
  })

  it('[UNIT-FE-76][I05-T04] 从订单详情进入时按订单号过滤', async () => {
    await mountView({ order_no: '20261201000000ABC123' })

    expect(mocks.fetchPayments).toHaveBeenCalledWith({ order_no: '20261201000000ABC123' })
  })

  it('[UNIT-FE-77][I05-T04] 没有流水时给出空态，不伪造记录', async () => {
    mocks.fetchPayments.mockResolvedValue(page([], 0))
    const wrapper = await mountView()

    expect(wrapper.text()).toContain('还没有交易记录')
    expect(wrapper.findAll('.pay-row')).toHaveLength(0)
  })

  it('[UNIT-FE-78][I05-T04] 加载失败展示服务端原因并可重试', async () => {
    mocks.fetchPayments.mockRejectedValueOnce(
      new ApiRequestError({ code: 'NETWORK_ERROR', message: '网络异常，请稍后重试' }),
    )
    const wrapper = await mountView()

    expect(wrapper.get('.empty').text()).toContain('网络异常')
    await wrapper.findAll('button').find((btn) => btn.text() === '重新加载')?.trigger('click')
    await flushPromises()
    expect(wrapper.findAll('.pay-row')).toHaveLength(2)
  })
})
