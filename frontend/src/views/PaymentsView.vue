<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'

import { ApiRequestError } from '@/api/http'
import { fetchPayments } from '@/api/payments'
import { formatPrice } from '@/api/types'
import type { PageResult, PaymentRecord } from '@/api/types'
import { formatDateTime } from '@/utils/datetime'

const route = useRoute()

const result = ref<PageResult<PaymentRecord> | null>(null)
const loading = ref(true)
const error = ref('')

/** 从订单详情点「交易记录」过来时会带订单号，只看这一单的流水。 */
const orderNo = computed(() =>
  typeof route.query.order_no === 'string' ? route.query.order_no : '',
)

const totalPages = computed(() => {
  if (!result.value || result.value.total === 0) return 1
  return Math.max(1, Math.ceil(result.value.total / result.value.page_size))
})

function describe(err: unknown, fallback: string): string {
  if (err instanceof ApiRequestError) return err.message || fallback
  if (err instanceof Error && err.message) return err.message
  return fallback
}

async function load(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    result.value = await fetchPayments(orderNo.value ? { order_no: orderNo.value } : {})
  } catch (err) {
    error.value = describe(err, '交易记录加载失败，请稍后重试')
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="container">
    <div class="section__head" style="margin-top: 26px">
      <h2 class="section__title">交易记录</h2>
      <span class="section__hint">只显示当前账号的模拟支付流水</span>
    </div>

    <p class="notice notice--mock" role="note">
      <strong>模拟支付，不发生资金交易。</strong>
      这里的流水由「成功 / 失败 / 中止」的模拟结果生成，金额取自订单应付金额；
      本站不采集银行卡信息，也不连接任何真实支付渠道。
    </p>

    <p v-if="orderNo" class="order-filter">
      只显示订单 {{ orderNo }} 的流水
      <RouterLink class="order-filter__link" :to="{ name: 'payments' }">查看全部</RouterLink>
    </p>

    <div v-if="loading" class="panel skeleton" style="height: 180px" />

    <div v-else-if="error" class="empty">
      <p style="margin: 0 0 12px">{{ error }}</p>
      <button class="btn btn--ghost" type="button" @click="load()">重新加载</button>
    </div>

    <div v-else-if="!result || result.total === 0" class="empty">
      <p style="margin: 0 0 12px">还没有交易记录。发起一次模拟支付后，这里会出现对应流水。</p>
      <RouterLink class="btn btn--ghost" :to="{ name: 'orders' }">去我的订单</RouterLink>
    </div>

    <template v-else>
      <ul class="pay-list">
        <li v-for="row in result.items" :key="row.id" class="panel pay-row">
          <div class="pay-row__main">
            <div>
              <strong class="pay-row__no">{{ row.attempt_no }}</strong>
              <div class="pay-row__meta">
                订单 {{ row.order_no }} · {{ formatDateTime(row.created_at) }}
              </div>
              <div v-if="row.note" class="pay-row__meta">备注：{{ row.note }}</div>
            </div>
            <div class="pay-row__right">
              <span class="pay-row__result" :class="`pay-row__result--${row.result}`">
                {{ row.result_display }}
              </span>
              <span class="pay-row__amount">¥{{ formatPrice(row.amount) }}</span>
              <span class="pay-row__meta">订单状态：{{ row.order_status_display }}</span>
            </div>
          </div>
        </li>
      </ul>
      <p v-if="totalPages > 1" class="pay-row__meta">共 {{ result.total }} 条流水</p>
    </template>
  </div>
</template>

<style scoped>
.notice--mock {
  border-left: 3px solid var(--brand);
  margin-top: 14px;
}

.order-filter {
  font-size: 13px;
  color: var(--muted);
  margin: 12px 0 0;
}

.order-filter__link {
  margin-left: 8px;
  color: var(--brand);
}

.pay-list {
  margin: 14px 0 0;
  padding: 0;
  list-style: none;
  display: grid;
  gap: 10px;
}

.pay-row {
  padding: 14px;
}

.pay-row__main {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.pay-row__no {
  font-variant-numeric: tabular-nums;
}

.pay-row__meta {
  font-size: 12.5px;
  color: var(--muted);
  margin-top: 4px;
}

.pay-row__right {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 6px;
}

.pay-row__result {
  font-size: 12.5px;
  padding: 2px 10px;
  border-radius: 999px;
  background: #f3f4f6;
  color: var(--muted);
}

.pay-row__result--success {
  background: #ecfdf5;
  color: #047857;
}

.pay-row__result--failed {
  background: #fef2f2;
  color: #b91c1c;
}

.pay-row__result--cancelled {
  background: #fffbeb;
  color: #b45309;
}

.pay-row__amount {
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}
</style>
