/**
 * 客服会话的类型定义（I09-T04），字段与 `support.serializers` 一一对齐。
 *
 * 消息正文是**纯文本**：这里不给任何富文本字段，组件一律用 `{{ }}` 插值，
 * 不允许 `v-html` / `innerHTML`（见 `docs/plans/I09.md` §3.1「正文口径」）。
 */

/** 会话状态机：`waiting → active → closed`，`closed` 为终态。 */
export type ConversationStatus = 'waiting' | 'active' | 'closed'

/** 当前登录者在该会话中的身份；`admin` 只读。 */
export type ConversationViewerRole = 'user' | 'agent' | 'admin'

/** 会话关联订单的脱敏摘要：没有地址、手机号与用户 ID。 */
export interface ConversationOrderSummary {
  order_no: string
  status: string
  status_display: string
  created_at: string
  payable_amount: string
}

/** 会话列表 / 详情 / 领取 / 关闭共用的行结构。 */
export interface ConversationSummary {
  id: string
  status: ConversationStatus
  status_display: string
  viewer_role: ConversationViewerRole
  order: ConversationOrderSummary
  assigned_agent: string | null
  unread_count: number
  last_message_at: string | null
  created_at: string
  claimed_at: string | null
  closed_at: string | null
}

/** `GET /conversations/<id>/messages/` 的一行。 */
export interface ConversationMessage {
  id: string
  conversation_id: string
  sender_role: string
  sender_display: string
  body: string
  is_mine: boolean
  created_at: string
}

/** 增量拉取信封：`next_after_id` 直接作为下一次轮询的 `after_id`。 */
export interface ConversationMessagePage {
  items: ConversationMessage[]
  next_after_id: string
  has_more: boolean
}

/** 发送结果：`deduplicated=true` 表示命中同一 `client_message_id` 的旧消息。 */
export interface ConversationMessageSendResult extends ConversationMessage {
  deduplicated: boolean
}

/** 已读游标推进结果：`changed=false` 表示重复标记同一条。 */
export interface ConversationReadResult {
  last_read_message_id: number
  unread_count: number
  changed: boolean
}

/** 领取结果：`changed=false` 表示同一客服重复领取。 */
export interface ConversationClaimResult extends ConversationSummary {
  changed: boolean
}

/** 关闭结果：`changed=false` 表示此前已关闭。 */
export interface ConversationCloseResult extends ConversationSummary {
  changed: boolean
}
