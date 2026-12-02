import { mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter, type Router } from 'vue-router'

import { ApiRequestError } from '@/api/http'
import type { OrderDetail, PaymentRecord } from '@/api/types'

const mocks = vi.hoisted(() => ({
  fetchOrder: vi.fn(),
  createMockPayment: vi.fn(),
}))

vi.mock('@/api/orders', () => ({ fetchOrder: mocks.fetchOrder }))
vi.mock('@/api/payments', () => ({ createMockPayment: mocks.createMockPayment }))

import PaymentView from '@/views/PaymentView.vue'

const ORDER_NO = '20261201000000ABC123'
const BASE = new Date('2026-12-01T10:00:00Z').getTime()

function detail(overrides: Partial<OrderDetail> = {}): OrderDetail {
  return {
    id: '1',
    order_no: ORDER_NO,
    status: 'pending_payment',
    status_display: '待支付',
    subtotal: '60.00',
    discount_amount: '0.00',
    shipping_amount: '0.00',
    payable_amount: '60.00',
    address: null,
    items: [
      {
        id: 1,
        sku_id: 'sku-1',
        product_title: '支付商品',
        sku_code: 'PAY-SKU-1',
        attributes: { 颜色: '黑色' },
        unit_price: '30.00',
        quantity: 2,
        line_amount: '60.00',
        review: null,
        can_review: false,
      },
    ],
    created_at: '2026-12-01T09:59:00Z',
    expires_at: new Date(BASE + 90_000).toISOString(),
    paid_at: null,
    shipped_at: null,
    completed_at: null,
    cancelled_at: null,
    closed_at: null,
    cancel_reason: '',
    allowed_actions: ['pay', 'cancel'],
    replayed: false,
    stock_released: false,
    events: [],
    ...overrides,
  }
}

function record(overrides: Partial<PaymentRecord> = {}): PaymentRecord {
  return {
    id: '1',
    attempt_no: 'PAY20261201100000000001',
    order_no: ORDER_NO,
    order_status: 'paid',
    order_status_display: '已支付',
    result: 'success',
    result_display: '模拟支付成功',
    amount: '60.00',
    is_mock: true,
    note: '',
    created_at: '2026-12-01T10:00:30Z',
    replayed: false,
    ...overrides,
  }
}

async function mountView(): Promise<{ wrapper: ReturnType<typeof mount>; router: Router }> {  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/orders', name: 'orders', component: { template: '<div />' } },
      { path: '/orders/:orderNo/pay', name: 'order-pay', component: { template: '<div />' } },
      { path: '/orders/:orderNo', name: 'order-detail', component: { template: '<div />' } },
    ],
  })
  await router.push({ name: 'order-pay', params: { orderNo: ORDER_NO } })
  await router.isReady()
  const wrapper = mount(PaymentView, {
    props: { orderNo: ORDER_NO },
    global: { plugins: [router] },
  })
  await vi.advanceTimersByTimeAsync(0)
  return { wrapper, router }
}

