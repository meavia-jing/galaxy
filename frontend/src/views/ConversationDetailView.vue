<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'

import {
  closeConversation,
  fetchConversation,
  markConversationRead,
  sendConversationMessage,
} from '@/api/conversations'
import type { ConversationSummary } from '@/api/conversationTypes'
import { ApiRequestError } from '@/api/http'
import ConversationComposer from '@/components/ConversationComposer.vue'
import ConversationMessageList from '@/components/ConversationMessageList.vue'
import { mergeMessages, useMessagePolling } from '@/composables/useMessagePolling'
import { formatDateTime } from '@/utils/datetime'

/** 会话详情：轮询收消息、已读、发送、关闭（I09-T04）。 */

const props = defineProps<{ id: string }>()

const conversation = ref<ConversationSummary | null>(null)
const loading = ref(true)
const fatal = ref('')
const actionError = ref('')
const notice = ref('')
const draft = ref('')
const sending = ref(false)
const closing = ref(false)
const lastReadId = ref(0)

const conversationId = computed(() => props.id)
const {
  messages,
  error: pollError,
  polling: pollInFlight,
  start: startPolling,
  retryNow: retryPolling,
} = useMessagePolling(conversationId)

const isClosed = computed(() => conversation.value?.status === 'closed')
const isAdmin = computed(() => conversation.value?.viewer_role === 'admin')
const canSend = computed(() => !isClosed.value && !isAdmin.value)
const statusText = computed(() => conversation.value?.status_display ?? '')
const agentText = computed(() => conversation.value?.assigned_agent || '尚未分配客服')

function describe(err: unknown, fallback: string): string {
  if (err instanceof ApiRequestError) return err.message || fallback
  if (err instanceof Error && err.message) return err.message
  return fallback
}

async function loadConversation(): Promise<void> {
  loading.value = true
  fatal.value = ''
  try {
    conversation.value = await fetchConversation(props.id)
  } catch (err) {
    fatal.value = describe(err, '会话加载失败，请稍后重试')
  } finally {
    loading.value = false
  }
}

/** 把本人游标推进到最新一条；失败不打断阅读，下一次消息到达会再试。 */
async function syncRead(): Promise<void> {
  const list = messages.value
  if (!list.length || !conversation.value) return
  if (isAdmin.value || isClosed.value) return
  const latest = Number.parseInt(list[list.length - 1].id, 10)
  if (!Number.isFinite(latest) || latest <= lastReadId.value) return
  try {
    const result = await markConversationRead(props.id, latest)
    lastReadId.value = latest
    if (conversation.value) conversation.value.unread_count = result.unread_count
  } catch {
    // 只读管理员 / 已关闭：服务端会拒绝，这里静默，避免打断阅读。
  }
}

watch(
  () => messages.value.length,
  () => void syncRead(),
)

/** 发送失败不自动重发：草稿留在输入框，用户自己决定。 */
async function send(text: string): Promise<void> {
  if (!canSend.value || sending.value) return
  sending.value = true
  actionError.value = ''
  notice.value = ''
  try {
    const sent = await sendConversationMessage(props.id, text, newClientMessageId())
    messages.value = mergeMessages(messages.value, [sent])
    // 不推进 after_id：并发消息可能排在它前面，交给下一轮轮询按 id 去重补齐。
    lastReadId.value = Math.max(lastReadId.value, Number.parseInt(sent.id, 10) || 0)
    draft.value = ''
  } catch (err) {
    actionError.value = `发送失败，草稿已保留：${describe(err, '请检查网络后重试')}`
  } finally {
    sending.value = false
  }
}

/** 客户端消息 ID：同一草稿重试时复用，服务端按它去重。 */
function newClientMessageId(): string {
  const cryptoApi = globalThis.crypto
  if (cryptoApi && typeof cryptoApi.randomUUID === 'function') {
    return cryptoApi.randomUUID()
  }
  return `cmid-${Date.now()}-${Math.random().toString(16).slice(2)}`
}

