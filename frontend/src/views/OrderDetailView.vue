<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'

import { ApiRequestError } from '@/api/http'
import { cancelOrder, fetchOrder } from '@/api/orders'
import type { OrderDetail } from '@/api/types'
import OrderSnapshot from '@/components/OrderSnapshot.vue'
import { formatDateTime, remainingText } from '@/utils/datetime'

const props = defineProps<{ orderNo: string }>()
const route = useRoute()

const order = ref<OrderDetail | null>(null)
const loading = ref(true)
const loadError = ref('')
const notFound = ref(false)
const cancelling = ref(false)
const actionError = ref('')
const actionNotice = ref('')

const isOpen = computed(() => order.value?.status === 'pending_payment')
/** 下单成功时带过来的标记，用于区分「刚创建」与「从列表点进来」。 */
const justCreated = computed(() => route.query.created === '1')

function describe(err: unknown, fallback: string): string {
  if (err instanceof ApiRequestError) return err.message || fallback
  if (err instanceof Error && err.message) return err.message
  return fallback
}

async function load(): Promise<void> {
  loading.value = true
  loadError.value = ''
  notFound.value = false
  try {
    order.value = await fetchOrder(props.orderNo)
  } catch (err) {
    if (err instanceof ApiRequestError && err.code === 'ORDER_NOT_FOUND') {
      notFound.value = true
      return
    }
    loadError.value = describe(err, '订单加载失败，请稍后重试')
  } finally {
    loading.value = false
  }
}

async function cancel(): Promise<void> {
  if (!order.value) return
  cancelling.value = true
  actionError.value = ''
  actionNotice.value = ''
  try {
    order.value = {
      ...order.value,
      ...(await cancelOrder(order.value.order_no, '用户在前台取消')),
    }
    actionNotice.value = '订单已取消，占用的库存已释放'
    await load()
  } catch (err) {
    actionError.value = describe(err, '取消失败，请稍后重试')
  } finally {
    cancelling.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="container">
    <div class="section__head" style="margin-top: 26px">
      <h2 class="section__title">订单详情</h2>
      <span class="section__hint">订单号 {{ orderNo }}</span>
    </div>

    <div v-if="loading" class="panel skeleton" style="height: 220px" />

    <div v-else-if="notFound" class="empty">
      <p style="margin: 0 0 12px">订单不存在，或不属于当前账号。</p>
      <RouterLink class="btn btn--ghost" :to="{ name: 'orders' }">返回订单列表</RouterLink>
    </div>

    <div v-else-if="loadError" class="empty">
      <p style="margin: 0 0 12px">{{ loadError }}</p>
      <button class="btn btn--ghost" type="button" @click="load()">重新加载</button>
    </div>

    <template v-else-if="order">
      <p v-if="actionNotice" class="notice" role="status">{{ actionNotice }}</p>
      <p v-if="actionError" class="error-text" role="alert">{{ actionError }}</p>

      <section class="panel order-block">
        <div class="order-head">
          <div>
            <strong class="order-status">{{ order.status_display }}</strong>
            <div class="order-meta">下单时间 {{ formatDateTime(order.created_at) }}</div>
          </div>
          <span class="order-badge" :class="`order-badge--${order.status}`">
            {{ order.status_display }}
          </span>
        </div>

        <p v-if="justCreated && isOpen" class="notice" role="status">
          订单已创建，库存已为你锁定。
        </p>

        <p class="notice notice--info" role="note">
          <strong>支付功能未开放。</strong>
          本站在 I05 之前不接入任何真实支付渠道，此订单不会产生任何扣款；
          请在
          <template v-if="remainingText(order.expires_at)">
            {{ remainingText(order.expires_at) }}内
          </template>
          完成决策，超时未支付将自动关闭并释放库存。
        </p>

        <p class="order-meta">支付截止 {{ formatDateTime(order.expires_at) }}</p>

        <div v-if="isOpen" class="order-actions">
          <button class="btn btn--ghost" type="button" :disabled="cancelling" @click="cancel()">
            {{ cancelling ? '取消中…' : '取消订单' }}
          </button>
          <RouterLink class="btn btn--ghost" :to="{ name: 'products' }">继续逛逛</RouterLink>
        </div>
        <div v-else class="order-actions">
          <RouterLink class="btn btn--ghost" :to="{ name: 'orders' }">返回订单列表</RouterLink>
          <p v-if="order.cancel_reason" class="order-meta">取消原因：{{ order.cancel_reason }}</p>
        </div>
      </section>

      <OrderSnapshot
        :items="order.items"
        :subtotal="order.subtotal"
        :shipping-amount="order.shipping_amount"
        :discount-amount="order.discount_amount"
        :payable-amount="order.payable_amount"
      />

      <section v-if="order.address" class="panel order-block">
        <h3 class="order-title">收货地址快照</h3>
        <p class="order-meta">
          {{ order.address.recipient }} {{ order.address.phone }}<br />
          {{ order.address.province }}{{ order.address.city }}{{ order.address.district
          }}{{ order.address.detail }}
        </p>
      </section>

      <section v-if="order.events.length" class="panel order-block">
        <h3 class="order-title">状态日志</h3>
        <ul class="order-events">
          <li v-for="event in order.events" :key="event.id" class="order-event">
            <span class="order-event__time">{{ formatDateTime(event.created_at) }}</span>
            <span>{{ event.event_type_display }}</span>
            <span class="order-meta">
              {{ event.from_status ? `${event.to_status_display}` : event.to_status_display }} ·
              {{ event.source_display }}
            </span>
          </li>
        </ul>
      </section>
    </template>
  </div>
</template>

<style scoped>
.order-block {
  margin-top: 14px;
}

.order-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.order-status {
  font-size: 16px;
}

.order-badge {
  font-size: 12.5px;
  padding: 2px 10px;
  border-radius: 999px;
  background: #eef2ff;
  color: var(--brand);
}

.order-badge--cancelled,
.order-badge--closed {
  background: #f3f4f6;
  color: var(--muted);
}

.order-title {
  margin: 0 0 10px;
  font-size: 16px;
}

.order-meta {
  font-size: 12.5px;
  color: var(--muted);
  margin: 4px 0 0;
}

.order-actions {
  display: flex;
  gap: 10px;
  margin-top: 14px;
  flex-wrap: wrap;
  align-items: center;
}

.order-events {
  margin: 0;
  padding: 0;
  list-style: none;
  display: grid;
  gap: 8px;
  font-size: 13.5px;
}

.order-event {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  align-items: baseline;
}

.order-event__time {
  font-variant-numeric: tabular-nums;
  color: var(--muted);
}

.notice--info {
  border-left: 3px solid var(--brand);
}
</style>