function buttonByText(wrapper: ReturnType<typeof mount>, text: string) {
  return wrapper.findAll('button').find((btn) => btn.text() === text)
}

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(BASE)
  mocks.fetchOrder.mockReset().mockResolvedValue(detail())
  mocks.createMockPayment.mockReset()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('PaymentView（模拟支付页）', () => {
  it('[UNIT-FE-67][I05-T04] 显著标注不发生资金交易，页面没有任何银行卡输入框', async () => {
    const { wrapper } = await mountView()

    const notice = wrapper.get('[role="note"]').text()
    expect(notice).toContain('模拟支付，不发生资金交易')
    expect(notice).toContain('不采集银行卡信息')
    expect(notice).toContain('不会产生任何扣款')
    // 不采集银行卡信息：整页没有任何输入控件，金额只读服务端快照。
    expect(wrapper.findAll('input')).toHaveLength(0)
    expect(wrapper.text()).toContain('¥60.00')
    expect(wrapper.text()).toContain('2 件')
  })

  it('[UNIT-FE-68][I05-T04] 倒计时基于服务端 expires_at，归零后禁用支付并显示订单已关闭', async () => {
    const { wrapper } = await mountView()

    expect(wrapper.text()).toContain('01:30')
    await vi.advanceTimersByTimeAsync(30_000)
    expect(wrapper.text()).toContain('01:00')

    await vi.advanceTimersByTimeAsync(61_000)
    expect(wrapper.get('[role="alert"]').text()).toContain('订单已关闭')
    for (const label of ['模拟支付成功', '模拟支付失败', '中止支付']) {
      expect(buttonByText(wrapper, label)?.attributes('disabled')).toBeDefined()
    }
    // 倒计时归零不发起支付：接口一次都没被调用。
    expect(mocks.createMockPayment).not.toHaveBeenCalled()
  })

  it('[UNIT-FE-69][I05-T04] 模拟支付成功：带幂等键调用接口并跳回订单详情', async () => {
    mocks.createMockPayment.mockResolvedValue(record())
    const { wrapper, router } = await mountView()

    const key = mocks.createMockPayment.mock.calls.length
    await buttonByText(wrapper, '模拟支付成功')?.trigger('click')
    await vi.advanceTimersByTimeAsync(0)

    expect(mocks.createMockPayment).toHaveBeenCalledTimes(key + 1)
    const [orderNo, result, idempotencyKey] = mocks.createMockPayment.mock.calls[key]
    expect(orderNo).toBe(ORDER_NO)
    expect(result).toBe('success')
    expect(typeof idempotencyKey).toBe('string')
    expect(idempotencyKey.length).toBeGreaterThan(8)
    expect(router.currentRoute.value.name).toBe('order-detail')
  })

  it('[UNIT-FE-70][I05-T04] 网络失败后重试沿用同一个幂等键，不多写流水', async () => {
    mocks.createMockPayment
      .mockRejectedValueOnce(
        new ApiRequestError({ code: 'NETWORK_ERROR', message: '网络异常，请稍后重试' }),
      )
      .mockResolvedValueOnce(record({ result: 'failed', result_display: '模拟支付失败' }))
    const { wrapper } = await mountView()

    await buttonByText(wrapper, '模拟支付失败')?.trigger('click')
    await vi.advanceTimersByTimeAsync(0)
    expect(wrapper.get('[role="alert"]').text()).toContain('网络异常')

    await buttonByText(wrapper, '模拟支付失败')?.trigger('click')
    await vi.advanceTimersByTimeAsync(0)

    expect(mocks.createMockPayment).toHaveBeenCalledTimes(2)
    const firstKey = mocks.createMockPayment.mock.calls[0][2]
    const secondKey = mocks.createMockPayment.mock.calls[1][2]
    expect(secondKey).toBe(firstKey)
  })

  it('[UNIT-FE-71][I05-T04] 失败结果是一次完成的尝试，下一次换新幂等键并提示仍可支付', async () => {
    mocks.createMockPayment.mockResolvedValue(
      record({ result: 'failed', result_display: '模拟支付失败', order_status: 'pending_payment' }),
    )
    const { wrapper } = await mountView()

    await buttonByText(wrapper, '模拟支付失败')?.trigger('click')
    await vi.advanceTimersByTimeAsync(0)
    expect(wrapper.get('[role="status"]').text()).toContain('订单仍可继续支付')

    await buttonByText(wrapper, '模拟支付失败')?.trigger('click')
    await vi.advanceTimersByTimeAsync(0)

    const firstKey = mocks.createMockPayment.mock.calls[0][2]
    const secondKey = mocks.createMockPayment.mock.calls[1][2]
    expect(secondKey).not.toBe(firstKey)
  })

  it('[UNIT-FE-72][I05-T04] 409 显示服务端原因并重新拉取订单状态', async () => {
    mocks.fetchOrder
      .mockResolvedValueOnce(detail())
      .mockResolvedValueOnce(
        detail({ status: 'closed', status_display: '已关闭', allowed_actions: [] }),
      )
    mocks.createMockPayment.mockRejectedValue(
      new ApiRequestError({
        code: 'ORDER_EXPIRED',
        message: '订单已超过支付时限并被关闭，请重新下单',
      }),
    )
    const { wrapper } = await mountView()

    await buttonByText(wrapper, '模拟支付成功')?.trigger('click')
    await vi.advanceTimersByTimeAsync(0)

    expect(wrapper.get('[role="alert"]').text()).toContain('已超过支付时限')
    expect(mocks.fetchOrder).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('已关闭')
    expect(buttonByText(wrapper, '模拟支付成功')?.attributes('disabled')).toBeDefined()
  })

  it('[UNIT-FE-73][I05-T04] 非待支付订单不给支付按钮，提示当前状态', async () => {
    mocks.fetchOrder.mockResolvedValue(
      detail({ status: 'paid', status_display: '已支付', allowed_actions: [] }),
    )
    const { wrapper } = await mountView()

    expect(wrapper.text()).toContain('当前状态为「已支付」')
    expect(buttonByText(wrapper, '模拟支付成功')?.attributes('disabled')).toBeDefined()
  })

  it('[UNIT-FE-74][I05-T04] 他人订单显示「订单不存在」，不渲染金额', async () => {
    mocks.fetchOrder.mockRejectedValue(
      new ApiRequestError({ code: 'ORDER_NOT_FOUND', message: '订单不存在' }),
    )
    const { wrapper } = await mountView()

    expect(wrapper.text()).toContain('订单不存在，或不属于当前账号')
    expect(wrapper.text()).not.toContain('¥60.00')
  })
})
