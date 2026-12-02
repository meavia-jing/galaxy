import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiRequestError } from '@/api/http'
import type { ItemReview, OrderItemSnapshot } from '@/api/types'

const mocks = vi.hoisted(() => ({ submitReview: vi.fn() }))

vi.mock('@/api/reviews', () => ({ submitReview: mocks.submitReview }))

import OrderItemReview from '@/components/OrderItemReview.vue'

const ORDER_NO = '20261201000000ABC123'

function item(overrides: Partial<OrderItemSnapshot> = {}): OrderItemSnapshot {
  return {
    id: 7,
    sku_id: 'sku-1',
    product_title: '评价商品',
    sku_code: 'REVIEW-SKU-1',
    attributes: { 颜色: '黑色' },
    unit_price: '30.00',
    quantity: 1,
    line_amount: '30.00',
    review: null,
    can_review: true,
    ...overrides,
  }
}

function review(overrides: Partial<ItemReview> = {}): ItemReview {
  return {
    id: '9',
    status: 'pending',
    status_display: '待审核',
    rating: 4,
    content: '还没审核',
    reject_reason: '',
    created_at: '2026-12-01T10:00:00Z',
    reviewed_at: null,
    ...overrides,
  }
}

function mountItem(overrides: Partial<OrderItemSnapshot> = {}) {
  return mount(OrderItemReview, { props: { orderNo: ORDER_NO, item: item(overrides) } })
}

beforeEach(() => {
  mocks.submitReview.mockReset()
})

describe('OrderItemReview', () => {
  it('[UNIT-FE-107][I08-T03] 可评价时给出星级与正文，未选星级不发请求', async () => {
    const wrapper = mountItem()

    expect(wrapper.find('form.review-form').exists()).toBe(true)
    expect(wrapper.findAll('button.review-star')).toHaveLength(5)

    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(mocks.submitReview).not.toHaveBeenCalled()
    expect(wrapper.get('[role="alert"]').text()).toContain('请选择 1 至 5 星')
  })

  it('[UNIT-FE-108][I08-T03] 选星并填正文后按订单项提交，成功后抛给父级刷新', async () => {
    const created = { ...review({ rating: 5, content: '很好用' }) }
    mocks.submitReview.mockResolvedValue(created)

    const wrapper = mountItem()
    await wrapper.get('button[aria-label="5 星"]').trigger('click')
    await wrapper.get('textarea').setValue('很好用')
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(mocks.submitReview).toHaveBeenCalledWith(ORDER_NO, 7, {
      rating: 5,
      content: '很好用',
    })
    expect(wrapper.emitted('submitted')?.[0]).toEqual([created])
  })

  it('[UNIT-FE-109][I08-T03] 服务端拒绝时展示原因且不误报成功', async () => {
    mocks.submitReview.mockRejectedValue(
      new ApiRequestError({ code: 'REVIEW_ALREADY_EXISTS', message: '该订单项已评价' }),
    )

    const wrapper = mountItem()
    await wrapper.get('button[aria-label="5 星"]').trigger('click')
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(wrapper.get('[role="alert"]').text()).toContain('该订单项已评价')
    expect(wrapper.emitted('submitted')).toBeUndefined()
  })

  it('[UNIT-FE-110][I08-T03] 已评价时只显示状态与理由，不再给第二个提交入口', () => {
    const wrapper = mountItem({
      can_review: false,
      review: review({
        status: 'rejected',
        status_display: '已拒绝',
        reject_reason: '含广告链接',
      }),
    })

    expect(wrapper.find('form.review-form').exists()).toBe(false)
    expect(wrapper.get('[data-test="review-status"]').text()).toBe('已拒绝')
    expect(wrapper.get('[data-test="review-reason"]').text()).toContain('含广告链接')
    expect(wrapper.text()).toContain('还没审核')
  })

  it('[UNIT-FE-111][I08-T03] 服务端说不可评价时不给表单，也不假装能提交', () => {
    const wrapper = mountItem({ can_review: false, review: null })

    expect(wrapper.find('form.review-form').exists()).toBe(false)
    expect(wrapper.findAll('button')).toHaveLength(0)
    expect(wrapper.text()).toContain('当前不可评价')
  })
})
