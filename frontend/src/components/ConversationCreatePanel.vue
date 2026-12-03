<script setup lang="ts">
import { onMounted, ref } from 'vue'

import { createConversation } from '@/api/conversations'
import { ApiRequestError } from '@/api/http'
import { fetchOrders } from '@/api/orders'
import type { OrderSummary } from '@/api/types'

/**
 * 发起会话面板（I09-T04）。
 *
 * 只做「选本人订单 → 创建」；创建成功或命中「已有未关闭会话」都把会话 ID
 * 上抛给父页面跳转，自身不碰路由，便于单独测试。
 */
const emit = defineEmits<{
  open: [conversationId: string]
}>()

const orders = ref<OrderSummary[]>([])
const ordersLoading = ref(false)
const selectedOrderNo = ref('')
const creating = ref(false)
const error = ref('')

function describe(err: unknown, fallback: string): string {
  if (err instanceof ApiRequestError) return err.message || fallback
  if (err instanceof Error && err.message) return err.message
  return fallback
}

async function loadOrders(): Promise<void> {
  ordersLoading.value = true
  try {
    const page = await fetchOrders({ page_size: 100 })
    orders.value = page.items
    if (!selectedOrderNo.value && page.items.length) {
      selectedOrderNo.value = page.items[0].order_no
    }
  } catch {
    // 订单拉不到不影响查看已有会话，只是发起入口暂时不可用。
    orders.value = []
  } finally {
    ordersLoading.value = false
  }
}

async function create(): Promise<void> {
  if (creating.value) return
  if (!selectedOrderNo.value) {
    error.value = '请先选择要咨询的订单'
    return
  }
  error.value = ''
  creating.value = true
  try {
    const created = await createConversation(selectedOrderNo.value)
    emit('open', created.id)
  } catch (err) {
    // 已有未关闭会话：服务端在 fields.conversation_id 带回既有会话，直接打开。
    if (err instanceof ApiRequestError && err.code === 'CONVERSATION_ALREADY_OPEN') {
      const existing = err.fields?.conversation_id
      if (existing) {
        emit('open', existing)
        return
      }
    }
    error.value = describe(err, '发起会话失败，请稍后重试')
  } finally {
    creating.value = false
  }
}

onMounted(loadOrders)
</script>

<template>
  <section class="panel conv-create">
    <h3 class="conv-create__title">发起新会话</h3>
    <p class="conv-create__hint">
      选择一笔本人订单；同一订单同时只保留一条未关闭会话。
    </p>
    <div class="conv-create__row">
      <select v-model="selectedOrderNo" class="conv-create__select" data-test="order-select">
        <option value="" disabled>{{ ordersLoading ? '订单加载中…' : '请选择订单' }}</option>
        <option v-for="order in orders" :key="order.id" :value="order.order_no">
          {{ order.order_no }} · {{ order.status_display }} · {{ order.titles.join('、') }}
        </option>
      </select>
      <button class="btn" type="button" :disabled="creating" data-test="create-button" @click="create">
        {{ creating ? '创建中…' : '发起会话' }}
      </button>
    </div>
    <p v-if="error" class="error-text" role="alert">{{ error }}</p>
  </section>
</template>

<style scoped>
.conv-create {
  margin-top: 14px;
  display: grid;
  /* 单列必须 minmax(0, 1fr)：默认 auto 列会按 <select> 里最长选项的
     max-content 撑开（单号 + 状态 + 商品名），390 px 下把整页撑出横向滚动。 */
  grid-template-columns: minmax(0, 1fr);
  gap: 8px;
}

.conv-create__title {
  margin: 0;
  font-size: 15px;
}

.conv-create__hint {
  margin: 0;
  font-size: 12.5px;
  color: var(--muted);
}

.conv-create__row {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
}

.conv-create__select {
  flex: 1 1 260px;
  min-width: 0;
  height: 36px;
  padding: 0 10px;
  border-radius: 10px;
  border: 1px solid var(--line);
  background: #fff;
  font: inherit;
}
</style>
