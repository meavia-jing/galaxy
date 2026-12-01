<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { newIdempotencyKey } from '@/api/checkout'
import { ApiRequestError } from '@/api/http'
import { fetchOrder } from '@/api/orders'
import { createMockPayment } from '@/api/payments'
import { formatPrice } from '@/api/types'
import type { MockPaymentResult, OrderDetail } from '@/api/types'
import { formatDateTime } from '@/utils/datetime'

const props = defineProps<{ orderNo: string }>()
const router = useRouter()

const RESULTS: Array<{ value: MockPaymentResult; label: string }> = [
  { value: 'success', label: '模拟支付成功' },
  { value: 'failed', label: '模拟支付失败' },
  { value: 'cancelled', label: '中止支付' },
]

const order = ref<OrderDetail | null>(null)
const loading = ref(true)
const loadError = ref('')
const notFound = ref(false)
const submitting = ref<MockPaymentResult | ''>('')
const actionError = ref('')
const notice = ref('')
const now = ref(Date.now())

/** 一次尝试一个幂等键：网络失败后的重试沿用，拿到响应后换新键。 */
const attemptKey = ref(newIdempotencyKey())
let timer: ReturnType<typeof setInterval> | null = null

const remainingMs = computed(() => {
  const value = order.value?.expires_at
  if (!value) return 0
  const target = new Date(value).getTime()
  return Number.isNaN(target) ? 0 : Math.max(0, target - now.value)
})
/** 倒计时完全基于服务端 `expires_at`，不是本地「下单后 30 分钟」。 */
const expired = computed(() => !!order.value?.expires_at && remainingMs.value <= 0)
const countdown = computed(() => {
  const total = Math.ceil(remainingMs.value / 1000)
  const minutes = Math.floor(total / 60)
  const seconds = total % 60
  return `${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}`
})
const canPay = computed(
  () => !!order.value?.allowed_actions.includes('pay') && !expired.value && !submitting.value,
)
const notPayable = computed(() => !!order.value && order.value.status !== 'pending_payment')
const itemCount = computed(
  () => order.value?.items.reduce((sum, item) => sum + item.quantity, 0) ?? 0,
)

function describe(err: unknown, fallback: string): string {
  if (err instanceof ApiRequestError) return Object.values(err.fields)[0] || err.message || fallback
  if (err instanceof Error && err.message) return err.message
  return fallback
}

async function loadOrder(): Promise<void> {
  try {
    order.value = await fetchOrder(props.orderNo)
  } catch (err) {
    if (err instanceof ApiRequestError && err.code === 'ORDER_NOT_FOUND') {
      notFound.value = true
      return
    }
    loadError.value = describe(err, '订单加载失败，请稍后重试')
  }
}

onMounted(async () => {
  await loadOrder()
  loading.value = false
  timer = setInterval(() => {
    now.value = Date.now()
  }, 1000)
})

onBeforeUnmount(() => {
  if (timer) clearInterval(timer)
  timer = null
})

/** 409 说明服务端状态已变（已支付 / 已过期关闭），先刷新再展示原因。 */
function handleError(err: unknown): void {
  if (err instanceof ApiRequestError) {
    if (err.code === 'ORDER_NOT_FOUND') {
      notFound.value = true
      return
    }
    if (err.code === 'ORDER_EXPIRED' || err.code === 'ORDER_NOT_PAYABLE') {
      actionError.value = err.message || '订单当前状态不能发起模拟支付'
      void loadOrder()
      return
    }
    actionError.value = describe(err, '模拟支付失败，请稍后重试')
    return
  }
  actionError.value = describe(err, '模拟支付失败，请稍后重试')
}

async function pay(result: MockPaymentResult): Promise<void> {
  if (!canPay.value) return
  submitting.value = result
  actionError.value = ''
  notice.value = ''
  try {
    const attempt = await createMockPayment(props.orderNo, result, attemptKey.value)
    if (result === 'success') {
      await router.push({ name: 'order-detail', params: { orderNo: props.orderNo } })
      return
    }
    // 失败 / 中止：订单仍是待支付，但这是一次已完成的尝试，下一次换新键。
    notice.value = `已记录「${attempt.result_display}」，订单仍可继续支付。`
    attemptKey.value = newIdempotencyKey()
    await loadOrder()
  } catch (err) {
    handleError(err)
  } finally {
    submitting.value = ''
  }
}
</script>

