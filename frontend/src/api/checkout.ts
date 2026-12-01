import { apiPost } from '@/api/http'
import type { Order, OrderCreateRequest, Quote, QuoteRequest } from '@/api/types'

/**
 * 结算报价：金额一律以服务端返回为准。
 * 前端不算价、不传价（传了也会被服务端忽略），只负责展示与确认。
 */
export function fetchQuote(payload: QuoteRequest = {}): Promise<Quote> {
  return apiPost<Quote>('/checkout/quote/', payload)
}

/**
 * 创建订单：服务端锁库存、写快照、清购物车。
 *
 * 幂等键由调用方生成（同一份结算意图复用同一个键），
 * 这样双击、断网重试都不会产生第二张订单。
 */
export function createOrder(payload: OrderCreateRequest, idempotencyKey: string): Promise<Order> {
  return apiPost<Order>('/checkout/orders/', { ...payload, idempotency_key: idempotencyKey })
}

/** 生成一次性幂等键；不依赖 crypto.randomUUID，老浏览器也能用。 */
export function newIdempotencyKey(): string {
  const rand = Math.random().toString(36).slice(2, 10)
  return `${Date.now().toString(36)}-${rand}`
}
