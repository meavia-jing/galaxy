import { apiGet, apiPost } from '@/api/http'
import type { Order, OrderDetail, OrderSummary, PageResult } from '@/api/types'

/**
 * 订单查询与取消。列表与详情都只返回本人订单：
 * 换 order_no 也看不到别人的单，服务端会按 user 过滤并统一回 404。
 */

export interface OrderListQuery {
  status?: Order['status']
  page?: number
  page_size?: number
}

export function fetchOrders(query: OrderListQuery = {}): Promise<PageResult<OrderSummary>> {
  const params: Record<string, unknown> = {}
  if (query.status) params.status = query.status
  if (query.page) params.page = query.page
  if (query.page_size) params.page_size = query.page_size
  return apiGet<PageResult<OrderSummary>>('/orders/', params)
}

/** 详情里的商品与地址都是下单当时的快照，改商品不会回溯。 */
export function fetchOrder(orderNo: string): Promise<OrderDetail> {
  return apiGet<OrderDetail>(`/orders/${orderNo}/`)
}

/** 只有待支付订单能取消；重复取消返回同一订单且 stock_released=false。 */
export function cancelOrder(orderNo: string, reason = ''): Promise<Order> {
  return apiPost<Order>(`/orders/${orderNo}/cancel/`, { reason })
}

/** 运营模拟发货（`paid → shipped`）；普通用户调用会被服务端 403。 */
export function shipOrder(orderNo: string, note = ''): Promise<OrderDetail> {
  return apiPost<OrderDetail>(`/orders/${orderNo}/ship/`, { note })
}

/** 本人确认收货（`shipped → completed`）；他人订单与不存在同为 404。 */
export function confirmReceipt(orderNo: string): Promise<OrderDetail> {
  return apiPost<OrderDetail>(`/orders/${orderNo}/confirm-receipt/`, {})
}
