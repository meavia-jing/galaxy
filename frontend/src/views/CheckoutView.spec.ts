import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiRequestError } from '@/api/http'
import type { Address, Order, Quote, QuoteLine } from '@/api/types'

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

import { createMemoryHistory, createRouter } from 'vue-router'

import CheckoutView from '@/views/CheckoutView.vue'

const stubs = { RouterLink: { template: '<a><slot /></a>' } }

function address(overrides: Partial<Address> = {}): Address {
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
    ...overrides,
  }
}

function line(overrides: Partial<QuoteLine> = {}): QuoteLine {
  return {
    sku_id: 'sku-1',
    product_id: 'p-1',
    product_title: '云集蓝牙耳机',
    sku_code: 'EAR-BLACK',
    attributes: { 颜色: '黑色' },
    unit_price: '99.00',
    quantity: 2,
    line_amount: '198.00',
    available: true,
    unavailable_reason: '',
    ...overrides,
  }
}

function quote(overrides: Partial<Quote> = {}): Quote {
  const items = overrides.items ?? [line()]
  return {
    items,
    item_count: items.reduce((sum, row) => sum + row.quantity, 0),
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
  const wrapper = mount(CheckoutView, {
    global: { plugins: [router], stubs },
  })
  await flushPromises()
  return { wrapper, router }
}

/** 兼容既有用例：只要 wrapper。 */
async function mountOnly() {
  const { wrapper } = await mountView()
  return wrapper
}

function priceChanged() {
  return new ApiRequestError({
    code: 'PRICE_CHANGED',
    message: '商品价格或可售状态已变化，请确认最新金额后再提交',
    fields: { expected_total: '198.00', subtotal: '218.00', payable_amount: '218.00' },
  })
}

beforeEach(() => {
  mocks.fetchAddresses.mockReset().mockResolvedValue([address()])
  mocks.fetchQuote.mockReset().mockResolvedValue(quote())
  mocks.createOrder.mockReset()
  mocks.newIdempotencyKey.mockReset().mockReturnValue('key-1')
})

describe('CheckoutView', () => {
  it('[UNIT-FE-46][I04-T02] 金额全部取服务端报价，前端不做加减', async () => {
    // 行金额之和 198.00，但服务端小计故意给 168.00：页面必须显示服务端的值。
    mocks.fetchQuote.mockResolvedValue(
      quote({ subtotal: '168.00', shipping_amount: '12.00', payable_amount: '180.00' }),
    )
    const wrapper = await mountOnly()

    const summary = wrapper.get('.sum').text()
    expect(summary).toContain('¥168.00')
    expect(summary).toContain('¥12.00')
    expect(summary).toContain('¥180.00')
    // 行金额 198.00 是服务端给的单价×数量，汇总区不能出现「前端加总」的 198.00。
    expect(summary).not.toContain('¥198.00')
  })

  it('[UNIT-FE-47][I04-T02] 首次加载默认选中默认地址，并按该地址询价', async () => {
    mocks.fetchAddresses.mockResolvedValue([
      address({ id: 'a-2', is_default: false, recipient: '李四' }),
      address({ id: 'a-3', is_default: true, recipient: '王五' }),
    ])
    const wrapper = await mountOnly()

    expect(mocks.fetchQuote).toHaveBeenCalledWith({
      address_id: 'a-3',
      expected_total: null,
      coupon_id: null,
    })
    const checked = wrapper.get('input[type="radio"]:checked')
    expect((checked.element as HTMLInputElement).value).toBe('a-3')
    expect(wrapper.text()).toContain('王五')
  })

  it('[UNIT-FE-48][I04-T02] 切换地址后按新地址重新询价', async () => {
    mocks.fetchAddresses.mockResolvedValue([
      address({ id: 'a-1', is_default: true }),
      address({ id: 'a-2', is_default: false, recipient: '李四' }),
    ])
    const wrapper = await mountOnly()

    await wrapper.findAll('input[type="radio"]')[1].trigger('change')
    await flushPromises()

    expect(mocks.fetchQuote).toHaveBeenLastCalledWith({
      address_id: 'a-2',
      expected_total: null,
      coupon_id: null,
    })
  })

  it('[UNIT-FE-49][I04-T02] 409 PRICE_CHANGED 展示新旧金额，确认后恢复', async () => {
    mocks.fetchQuote
      .mockResolvedValueOnce(quote())
      .mockRejectedValueOnce(priceChanged())
      .mockResolvedValueOnce(quote({ subtotal: '218.00', payable_amount: '218.00' }))

    const wrapper = await mountOnly()
    await wrapper.findAll('button').find((btn) => btn.text() === '刷新价格')?.trigger('click')
    await flushPromises()

    const alert = wrapper.get('[role="alert"]')
    expect(alert.text()).toContain('¥198.00')
    expect(alert.text()).toContain('¥218.00')
    // 服务端最新金额已经拉到页面上，用户看到的不是旧价。
    expect(wrapper.text()).toContain('¥218.00')

    await wrapper.findAll('button').find((btn) => btn.text() === '我已确认新金额')?.trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  })

  it('[UNIT-FE-50][I04-T02] 不可提交时列出服务端给的阻塞原因', async () => {
    mocks.fetchQuote.mockResolvedValue(
      quote({
        can_submit: false,
        blocking_reasons: ['「云集蓝牙耳机」库存仅剩 1 件', '请选择收货地址'],
      }),
    )
    const wrapper = await mountOnly()

    expect(wrapper.get('.notice--warn').text()).toContain('库存仅剩 1 件')
    expect(wrapper.get('.notice--warn').text()).toContain('请选择收货地址')
  })

  it('[UNIT-FE-51][I04-T02] 没有地址时给出添加入口而不是空白页', async () => {
    mocks.fetchAddresses.mockResolvedValue([])
    const wrapper = await mountOnly()

    expect(wrapper.text()).toContain('还没有收货地址')
    expect(wrapper.find('input[type="radio"]').exists()).toBe(false)
    // 仍会询价（address_id 为空），由服务端决定 can_submit。
    expect(mocks.fetchQuote).toHaveBeenCalledWith({
      address_id: null,
      expected_total: null,
      coupon_id: null,
    })
  })

  it('[UNIT-FE-52][I04-T05] 不可提交时提交按钮禁用，can_submit=true 才可点击', async () => {
    mocks.fetchQuote.mockResolvedValue(
      quote({ can_submit: false, blocking_reasons: ['请选择收货地址'] }),
    )
    const wrapper = await mountOnly()

    const submit = wrapper.findAll('button').find((btn) => btn.text() === '提交订单')
    expect(submit?.attributes('disabled')).toBeDefined()
  })

  it('[UNIT-FE-53][I04-T02] 报价失败展示错误并可重试', async () => {
    mocks.fetchAddresses.mockResolvedValue([address()])
    mocks.fetchQuote
      .mockRejectedValueOnce(new ApiRequestError({ code: 'NETWORK_ERROR', message: '报价服务不可用' }))
      .mockResolvedValueOnce(quote())

    const wrapper = await mountOnly()
    expect(wrapper.get('.empty').text()).toContain('报价服务不可用')

    await wrapper.findAll('button').find((btn) => btn.text() === '重新加载')?.trigger('click')
    await flushPromises()
    expect(wrapper.findAll('.quote-line')).toHaveLength(1)
  })

  it('[UNIT-FE-54][I04-T05] 提交订单带幂等键与服务端金额，成功后跳转订单详情', async () => {
    mocks.createOrder.mockResolvedValue(order())

    const { wrapper, router } = await mountView()
    await wrapper.findAll('button').find((btn) => btn.text() === '提交订单')?.trigger('click')
    await flushPromises()

    // 只传地址与「预期的应付金额」，前端不传任何单价 / 小计。
    expect(mocks.createOrder).toHaveBeenCalledWith(
      { address_id: 'a-1', expected_total: '198.00', coupon_id: null },
      'key-1',
    )
    expect(router.currentRoute.value.name).toBe('order-detail')
    expect(router.currentRoute.value.params.orderNo).toBe('20261201000000ABC123')
    expect(router.currentRoute.value.query.created).toBe('1')
  })

  it('[UNIT-FE-55][I04-T05] 提交瞬间涨价返回 409：展示新旧金额并要求重新确认', async () => {
    mocks.newIdempotencyKey.mockReturnValueOnce('key-1').mockReturnValueOnce('key-2')
    mocks.createOrder.mockRejectedValue(priceChanged())
    mocks.fetchQuote.mockResolvedValue(quote({ payable_amount: '218.00' }))

    const { wrapper, router } = await mountView()
    await wrapper.findAll('button').find((btn) => btn.text() === '提交订单')?.trigger('click')
    await flushPromises()

    const alert = wrapper.get('[role="alert"]')
    expect(alert.text()).toContain('¥198.00')
    expect(alert.text()).toContain('¥218.00')
    expect(router.currentRoute.value.name).not.toBe('order-detail')

    const submit = () =>
      wrapper.findAll('button').find((btn) => btn.text() === '提交订单')
    expect(submit()?.attributes('disabled')).toBeDefined()

    await wrapper.findAll('button').find((btn) => btn.text() === '我已确认新金额')?.trigger('click')
    await flushPromises()
    expect(submit()?.attributes('disabled')).toBeUndefined()
    // 确认的是新金额，属于新的结算意图，必须换幂等键而不是复用旧键。
    expect(mocks.newIdempotencyKey).toHaveBeenCalledTimes(2)
  })

  it('[UNIT-FE-56][I04-T05] 提交时商品不可售：提示原因并刷新报价', async () => {
    mocks.createOrder.mockRejectedValue(
      new ApiRequestError({ code: 'SKU_UNAVAILABLE', message: '「云集蓝牙耳机」库存仅剩 1 件' }),
    )

    const { wrapper } = await mountView()
    const quoteCalls = mocks.fetchQuote.mock.calls.length
    await wrapper.findAll('button').find((btn) => btn.text() === '提交订单')?.trigger('click')
    await flushPromises()

    expect(wrapper.get('[role="alert"]').text()).toContain('库存仅剩 1 件')
    // 可售状态变了，必须重新拿一次服务端报价，不能让用户对着旧库存再点一次。
    expect(mocks.fetchQuote.mock.calls.length).toBe(quoteCalls + 1)
  })

})
