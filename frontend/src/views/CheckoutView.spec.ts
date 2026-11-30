import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiRequestError } from '@/api/http'
import type { Address, Quote, QuoteLine } from '@/api/types'

const mocks = vi.hoisted(() => ({
  fetchAddresses: vi.fn(),
  fetchQuote: vi.fn(),
}))

vi.mock('@/api/addresses', () => ({ fetchAddresses: mocks.fetchAddresses }))
vi.mock('@/api/checkout', () => ({ fetchQuote: mocks.fetchQuote }))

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

async function mountView() {
  const wrapper = mount(CheckoutView, { global: { stubs } })
  await flushPromises()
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
})

describe('CheckoutView', () => {
  it('[UNIT-FE-46][I04-T02] 金额全部取服务端报价，前端不做加减', async () => {
    // 行金额之和 198.00，但服务端小计故意给 168.00：页面必须显示服务端的值。
    mocks.fetchQuote.mockResolvedValue(
      quote({ subtotal: '168.00', shipping_amount: '12.00', payable_amount: '180.00' }),
    )
    const wrapper = await mountView()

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
    const wrapper = await mountView()

    expect(mocks.fetchQuote).toHaveBeenCalledWith({ address_id: 'a-3', expected_total: null })
    const checked = wrapper.get('input[type="radio"]:checked')
    expect((checked.element as HTMLInputElement).value).toBe('a-3')
    expect(wrapper.text()).toContain('王五')
  })

  it('[UNIT-FE-48][I04-T02] 切换地址后按新地址重新询价', async () => {
    mocks.fetchAddresses.mockResolvedValue([
      address({ id: 'a-1', is_default: true }),
      address({ id: 'a-2', is_default: false, recipient: '李四' }),
    ])
    const wrapper = await mountView()

    await wrapper.findAll('input[type="radio"]')[1].trigger('change')
    await flushPromises()

    expect(mocks.fetchQuote).toHaveBeenLastCalledWith({ address_id: 'a-2', expected_total: null })
  })

  it('[UNIT-FE-49][I04-T02] 409 PRICE_CHANGED 展示新旧金额，确认后恢复', async () => {
    mocks.fetchQuote
      .mockResolvedValueOnce(quote())
      .mockRejectedValueOnce(priceChanged())
      .mockResolvedValueOnce(quote({ subtotal: '218.00', payable_amount: '218.00' }))

    const wrapper = await mountView()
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
    const wrapper = await mountView()

    expect(wrapper.get('.notice--warn').text()).toContain('库存仅剩 1 件')
    expect(wrapper.get('.notice--warn').text()).toContain('请选择收货地址')
  })

  it('[UNIT-FE-51][I04-T02] 没有地址时给出添加入口而不是空白页', async () => {
    mocks.fetchAddresses.mockResolvedValue([])
    const wrapper = await mountView()

    expect(wrapper.text()).toContain('还没有收货地址')
    expect(wrapper.find('input[type="radio"]').exists()).toBe(false)
    // 仍会询价（address_id 为空），由服务端决定 can_submit。
    expect(mocks.fetchQuote).toHaveBeenCalledWith({ address_id: null, expected_total: null })
  })

  it('[UNIT-FE-52][I04-T02] 提交订单按钮在 I04-T03 前禁用并说明原因', async () => {
    const wrapper = await mountView()

    const submit = wrapper.findAll('button').find((btn) => btn.text() === '提交订单')
    expect(submit?.attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('I04-T03')
  })

  it('[UNIT-FE-53][I04-T02] 报价失败展示错误并可重试', async () => {
    mocks.fetchAddresses.mockResolvedValue([address()])
    mocks.fetchQuote
      .mockRejectedValueOnce(new ApiRequestError({ code: 'NETWORK_ERROR', message: '报价服务不可用' }))
      .mockResolvedValueOnce(quote())

    const wrapper = await mountView()
    expect(wrapper.get('.empty').text()).toContain('报价服务不可用')

    await wrapper.findAll('button').find((btn) => btn.text() === '重新加载')?.trigger('click')
    await flushPromises()
    expect(wrapper.findAll('.checkout-line')).toHaveLength(1)
  })
})
