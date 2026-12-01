import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import { ApiRequestError } from '@/api/http'
import type { OrderDetail, OrderEvent } from '@/api/types'

const mocks = vi.hoisted(() => ({
  fetchOrder: vi.fn(),
  cancelOrder: vi.fn(),
}))

vi.mock('@/api/orders', () => ({
  fetchOrder: mocks.fetchOrder,
  cancelOrder: mocks.cancelOrder,
}))

import OrderDetailView from '@/views/OrderDetailView.vue'

const ORDER_NO = '20261201000000ABC123'

function event(overrides: Partial<OrderEvent> = {}): OrderEvent {
  return {
    id: 1,
    event_type: 'created',
    event_type_display: '创建订单',
    from_status: '',
    to_status: 'pending_payment',
    to_status_display: '待支付',
    source: 'user',
    source_display: '用户操作',
    created_at: '2026-12-01T10:00:00Z',
    ...overrides,
  }
}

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
    address: {
      id: 'a-1',
      recipient: '赵六',
      phone: '13800138003',
      province: '浙江省',
      city: '杭州市',
      district: '西湖区',
      detail: '文三路 18 号',
      full_address: '浙江省杭州市西湖区文三路 18 号',
    },
    items: [
      {
        id: 1,
        sku_id: 'sku-1',
        product_title: '列表商品',
        sku_code: 'LIST-SKU-1',
        attributes: { 颜色: '黑色' },
        unit_price: '30.00',
        quantity: 2,
        line_amount: '60.00',
      },
    ],
    created_at: '2026-12-01T10:00:00Z',
    expires_at: '2026-12-01T10:30:00Z',
    cancelled_at: null,
    closed_at: null,
    cancel_reason: '',
    replayed: false,
    stock_released: false,
    events: [event()],
    ...overrides,
  }
}

async function mountView(query: Record<string, string> = {}) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/products', name: 'products', component: { template: '<div />' } },
      { path: '/orders', name: 'orders', component: { template: '<div />' } },
      { path: '/orders/:orderNo', name: 'order-detail', component: { template: '<div />' } },
    ],
  })
  await router.push({ name: 'order-detail', params: { orderNo: ORDER_NO }, query })
  await router.isReady()
  const wrapper = mount(OrderDetailView, {
    props: { orderNo: ORDER_NO },
    global: { plugins: [router] },
  })
  await flushPromises()
  return wrapper
}

function buttonByText(wrapper: Awaited<ReturnType<typeof mountView>>, text: string) {
  return wrapper.findAll('button').find((btn) => btn.text() === text)
}

beforeEach(() => {
  mocks.fetchOrder.mockReset().mockResolvedValue(detail())
  mocks.cancelOrder.mockReset()
})

describe('OrderDetailView', () => {
  it('[UNIT-FE-57][I04-T05] 待支付页明确说明支付功能未开放，并展示快照金额', async () => {
    const wrapper = await mountView()

    const notice = wrapper.get('[role="note"]').text()
    expect(notice).toContain('支付功能未开放')
    expect(notice).toContain('不会产生任何扣款')
    expect(notice).toContain('自动关闭')

    // 金额与商品全部来自订单快照，不由前端重算
    expect(wrapper.get('.snapshot').text()).toContain('列表商品')
    expect(wrapper.get('.snapshot').text()).toContain('¥60.00')
    expect(wrapper.text()).toContain('赵六')
    expect(mocks.fetchOrder).toHaveBeenCalledWith(ORDER_NO)
  })

  it('[UNIT-FE-58][I04-T05] 下单成功跳转过来时提示已锁库存', async () => {
    const wrapper = await mountView({ created: '1' })

    expect(wrapper.text()).toContain('订单已创建，库存已为你锁定')
  })

  it('[UNIT-FE-59][I04-T05] 取消订单后展示已取消状态与释放库存提示', async () => {
    mocks.cancelOrder.mockResolvedValue(detail({ status: 'cancelled', status_display: '已取消' }))
    mocks.fetchOrder
      .mockResolvedValueOnce(detail())
      .mockResolvedValueOnce(
        detail({
          status: 'cancelled',
          status_display: '已取消',
          cancelled_at: '2026-12-01T10:05:00Z',
          cancel_reason: '用户在前台取消',
          events: [
            event(),
            event({
              id: 2,
              event_type: 'cancelled',
              event_type_display: '用户取消',
              from_status: 'pending_payment',
              to_status: 'cancelled',
              to_status_display: '已取消',
            }),
          ],
        }),
      )

    const wrapper = await mountView()
    await buttonByText(wrapper, '取消订单')?.trigger('click')
    await flushPromises()

    expect(mocks.cancelOrder).toHaveBeenCalledWith(ORDER_NO, '用户在前台取消')
    expect(wrapper.get('[role="status"]').text()).toContain('库存已释放')
    expect(wrapper.text()).toContain('已取消')
    expect(wrapper.text()).toContain('取消原因：用户在前台取消')
    expect(wrapper.text()).toContain('用户取消')
    // 取消后不再提供取消入口
    expect(buttonByText(wrapper, '取消订单')).toBeUndefined()
  })

  it('[UNIT-FE-60][I04-T05] 取消失败展示服务端原因，不误报成功', async () => {
    mocks.cancelOrder.mockRejectedValue(
      new ApiRequestError({ code: 'ORDER_NOT_CANCELLABLE', message: '订单已超时关闭，无法取消' }),
    )

    const wrapper = await mountView()
    await buttonByText(wrapper, '取消订单')?.trigger('click')
    await flushPromises()

    expect(wrapper.get('[role="alert"]').text()).toContain('订单已超时关闭')
    expect(wrapper.find('[role="status"]').exists()).toBe(false)
  })

  it('[UNIT-FE-61][I04-T05] 已关闭订单不显示取消按钮', async () => {
    mocks.fetchOrder.mockResolvedValue(
      detail({ status: 'closed', status_display: '已关闭', closed_at: '2026-12-01T10:31:00Z' }),
    )
    const wrapper = await mountView()

    expect(buttonByText(wrapper, '取消订单')).toBeUndefined()
    expect(wrapper.text()).toContain('返回订单列表')
  })

  it('[UNIT-FE-62][I04-T05] 他人或不存在的订单显示「订单不存在」而不是报错页', async () => {
    mocks.fetchOrder.mockRejectedValue(
      new ApiRequestError({ code: 'ORDER_NOT_FOUND', message: '订单不存在' }),
    )
    const wrapper = await mountView()

    expect(wrapper.text()).toContain('订单不存在，或不属于当前账号')
    expect(wrapper.find('.snapshot').exists()).toBe(false)
  })
})
