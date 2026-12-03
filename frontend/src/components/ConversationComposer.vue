<script setup lang="ts">
import { computed } from 'vue'

/**
 * 消息输入框（I09-T04）。
 *
 * 只接受纯文本：没有富文本编辑器、没有粘贴 HTML 的入口。
 * 发送中禁用按钮；失败由父组件保留草稿并提示，**不自动重发**。
 */
const props = withDefaults(
  defineProps<{
    modelValue: string
    sending?: boolean
    disabled?: boolean
    maxLength?: number
  }>(),
  { sending: false, disabled: false, maxLength: 2000 },
)

const emit = defineEmits<{
  'update:modelValue': [value: string]
  send: [text: string]
}>()

const text = computed({
  get: () => props.modelValue,
  set: (value: string) => emit('update:modelValue', value),
})

const trimmed = computed(() => props.modelValue.trim())
const overLimit = computed(() => props.modelValue.length > props.maxLength)
const canSend = computed(
  () => !props.disabled && !props.sending && trimmed.value.length > 0 && !overLimit.value,
)

function submit(): void {
  if (!canSend.value) return
  emit('send', trimmed.value)
}
</script>

<template>
  <form class="composer" @submit.prevent="submit">
    <label class="composer__label" for="conversation-composer">消息</label>
    <textarea
      id="conversation-composer"
      v-model="text"
      class="composer__input"
      rows="3"
      :maxlength="maxLength"
      :disabled="disabled || sending"
      placeholder="请输入内容（纯文本，最多 2000 字）"
      data-test="composer-input"
    />
    <div class="composer__foot">
      <span class="section__hint" data-test="composer-count">
        {{ modelValue.length }} / {{ maxLength }}
      </span>
      <span v-if="overLimit" class="error-text">内容超出长度上限</span>
      <button class="btn" type="submit" :disabled="!canSend" data-test="composer-send">
        {{ sending ? '发送中…' : '发送' }}
      </button>
    </div>
  </form>
</template>

<style scoped>
.composer {
  display: grid;
  gap: 8px;
  margin-top: 12px;
}

.composer__label {
  font-size: 12.5px;
  color: var(--muted);
}

.composer__input {
  width: 100%;
  resize: vertical;
  min-height: 76px;
  padding: 10px 12px;
  border-radius: 12px;
  border: 1px solid var(--line);
  font: inherit;
  color: inherit;
  background: #fff;
}

.composer__input:focus {
  outline: 2px solid #c7d2fe;
  outline-offset: 1px;
}

.composer__foot {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  justify-content: flex-end;
}
</style>
