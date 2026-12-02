import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import { ApiRequestError } from '@/api/http'
import type { Address, Coupon, Order, Quote } from '@/api/types'
import CheckoutView from '@/views/CheckoutView.vue'

const mocks = vi.hoisted(() => ({
  fetchAddresses: vi.fn(),
  fetchQuote: vi.fn(),
  createOrder: vi.fn(),
  newIdempotencyKey: vi.fn(() => 'key-1'),
}))

vi.mock('@/api/addresses', () => ({ fetchAddresses: mocks.fetchAddresses }))
vi.mock('@/api/checkout', () => ({
  fetchQuote: mocks.fetchQuote,
  createOrder: mocks.createOrder,
  newIdempotencyKey: mocks.newIdempotencyKey,
}))

const stubs = { RouterLink: { template: '<a><slot /></a>' } }

function address(): Address {
  return {
    id: 'a-1',
    recipient: '张三',
    phone: '13800138000',
    province: '广东省',
    city: '深圳市',
    district: '南山区',
    detail: '科技园 1 号',
    is_default: true,
    created_at: '2026-11-30T10:00:00Z',
    updated_at: '2026-11-30T10:00:00Z',
  }
}

function coupon(overrides: Partial<Coupon> = {}): Coupon {
  return {
    id: 'c-1',
    coupon_no: 'CPN20261201AAAA',
    template_id: 't-1',
    template_name: '满 100 减 10',
    discount_amount: '10.00',
    min_spend: '100.00',
    status: 'unused',
    status_display: '未使用',
    valid_from: '2026-12-01T10:00:00Z',
    valid_until: '2027-01-01T10:00:00Z',
    usable: true,
    unusable_reason: '',
    discount_preview: '10.00',
    ...overrides,
  }
}

function quote(overrides: Partial<Quote> = {}): Quote {
  return {
    items: [],
    item_count: 0,
    subtotal: '198.00',
    discount_amount: '0.00',
    shipping_amount: '0.00',
    payable_amount: '198.00',
    address: null,
    can_submit: true,
    blocking_reasons: [],
    ...overrides,
  }
}

function order(overrides: Partial<Order> = {}): Order {
  return {
    id: '1',
    order_no: '20261201000000ABC123',
    status: 'pending_payment',
    status_display: '待支付',
    subtotal: '198.00',
    discount_amount: '0.00',
    shipping_amount: '0.00',
    payable_amount: '198.00',
    address: null,
    items: [],
    created_at: '2026-12-01T10:00:00Z',
    expires_at: '2026-12-01T10:30:00Z',
    paid_at: null,
    shipped_at: null,
    completed_at: null,
    cancelled_at: null,
    closed_at: null,
    cancel_reason: '',
    allowed_actions: ['pay', 'cancel'],
    replayed: false,
    stock_released: false,
    ...overrides,
  }
}

async function mountView() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', name: 'home', component: { template: '<div />' } },
      { path: '/cart', name: 'cart', component: { template: '<div />' } },
      { path: '/orders/:orderNo', name: 'order-detail', component: { template: '<div />' } },
    ],
  })
  await router.push('/')
  await router.isReady()
  const wrapper = mount(CheckoutView, { global: { plugins: [router], stubs } })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  mocks.fetchAddresses.mockReset().mockResolvedValue([address()])
  mocks.fetchQuote.mockReset().mockResolvedValue(quote())
  mocks.createOrder.mockReset()
  mocks.newIdempotencyKey.mockReset().mockReturnValue('key-1')
})

describe('CheckoutView 优惠券', () => {
  it('[UNIT-FE-82][I06-T04] 结算页展示券适用性与不可用原因，不可用券不可选', async () => {
    mocks.fetchQuote.mockResolvedValue(
      quote({
        coupon_options: [
          coupon(),
          coupon({ id: 'c-2', usable: false, unusable_reason: '该券已过期' }),
          coupon({
            id: 'c-3',
            usable: false,
            unusable_reason: '未达到使用门槛（满 300.00 元可用）',
          }),
        ],
      }),
    )
    const wrapper = await mountView()

    const radios = wrapper.findAll('input[name="checkout-coupon"]')
    // 第一项是「不使用优惠券」，其后三张券。
    expect(radios).toHaveLength(4)
    expect(radios[2].attributes('disabled')).toBeDefined()
    expect(radios[3].attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('该券已过期')
    expect(wrapper.text()).toContain('未达到使用门槛（满 300.00 元可用）')
  })

  it('[UNIT-FE-83][I06-T04] 选券后按 coupon_id 重新询价，金额与提交都带券', async () => {
    mocks.fetchQuote
      .mockResolvedValueOnce(quote({ coupon_options: [coupon()] }))
      .mockResolvedValueOnce(
        quote({
          coupon_options: [coupon()],
          coupon: coupon(),
          discount_amount: '10.00',
          payable_amount: '188.00',
        }),
      )
    mocks.createOrder.mockResolvedValue(order({ payable_amount: '188.00' }))

    const wrapper = await mountView()
    await wrapper.findAll('input[name="checkout-coupon"]')[1].trigger('change')
    await flushPromises()

    expect(mocks.fetchQuote).toHaveBeenLastCalledWith({
      address_id: 'a-1',
      expected_total: null,
      coupon_id: 'c-1',
    })
    // 优惠金额只来自服务端报价，页面显示 188.00 与实际应付一致。
    expect(wrapper.get('.sum').text()).toContain('¥188.00')
    expect(wrapper.text()).toContain('已选优惠券：满 100 减 10')

    await wrapper.findAll('button').find((btn) => btn.text() === '提交订单')?.trigger('click')
    await flushPromises()
    expect(mocks.createOrder).toHaveBeenCalledWith(
      { address_id: 'a-1', expected_total: '188.00', coupon_id: 'c-1' },
      'key-1',
    )
  })

  it('[UNIT-FE-84][I06-T04] 创建前券失效给出具体原因，撤券后按最新金额重算', async () => {
    mocks.fetchQuote
      .mockResolvedValueOnce(quote({ coupon_options: [coupon()] }))
      .mockResolvedValueOnce(quote({ coupon_options: [], payable_amount: '198.00' }))
    mocks.createOrder.mockRejectedValue(
      new ApiRequestError({ code: 'COUPON_EXPIRED', message: '该优惠券已过期' }),
    )

    const wrapper = await mountView()
    await wrapper.findAll('input[name="checkout-coupon"]')[1].trigger('change')
    await flushPromises()
    await wrapper.findAll('button').find((btn) => btn.text() === '提交订单')?.trigger('click')
    await flushPromises()

    expect(wrapper.get('[role="alert"]').text()).toContain('该优惠券已过期')
    // 券已失效，页面必须撤券并按无券价格重算，避免继续显示已经用不了的优惠。
    expect(mocks.fetchQuote).toHaveBeenLastCalledWith({
      address_id: 'a-1',
      expected_total: null,
      coupon_id: null,
    })
    // 服务端已无可用券，组件回到「没有可用优惠券」而不是残留一个选中的死券。
    expect(wrapper.text()).toContain('当前订单没有可用优惠券')
    expect(wrapper.find('input[name="checkout-coupon"]').exists()).toBe(false)
  })
})
