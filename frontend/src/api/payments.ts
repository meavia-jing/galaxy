import { apiGet, apiPost } from '@/api/http'
import type { MockPaymentResult, PageResult, PaymentRecord } from '@/api/types'

/**
 * 模拟支付与交易记录。两件事共用一个前提：**不发生资金交易**。
 * 请求体只有 `result`（成功 / 失败 / 中止）与可选备注，没有金额、卡号或支付渠道字段；
 * 金额由服务端从订单应付金额抄写。
 */

export interface PaymentListQuery {
  order_no?: string
  page?: number
  page_size?: number
}

/** `GET /api/v1/payments/`：服务端只返回本人流水，他人流水不会出现在列表里。 */
export function fetchPayments(query: PaymentListQuery = {}): Promise<PageResult<PaymentRecord>> {
  const params: Record<string, unknown> = {}
  if (query.order_no) params.order_no = query.order_no
  if (query.page) params.page = query.page
  if (query.page_size) params.page_size = query.page_size
  return apiGet<PageResult<PaymentRecord>>('/payments/', params)
}

/**
 * `POST /api/v1/orders/<no>/mock-payments/`：发起一次模拟支付。
 *
 * 幂等键**必填**，且代表「一次尝试」：网络失败后的重试必须沿用同一个键，
 * 否则会多写一条流水；拿到响应（无论成功/失败/中止）后，下一次尝试换新键。
 */
export function createMockPayment(
  orderNo: string,
  result: MockPaymentResult,
  idempotencyKey: string,
  note = '',
): Promise<PaymentRecord> {
  return apiPost<PaymentRecord>(
    `/orders/${orderNo}/mock-payments/`,
    { result, note },
    { 'Idempotency-Key': idempotencyKey },
  )
}