async function close(): Promise<void> {
  if (closing.value || isClosed.value) return
  closing.value = true
  actionError.value = ''
  notice.value = ''
  try {
    const result = await closeConversation(props.id)
    conversation.value = { ...(conversation.value as ConversationSummary), ...result }
    notice.value = result.changed ? '会话已关闭。' : '会话此前已关闭。'
  } catch (err) {
    actionError.value = describe(err, '关闭会话失败，请稍后重试')
  } finally {
    closing.value = false
  }
}

onMounted(async () => {
  await loadConversation()
  if (fatal.value) return
  startPolling()
})
</script>

<template>
  <div class="container conv-detail">
    <RouterLink class="section__hint" :to="{ name: 'conversations' }">← 返回会话列表</RouterLink>

    <div v-if="loading" class="panel skeleton" style="height: 220px; margin-top: 14px" />

    <div v-else-if="fatal" class="empty">
      <p style="margin: 0 0 12px">{{ fatal }}</p>
      <RouterLink class="btn btn--ghost" :to="{ name: 'conversations' }">回到会话列表</RouterLink>
    </div>

    <template v-else-if="conversation">
      <div class="section__head conv-head">
        <h2 class="section__title">订单 {{ conversation.order.order_no }}</h2>
        <span class="conv-tag" :class="`conv-tag--${conversation.status}`">{{ statusText }}</span>
        <span class="section__hint">客服：{{ agentText }}</span>
        <button
          v-if="!isClosed && !isAdmin"
          class="btn btn--ghost conv-head__close"
          type="button"
          :disabled="closing"
          data-test="close-button"
          @click="close"
        >
          {{ closing ? '关闭中…' : '结束会话' }}
        </button>
      </div>

      <p class="section__hint conv-order-meta">
        下单时间 {{ formatDateTime(conversation.order.created_at) }} ·
        应付 ¥{{ conversation.order.payable_amount }} ·
        会话创建 {{ formatDateTime(conversation.created_at) }}
      </p>

      <p v-if="isAdmin" class="notice" role="status">
        管理员为只读身份：可以查看会话排查问题，但不能回复或关闭。
      </p>

      <p v-if="notice" class="notice" role="status">{{ notice }}</p>
      <p v-if="actionError" class="error-text" role="alert">{{ actionError }}</p>

      <p v-if="pollError" class="notice" role="alert" data-test="poll-error">
        消息同步失败：{{ pollError }}，正在按退避重试。
        <button class="btn btn--ghost" type="button" @click="retryPolling()">立即重试</button>
      </p>

      <ConversationMessageList
        :messages="messages"
        :loading="pollInFlight && messages.length === 0"
        :empty-hint="isClosed ? '会话已关闭，消息记录保留在这里。' : undefined"
      />

      <ConversationComposer
        v-if="canSend"
        v-model="draft"
        :sending="sending"
        :disabled="!canSend"
        @send="send"
      />
      <p v-else-if="isClosed" class="empty conv-closed">
        会话已结束，不能再发送消息；需要继续咨询可对同一订单重新发起会话。
      </p>
    </template>
  </div>
</template>

<style scoped>
.conv-detail {
  padding-top: 18px;
  display: grid;
  gap: 10px;
}

.conv-head {
  margin: 0;
  flex-wrap: wrap;
}

.conv-head__close {
  margin-left: auto;
}

.conv-order-meta {
  margin: 0;
}

.conv-tag {
  font-size: 12.5px;
  padding: 2px 10px;
  border-radius: 999px;
  background: #eef2ff;
  color: var(--brand);
}

.conv-tag--active {
  background: #ecfdf5;
  color: #047857;
}

.conv-tag--closed {
  background: #f3f4f6;
  color: var(--muted);
}

.conv-closed {
  padding: 18px;
}
</style>
