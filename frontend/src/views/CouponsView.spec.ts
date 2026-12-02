import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiRequestError } from '@/api/http'
import type { Coupon, CouponTemplate, PageResult } from '@/api/types'

const mocks = vi.hoisted(() => ({
  fetchCouponTemplates: vi.fn(),
  claimCoupon: vi.fn(),
  fetchMyCoupons: vi.fn(),
}))

vi.mock('@/api/coupons', () => ({
  fetchCouponTemplates: mocks.fetchCouponTemplates,
  claimCoupon: mocks.claimCoupon,
  fetchMyCoupons: mocks.fetchMyCoupons,
}))

import CouponsView from '@/views/CouponsView.vue'

const stubs = { RouterLink: { template: '<a><slot /></a>' } }

function template(overrides: Partial<CouponTemplate> = {}): CouponTemplate {
  return {
    id: 't-1',
    name: '满 100 减 10',
    description: '全场通用',
    discount_amount: '10.00',
    min_spend: '100.00',
    total_quantity: 100,
    issued_count: 3,
    remaining: 97,
    is_active: true,
    claim_start: null,
    claim_end: null,
    valid_days: 30,
    claimed: false,
    claimable: true,
    claim_block_reason: '',
    ...overrides,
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
    discount_preview: '0.00',
    ...overrides,
  }
}

function page(items: Coupon[]): PageResult<Coupon> {
  return { items, page: 1, page_size: 20, total: items.length }
}

async function mountView() {
  const wrapper = mount(CouponsView, { global: { stubs } })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  mocks.fetchCouponTemplates.mockReset().mockResolvedValue([template()])
  mocks.claimCoupon.mockReset()
  mocks.fetchMyCoupons.mockReset().mockResolvedValue(page([]))
})

describe('CouponsView', () => {
  it('[UNIT-FE-85][I06-T04] 领取按钮只由服务端 claimable 决定，已领/不可领展示原因', async () => {
    mocks.fetchCouponTemplates.mockResolvedValue([
      template(),
      template({ id: 't-2', claimed: true, claimable: false, claim_block_reason: '您已领取过这张优惠券' }),
      template({
        id: 't-3',
        claimable: false,
        claim_block_reason: '该优惠券尚未开始领取',
      }),
    ])
    const wrapper = await mountView()

    expect(wrapper.findAll('button').filter((btn) => btn.text() === '立即领取')).toHaveLength(1)
    expect(wrapper.text()).toContain('已领取')
    expect(wrapper.text()).toContain('该优惠券尚未开始领取')
  })

  it('[UNIT-FE-86][I06-T04] 领取成功后提示并刷新列表', async () => {
    mocks.claimCoupon.mockResolvedValue(coupon())
    const wrapper = await mountView()
    const calls = mocks.fetchCouponTemplates.mock.calls.length

    await wrapper.findAll('button').find((btn) => btn.text() === '立即领取')?.trigger('click')
    await flushPromises()

    expect(mocks.claimCoupon).toHaveBeenCalledWith('t-1')
    expect(wrapper.get('[role="status"]').text()).toContain('已领取「满 100 减 10」')
    expect(mocks.fetchCouponTemplates.mock.calls.length).toBe(calls + 1)
  })

  it('[UNIT-FE-87][I06-T04] 领取冲突展示服务端具体原因', async () => {
    mocks.claimCoupon.mockRejectedValue(
      new ApiRequestError({ code: 'COUPON_SOLD_OUT', message: '优惠券已领完' }),
    )
    const wrapper = await mountView()

    await wrapper.findAll('button').find((btn) => btn.text() === '立即领取')?.trigger('click')
    await flushPromises()

    expect(wrapper.get('[role="alert"]').text()).toContain('优惠券已领完')
  })

  it('[UNIT-FE-88][I06-T04] 我的优惠券只展示本人券，带状态、有效期与不可用原因', async () => {
    mocks.fetchMyCoupons.mockResolvedValue(
      page([
        coupon(),
        coupon({
          id: 'c-2',
          coupon_no: 'CPN20261201BBBB',
          status: 'expired',
          status_display: '已过期',
          usable: false,
          unusable_reason: '该券已过期',
        }),
      ]),
    )
    const wrapper = await mountView()

    expect(wrapper.text()).toContain('CPN20261201AAAA')
    expect(wrapper.text()).toContain('CPN20261201BBBB')
    expect(wrapper.text()).toContain('该券已过期')
    expect(wrapper.findAll('a').filter((link) => link.text() === '去使用')).toHaveLength(1)
  })

  it('[UNIT-FE-89][I06-T04] 列表加载失败展示错误并可重试', async () => {
    mocks.fetchCouponTemplates
      .mockRejectedValueOnce(new ApiRequestError({ code: 'NETWORK_ERROR', message: '服务不可用' }))
      .mockResolvedValueOnce([template()])
    const wrapper = await mountView()

    expect(wrapper.get('.empty').text()).toContain('服务不可用')
    await wrapper.findAll('button').find((btn) => btn.text() === '重新加载')?.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('满 100 减 10')
  })
})
