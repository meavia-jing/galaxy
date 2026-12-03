<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'

import type { ConversationMessage } from '@/api/conversationTypes'
import { formatDateTime } from '@/utils/datetime'

/**
 * 消息列表（I09-T04）。
 *
 * 正文一律 `{{ }}` 文本插值：后端按纯文本存储，这里也绝不用 `v-html`，
 * 用户输入 `<script>` 会原样显示成文字。
 */
const props = defineProps<{
  messages: ConversationMessage[]
  loading?: boolean
  emptyHint?: string
}>()

const scroller = ref<HTMLElement | null>(null)

/** 新消息到达后滚到底部；只在长度变化时触发，轮询返回空增量不动滚动位置。 */
async function scrollToBottom(): Promise<void> {
  await nextTick()
  const el = scroller.value
  if (el) el.scrollTop = el.scrollHeight
}

watch(
  () => props.messages.length,
  () => void scrollToBottom(),
  { flush: 'post' },
)
</script>

<template>
  <div ref="scroller" class="msg-list" data-test="message-list">
    <p v-if="loading && messages.length === 0" class="msg-empty">正在加载消息…</p>
    <p v-else-if="messages.length === 0" class="msg-empty">
      {{ emptyHint || '还没有消息，先说明一下你的问题吧。' }}
    </p>
    <div
      v-for="row in messages"
      :key="row.id"
      class="msg"
      :class="row.is_mine ? 'msg--mine' : 'msg--other'"
      data-test="message-row"
    >
      <div class="msg__meta">
        <span>{{ row.sender_display || row.sender_role }}</span>
        <span>{{ formatDateTime(row.created_at) }}</span>
      </div>
      <p class="msg__body" data-test="message-body">{{ row.body }}</p>
    </div>
  </div>
</template>

<style scoped>
.msg-list {
  height: min(56vh, 460px);
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 14px;
  background: #fafafa;
  border: 1px solid var(--line);
  border-radius: 14px;
}

.msg-empty {
  margin: auto;
  color: var(--muted);
  font-size: 13px;
  text-align: center;
}

.msg {
  max-width: 82%;
  padding: 8px 12px;
  border-radius: 14px;
  background: #fff;
  border: 1px solid var(--line);
}

.msg--mine {
  align-self: flex-end;
  background: #eef2ff;
  border-color: #dbe3ff;
}

.msg--other {
  align-self: flex-start;
}

.msg__meta {
  display: flex;
  gap: 8px;
  justify-content: space-between;
  font-size: 11.5px;
  color: var(--muted);
  margin-bottom: 4px;
}

.msg__body {
  margin: 0;
  font-size: 14px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-word;
}
</style>
