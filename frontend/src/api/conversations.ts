import { apiGet, apiPost } from '@/api/http'
import type {
  ConversationClaimResult,
  ConversationCloseResult,
  ConversationMessagePage,
  ConversationMessageSendResult,
  ConversationReadResult,
  ConversationStatus,
  ConversationSummary,
} from '@/api/conversationTypes'
import type { PageResult } from '@/api/types'

/**
 * 客服会话接口（I09-T04）。
 *
 * 所有「我的」入口都不需要传用户 ID：服务端按登录身份过滤，
 * 换 URL 猜别人的会话只会得到 404，与不存在同码。
 */

export interface ConversationListQuery {
  page?: number
  page_size?: number
}

/** 本人会话列表：含已关闭，按最近活动倒序。 */
export function fetchConversations(
  query: ConversationListQuery = {},
): Promise<PageResult<ConversationSummary>> {
  const params: Record<string, unknown> = {}
  if (query.page && query.page > 1) params.page = query.page
  if (query.page_size) params.page_size = query.page_size
  return apiGet<PageResult<ConversationSummary>>(
    '/conversations/',
    Object.keys(params).length ? params : undefined,
  )
}

/** 针对本人订单发起会话；他人订单与不存在同为 404。 */
export function createConversation(orderNo: string): Promise<ConversationSummary> {
  return apiPost<ConversationSummary>('/conversations/', { order_no: orderNo })
}

/** 会话详情：成员可读，管理员只读。 */
export function fetchConversation(id: string): Promise<ConversationSummary> {
  return apiGet<ConversationSummary>(`/conversations/${id}/`)
}

export interface MessageListQuery {
  /** 只返回 `id` 大于该值的消息；缺省 0 表示从头拉。 */
  after_id?: number
  limit?: number
}

/** 按 `after_id` 增量拉取：轮询只拿新增部分，重复调用不会重复插入。 */
export function fetchConversationMessages(
  id: string,
  query: MessageListQuery = {},
): Promise<ConversationMessagePage> {
  const params: Record<string, unknown> = {}
  if (query.after_id) params.after_id = query.after_id
  if (query.limit) params.limit = query.limit
  return apiGet<ConversationMessagePage>(
    `/conversations/${id}/messages/`,
    Object.keys(params).length ? params : undefined,
  )
}

/**
 * 发送一条消息。`clientMessageId` 由调用方生成并在重试时复用，
 * 服务端按 `(conversation, sender, client_message_id)` 去重。
 */
export function sendConversationMessage(
  id: string,
  body: string,
  clientMessageId: string,
): Promise<ConversationMessageSendResult> {
  return apiPost<ConversationMessageSendResult>(`/conversations/${id}/messages/`, {
    client_message_id: clientMessageId,
    body,
  })
}

/** 推进本人已读游标；只前进不后退。 */
export function markConversationRead(
  id: string,
  messageId: string | number,
): Promise<ConversationReadResult> {
  return apiPost<ConversationReadResult>(`/conversations/${id}/read/`, {
    message_id: String(messageId),
  })
}

/** 关闭会话；重复关闭返回 200 且 `changed=false`。 */
export function closeConversation(id: string): Promise<ConversationCloseResult> {
  return apiPost<ConversationCloseResult>(`/conversations/${id}/close/`)
}

export interface SupportQueueQuery {
  status?: ConversationStatus
  page?: number
  page_size?: number
}

/** 客服工作台队列：`waiting` 是公共池，其余只返回自己领取的。 */
export function fetchSupportQueue(
  query: SupportQueueQuery = {},
): Promise<PageResult<ConversationSummary>> {
  const params: Record<string, unknown> = {}
  if (query.status) params.status = query.status
  if (query.page && query.page > 1) params.page = query.page
  if (query.page_size) params.page_size = query.page_size
  return apiGet<PageResult<ConversationSummary>>('/support/conversations/', params)
}

/** 客服领取待处理会话；并发只有一个成功，输的一方 409。 */
export function claimSupportConversation(id: string): Promise<ConversationClaimResult> {
  return apiPost<ConversationClaimResult>(`/support/conversations/${id}/claim/`)
}
