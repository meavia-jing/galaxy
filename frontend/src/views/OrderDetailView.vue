<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'

import { ApiRequestError } from '@/api/http'
import { cancelOrder, confirmReceipt, fetchOrder, shipOrder } from '@/api/orders'
import type { OrderAllowedAction, OrderDetail } from '@/api/types'
import OrderItemReview from '@/components/OrderItemReview.vue'
import OrderSnapshot from '@/components/OrderSnapshot.vue'
import { formatDateTime, remainingText } from '@/utils/datetime'

const props = defineProps<{ orderNo: string }>()
const route = useRoute()

const order = ref<OrderDetail | null>(null)
const loading = ref(true)
const loadError = ref('')
const notFound = ref(false)
const busy = ref<OrderAllowedAction | ''>('')
const actionError = ref('')
const actionNotice = ref('')

/** 下单成功时带过来的标记，用于区分「刚创建」与「从列表点进来」。 */
const justCreated = computed(() => route.query.created === '1')
/** 按钮是否出现只看服务端给的 allowed_actions，前端不按 status 猜。 */
const hasActions = computed(() => (order.value?.allowed_actions.length ?? 0) > 0)
/** 评价区只列「已评价」或「可评价」的订单项，是否可评价同样由服务端判定。 */
const reviewItems = computed(
  () => order.value?.items.filter((item) => item.review !== null || item.can_review) ?? [],
)

const timeline = computed(() => {
  const current = order.value
  if (!current) return []
  const steps = [
    { key: 'created', label: '提交订单', at: current.created_at },
    { key: 'paid', label: '支付成功', at: current.paid_at },
    { key: 'shipped', label: '模拟发货', at: current.shipped_at },
    { key: 'completed', label: '确认收货', at: current.completed_at },
  ]
  if (current.cancelled_at) steps.push({ key: 'cancelled', label: '订单取消', at: current.cancelled_at })
  if (current.closed_at) steps.push({ key: 'closed', label: '超时关闭', at: current.closed_at })
  return steps
})

function allows(action: OrderAllowedAction): boolean {
  return order.value?.allowed_actions.includes(action) ?? false
}