<template>
  <div class="container">
    <div class="section__head" style="margin-top: 26px">
      <h2 class="section__title">模拟支付</h2>
      <span class="section__hint">订单号 {{ orderNo }}</span>
    </div>

    <div v-if="loading" class="panel skeleton" style="height: 220px" />

    <div v-else-if="notFound" class="empty">
      <p style="margin: 0 0 12px">订单不存在，或不属于当前账号。</p>
      <RouterLink class="btn btn--ghost" :to="{ name: 'orders' }">返回订单列表</RouterLink>
    </div>

    <div v-else-if="loadError" class="empty">
      <p style="margin: 0 0 12px">{{ loadError }}</p>
      <button class="btn btn--ghost" type="button" @click="loadOrder()">重新加载</button>
    </div>

    <template v-else-if="order">
      <p class="notice notice--mock" role="note">
        <strong>模拟支付，不发生资金交易。</strong>
        本站不接入任何真实支付渠道，不采集银行卡信息，也不会产生任何扣款；
        「成功 / 失败 / 中止」由你自行选择，仅用于演示订单状态流转。
      </p>

      <section class="panel pay-block">
        <div class="pay-head">
          <div>
            <span class="pay-label">应付金额（来自订单快照）</span>
            <div class="pay-amount">¥{{ formatPrice(order.payable_amount) }}</div>
          </div>
          <span class="order-badge" :class="`order-badge--${order.status}`">
            {{ order.status_display }}
          </span>
        </div>
        <dl class="pay-meta">
          <div><dt>商品件数</dt><dd>{{ itemCount }} 件</dd></div>
          <div><dt>支付截止</dt><dd>{{ formatDateTime(order.expires_at) }}</dd></div>
          <div><dt>剩余时间</dt><dd>{{ expired ? '已归零' : countdown }}</dd></div>
        </dl>
      </section>

      <section class="panel pay-block">
        <h3 class="pay-title">选择模拟结果</h3>
        <p v-if="expired" class="error-text" role="alert">
          订单已关闭：已超过支付时限，不能再发起模拟支付。库存会由系统释放。
        </p>
        <p v-else-if="notPayable" class="notice notice--info" role="status">
          订单当前状态为「{{ order.status_display }}」，不能发起模拟支付。
        </p>
        <p v-if="actionError" class="error-text" role="alert">{{ actionError }}</p>
        <p v-if="notice" class="notice" role="status">{{ notice }}</p>

        <div class="pay-actions">
          <button
            v-for="item in RESULTS"
            :key="item.value"
            class="btn"
            :class="item.value === 'success' ? '' : 'btn--ghost'"
            type="button"
            :disabled="!canPay"
            @click="pay(item.value)"
          >
            {{ submitting === item.value ? '处理中…' : item.label }}
          </button>
        </div>

        <p class="pay-hint">
          每次尝试带独立幂等键，网络异常重试不会多写流水；支付成功后订单转为「已支付」，
          不再提供取消入口，库存同时从「占用」转为「出库」。
        </p>
        <RouterLink
          class="btn btn--ghost"
          :to="{ name: 'order-detail', params: { orderNo } }"
        >
          返回订单详情
        </RouterLink>
      </section>
    </template>
  </div>
</template>

<style scoped>
.pay-block { margin-top: 14px; }
.notice--mock { border-left: 3px solid var(--brand); margin-top: 14px; }
.pay-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.pay-label { font-size: 13px; color: var(--muted); }
.pay-amount { font-size: 28px; font-weight: 700; font-variant-numeric: tabular-nums; margin-top: 4px; }
.pay-meta { margin: 14px 0 0; display: grid; gap: 6px; font-size: 13.5px; }
.pay-meta div { display: flex; justify-content: space-between; gap: 12px; }
.pay-meta dt { color: var(--muted); }
.pay-meta dd { margin: 0; font-variant-numeric: tabular-nums; }
.pay-title { margin: 0 0 10px; font-size: 16px; }
.pay-actions { display: flex; gap: 10px; margin-top: 14px; flex-wrap: wrap; }
.pay-hint { margin: 12px 0; font-size: 13px; color: var(--muted); }
.order-badge {
  font-size: 12.5px;
  padding: 2px 10px;
  border-radius: 999px;
  background: #eef2ff;
  color: var(--brand);
}
.order-badge--paid { background: #ecfdf5; color: #047857; }
.order-badge--shipped { background: #eff6ff; color: #1d4ed8; }
.order-badge--completed { background: #f0fdf4; color: #15803d; }
.order-badge--cancelled,
.order-badge--closed { background: #f3f4f6; color: var(--muted); }
.notice--info { border-left: 3px solid var(--brand); }
</style>
