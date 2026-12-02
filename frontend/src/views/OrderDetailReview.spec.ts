import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import { ApiRequestError } from '@/api/http'
import type { OrderDetail, OrderItemSnapshot } from '@/api/types'

const mocks = vi.hoisted(() => ({
  fetchOrder: vi.fn(),
  cancelOrder: vi.fn(),
  shipOrder: vi.fn(),
  confirmReceipt: vi.fn(),
  submitReview: vi.fn(),
}))

vi.mock('@/api/orders', () => ({
  fetchOrder: mocks.fetchOrder,
  cancelOrder: mocks.cancelOrder,
  shipOrder: mocks.shipOrder,
  confirmReceipt: mocks.confirmReceipt,
}))

vi.mock('@/api/reviews', () => ({ submitReview: mocks.submitReview }))

import OrderDetailView from '@/views/OrderDetailView.vue'

/**
 * 订单详情里的评价区（I08-T03）。
 *
 * 入口与状态都只看服务端字段：`items[].can_review` 决定表单出现与否，
 * `items[].review` 决定显示哪种状态；页面不按 `order.status` 自己猜。
 */
const ORDER_NO = '20261201000000ABC123'

function item(overrides: Partial<OrderItemSnapshot> = {}): OrderItemSnapshot {
  return {
    id: 1,
    sku_id: 'sku-1',
    product_title: '已完成商品',
    sku_code: 'DONE-SKU-1',
    attributes: { 颜色: '黑色' },
    unit_price: '30.00',
    quantity: 1,
    line_amount: '30.00',
    review: null,
    can_review: true,
    ...overrides,
  }
}

function detail(overrides: Partial<OrderDetail> = {}): OrderDetail {
  return {
    id: '1',
    order_no: ORDER_NO,
    status: 'completed',
    status_display: '已完成',
    subtotal: '30.00',
    discount_amount: '0.00',
    shipping_amount: '0.00',
    payable_amount: '30.00',
    address: null,
    items: [item()],
    created_at: '2026-12-01T10:00:00Z',
    expires_at: null,
    paid_at: '2026-12-01T10:01:00Z',
    shipped_at: '2026-12-01T11:00:00Z',
    completed_at: '2026-12-01T12:00:00Z',
    cancelled_at: null,
    closed_at: null,
    cancel_reason: '',
    allowed_actions: [],
    replayed: false,
    stock_released: false,
    events: [],
    ...overrides,
  }
}

async function mountView() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/orders/:orderNo', name: 'order-detail', component: { template: '<div />' } },
      { path: '/orders', name: 'orders', component: { template: '<div />' } },
      { path: '/payments', name: 'payments', component: { template: '<div />' } },
      { path: '/products', name: 'products', component: { template: '<div />' } },
    ],
  })
  await router.push({ name: 'order-detail', params: { orderNo: ORDER_NO } })
  await router.isReady()
  const wrapper = mount(OrderDetailView, {
    props: { orderNo: ORDER_NO },
    global: { plugins: [router] },
  })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  mocks.fetchOrder.mockReset().mockResolvedValue(detail())
  mocks.submitReview.mockReset()
})

describe('OrderDetailView 评价区', () => {
  it('[UNIT-FE-112][I08-T03] 已完成订单出现评价入口，提交成功后提示并刷新订单', async () => {
    mocks.submitReview.mockResolvedValue({ id: '9', status: 'pending', rating: 5 })
    mocks.fetchOrder
      .mockResolvedValueOnce(detail())
      .mockResolvedValueOnce(
        detail({
          items: [
            item({
              can_review: false,
              review: {
                id: '9',
                status: 'pending',
                status_display: '待审核',
                rating: 5,
                content: '很好用',
                reject_reason: '',
                created_at: '2026-12-01T12:05:00Z',
                reviewed_at: null,
              },
            }),
          ],
        }),
      )

    const wrapper = await mountView()
    expect(wrapper.find('[data-test="order-reviews"]').exists()).toBe(true)

    await wrapper.get('button[aria-label="5 星"]').trigger('click')
    await wrapper.get('form.review-form').trigger('submit')
    await flushPromises()

    expect(mocks.submitReview).toHaveBeenCalledWith(ORDER_NO, 1, { rating: 5, content: '' })
    expect(wrapper.get('[role="status"]').text()).toContain('评价已提交')
    // 刷新后入口收起，改显示「待审核」——同一订单项不允许第二次提交。
    expect(wrapper.get('[data-test="review-status"]').text()).toBe('待审核')
    expect(wrapper.find('form.review-form').exists()).toBe(false)
  })

  it('[UNIT-FE-113][I08-T03] 未完成或已评价的订单不出现评价区', async () => {
    mocks.fetchOrder.mockResolvedValue(
      detail({
        status: 'shipped',
        status_display: '已发货',
        items: [item({ can_review: false })],
        allowed_actions: ['confirm_receipt'],
      }),
    )

    const wrapper = await mountView()

    expect(wrapper.find('[data-test="order-reviews"]').exists()).toBe(false)
  })

  it('[UNIT-FE-113][I08-T03] 提交被拒时显示服务端原因，不弹出成功提示', async () => {
    mocks.submitReview.mockRejectedValue(
      new ApiRequestError({ code: 'REVIEW_ALREADY_EXISTS', message: '该订单项已评价' }),
    )

    const wrapper = await mountView()
    await wrapper.get('button[aria-label="4 星"]').trigger('click')
    await wrapper.get('form.review-form').trigger('submit')
    await flushPromises()

    expect(wrapper.get('[role="alert"]').text()).toContain('该订单项已评价')
    expect(wrapper.find('[role="status"]').exists()).toBe(false)
    expect(mocks.fetchOrder).toHaveBeenCalledTimes(1)
  })
})
