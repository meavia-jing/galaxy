<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { ApiRequestError } from '@/api/http'
import { fetchOrders } from '@/api/orders'
import { formatPrice } from '@/api/types'
import type { Order, OrderSummary, PageResult } from '@/api/types'
import { formatDateTime } from '@/utils/datetime'

type Filter = '' | Order['status']

const FILTERS: Array<{ value: Filter; label: string }> = [
  { value: '', label: '全部' },
  { value: 'pending_payment', label: '待支付' },
  { value: 'paid', label: '已支付' },
  { value: 'shipped', label: '已发货' },
  { value: 'completed', label: '已完成' },
  { value: 'cancelled', label: '已取消' },
  { value: 'closed', label: '已关闭' },
]

const activeFilter = ref<Filter>('')
const page = ref(1)
const result = ref<PageResult<OrderSummary> | null>(null)
const loading = ref(true)
const error = ref('')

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
    result.value = await fetchOrders({
      status: activeFilter.value || undefined,
      page: page.value,
    })
  } catch (err) {
    error.value = describe(err, '订单列表加载失败，请稍后重试')
  } finally {
    loading.value = false
  }
}

async function pick(filter: Filter): Promise<void> {
  activeFilter.value = filter
  page.value = 1
  await load()
}

async function go(target: number): Promise<void> {
  if (target < 1 || target > totalPages.value || target === page.value) return
  page.value = target
  await load()
}

onMounted(load)
</script>

<template>
  <div class="container">
    <div class="section__head" style="margin-top: 26px">
      <h2 class="section__title">我的订单</h2>
      <span class="section__hint">只显示当前账号的订单</span>
    </div>

    <div class="order-filters">
      <button
        v-for="item in FILTERS"
        :key="item.value || 'all'"
        class="btn"
        :class="activeFilter === item.value ? '' : 'btn--ghost'"
        type="button"
        @click="pick(item.value)"
      >
        {{ item.label }}
      </button>
    </div>

    <div v-if="loading" class="panel skeleton" style="height: 180px" />

    <div v-else-if="error" class="empty">
      <p style="margin: 0 0 12px">{{ error }}</p>
      <button class="btn btn--ghost" type="button" @click="load()">重新加载</button>
    </div>

    <div v-else-if="!result || result.total === 0" class="empty">
      <p style="margin: 0 0 12px">还没有订单，去挑几件喜欢的商品吧。</p>
      <RouterLink class="btn btn--ghost" :to="{ name: 'products' }">去逛逛</RouterLink>
    </div>

    <template v-else>
      <ul class="order-list">
        <li v-for="row in result.items" :key="row.id" class="panel order-row">
          <RouterLink class="order-row__main" :to="{ name: 'order-detail', params: { orderNo: row.order_no } }">
            <div>
              <strong class="order-row__no">{{ row.order_no }}</strong>
              <div class="order-row__meta">{{ formatDateTime(row.created_at) }}</div>
              <div class="order-row__meta">
                {{ row.titles.join('、') || '商品信息缺失' }} · 共 {{ row.item_count }} 件
              </div>
            </div>
            <div class="order-row__right">
              <span class="order-row__status" :class="`order-row__status--${row.status}`">
                {{ row.status_display }}
              </span>
              <span class="order-row__amount">¥{{ formatPrice(row.payable_amount) }}</span>
            </div>
          </RouterLink>
        </li>
      </ul>

      <div v-if="totalPages > 1" class="order-pager">
        <button class="btn btn--ghost" type="button" :disabled="page <= 1" @click="go(page - 1)">
          上一页
        </button>
        <span class="order-row__meta">第 {{ page }} / {{ totalPages }} 页，共 {{ result.total }} 单</span>
        <button
          class="btn btn--ghost"
          type="button"
          :disabled="page >= totalPages"
          @click="go(page + 1)"
        >
          下一页
        </button>
      </div>
    </template>
  </div>
</template>

<style scoped>
.order-filters {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin: 14px 0 0;
}

.order-list {
  margin: 14px 0 0;
  padding: 0;
  list-style: none;
  display: grid;
  gap: 10px;
}

.order-row {
  padding: 0;
}

.order-row__main {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 14px;
  color: inherit;
  text-decoration: none;
}

.order-row__no {
  font-variant-numeric: tabular-nums;
}

.order-row__meta {
  font-size: 12.5px;
  color: var(--muted);
  margin-top: 4px;
}

.order-row__right {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 6px;
}

.order-row__status {
  font-size: 12.5px;
  padding: 2px 10px;
  border-radius: 999px;
  background: #eef2ff;
  color: var(--brand);
}

.order-row__status--paid {
  background: #ecfdf5;
  color: #047857;
}

.order-row__status--shipped {
  background: #eff6ff;
  color: #1d4ed8;
}

.order-row__status--completed {
  background: #f0fdf4;
  color: #15803d;
}

.order-row__status--cancelled,
.order-row__status--closed {
  background: #f3f4f6;
  color: var(--muted);
}

.order-row__amount {
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.order-pager {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
  margin-top: 14px;
  flex-wrap: wrap;
}
</style>