function describe(err: unknown, fallback: string): string {
  if (err instanceof ApiRequestError) return Object.values(err.fields)[0] || err.message || fallback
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

/** 三个操作共用一套「忙 → 提示 → 重新拉取」流程，页面状态始终以服务端为准。 */
async function run(action: OrderAllowedAction, request: () => Promise<unknown>): Promise<void> {
  if (!allows(action)) return
  busy.value = action
  actionError.value = ''
  actionNotice.value = ''
  try {
    await request()
    const messages: Record<string, string> = {
      cancel: '订单已取消，占用的库存已释放',
      ship: '已标记为发货',
      confirm_receipt: '已确认收货，订单完成',
    }
    actionNotice.value = messages[action] ?? '操作成功'
    await load()
  } catch (err) {
    actionError.value = describe(err, '操作失败，请稍后重试')
  } finally {
    busy.value = ''
  }
}

function cancel(): Promise<void> {
  return run('cancel', () => cancelOrder(props.orderNo, '用户在前台取消'))
}

function ship(): Promise<void> {
  return run('ship', () => shipOrder(props.orderNo))
}

function confirm(): Promise<void> {
  return run('confirm_receipt', () => confirmReceipt(props.orderNo))
}

/** 评价提交成功：只提示，不复用 run()——它按 action 映射文案并要求 allowed_actions。 */
async function onReviewSubmitted(): Promise<void> {
  actionError.value = ''
  actionNotice.value = '评价已提交，审核通过后会显示在商品页'
  await load()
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

        <p v-if="justCreated && order.status === 'pending_payment'" class="notice" role="status">
          订单已创建，库存已为你锁定。支付为模拟支付，不会产生任何扣款。
        </p>

        <p class="notice notice--info" role="note">
          <strong>模拟支付，不发生资金交易。</strong>
          本站在任何环节都不采集银行卡信息、不接入真实支付渠道。
          支付成功 / 失败 / 中止三选一，仅用于演示订单从「待支付」到「已支付」的流转。
        </p>

        <dl class="order-times">
          <div><dt>支付截止</dt><dd>{{ formatDateTime(order.expires_at) }}</dd></div>
          <div v-if="order.paid_at"><dt>支付时间</dt><dd>{{ formatDateTime(order.paid_at) }}</dd></div>
          <div v-if="order.shipped_at"><dt>发货时间</dt><dd>{{ formatDateTime(order.shipped_at) }}</dd></div>
          <div v-if="order.completed_at">
            <dt>完成时间</dt><dd>{{ formatDateTime(order.completed_at) }}</dd>
          </div>
        </dl>

        <div class="order-actions">
          <RouterLink
            v-if="allows('pay')"
            class="btn"
            :to="{ name: 'order-pay', params: { orderNo: order.order_no } }"
          >
            去支付（模拟）
          </RouterLink>
          <button
            v-if="allows('cancel')"
            class="btn btn--ghost"
            type="button"
            :disabled="busy !== ''"
            @click="cancel()"
          >
            {{ busy === 'cancel' ? '取消中…' : '取消订单' }}
          </button>
          <button
            v-if="allows('ship')"
            class="btn btn--ghost"
            type="button"
            :disabled="busy !== ''"
            @click="ship()"
          >
            {{ busy === 'ship' ? '发货中…' : '模拟发货' }}
          </button>
          <button
            v-if="allows('confirm_receipt')"
            class="btn"
            type="button"
            :disabled="busy !== ''"
            @click="confirm()"
          >
            {{ busy === 'confirm_receipt' ? '确认中…' : '确认收货' }}
          </button>
          <RouterLink
            v-if="order.status === 'pending_payment' && !hasActions"
            class="btn btn--ghost"
            :to="{ name: 'products' }"
          >
            继续逛逛
          </RouterLink>
          <RouterLink class="btn btn--ghost" :to="{ name: 'orders' }">返回订单列表</RouterLink>
          <RouterLink
            class="btn btn--ghost"
            :to="{ name: 'payments', query: { order_no: order.order_no } }"
          >
            交易记录
          </RouterLink>
        </div>
        <p v-if="!hasActions && order.status === 'pending_payment'" class="order-meta">
          已超过支付时限，等待系统关闭订单并释放库存。
        </p>
        <p v-if="order.cancel_reason" class="order-meta">取消原因：{{ order.cancel_reason }}</p>
      </section>

      <OrderSnapshot
        :items="order.items"
        :subtotal="order.subtotal"
        :shipping-amount="order.shipping_amount"
        :discount-amount="order.discount_amount"
        :payable-amount="order.payable_amount"
        :coupon-no="order.coupon_no"
        :coupon-title="order.coupon_title"
      />

      <section v-if="reviewItems.length" class="panel order-block" data-test="order-reviews">
        <h3 class="order-title">商品评价</h3>
        <p class="order-meta" style="margin-bottom: 10px">
          评价按订单项提交，每条订单项只能评一次；通过审核后才会显示在商品页。
        </p>
        <OrderItemReview
          v-for="item in reviewItems"
          :key="item.id"
          :order-no="order.order_no"
          :item="item"
          @submitted="onReviewSubmitted"
        />
      </section>

      <section v-if="order.address" class="panel order-block">
        <h3 class="order-title">收货地址快照</h3>
        <p class="order-meta">
          {{ order.address.recipient }} {{ order.address.phone }}<br />
          {{ order.address.province }}{{ order.address.city }}{{ order.address.district
          }}{{ order.address.detail }}
        </p>
      </section>

      <section class="panel order-block">
        <h3 class="order-title">订单进度</h3>
        <ol class="order-timeline">
          <li
            v-for="step in timeline"
            :key="step.key"
            class="order-timeline__item"
            :class="{ 'order-timeline__item--done': !!step.at }"
          >
            <span class="order-timeline__label">{{ step.label }}</span>
            <span class="order-meta">{{ formatDateTime(step.at) }}</span>
          </li>
        </ol>
        <p v-if="remainingText(order.expires_at) && order.status === 'pending_payment'" class="order-meta">
          距离支付截止还有 {{ remainingText(order.expires_at) }}。
        </p>
      </section>

      <section v-if="order.events.length" class="panel order-block">
        <h3 class="order-title">状态日志</h3>
        <ul class="order-events">
          <li v-for="event in order.events" :key="event.id" class="order-event">
            <span class="order-event__time">{{ formatDateTime(event.created_at) }}</span>
            <span>{{ event.event_type_display }}</span>
            <span class="order-meta">{{ event.to_status_display }} · {{ event.source_display }}</span>
          </li>
        </ul>
      </section>
    </template>
  </div>
</template>

<style scoped>
.order-block { margin-top: 14px; }
.order-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.order-status { font-size: 16px; }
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
.order-badge--cancelled, .order-badge--closed { background: #f3f4f6; color: var(--muted); }
.order-title { margin: 0 0 10px; font-size: 16px; }
.order-meta { font-size: 12.5px; color: var(--muted); margin: 4px 0 0; }
.order-times { margin: 12px 0 0; display: grid; gap: 6px; font-size: 13px; }
.order-times div { display: flex; justify-content: space-between; gap: 12px; }
.order-times dt { color: var(--muted); }
.order-times dd { margin: 0; font-variant-numeric: tabular-nums; }
.order-actions { display: flex; gap: 10px; margin-top: 14px; flex-wrap: wrap; align-items: center; }
.order-timeline { margin: 0; padding: 0; list-style: none; display: grid; gap: 8px; font-size: 13.5px; }
.order-timeline__item {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  padding-left: 12px;
  border-left: 3px solid #e5e7eb;
  color: var(--muted);
}
.order-timeline__item--done { border-left-color: var(--brand); color: inherit; }
.order-events { margin: 0; padding: 0; list-style: none; display: grid; gap: 8px; font-size: 13.5px; }
.order-event { display: flex; gap: 10px; flex-wrap: wrap; align-items: baseline; }
.order-event__time { font-variant-numeric: tabular-nums; color: var(--muted); }
.notice--info { border-left: 3px solid var(--brand); }
</style>
