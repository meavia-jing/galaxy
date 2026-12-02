<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { ApiRequestError } from '@/api/http'
import { fetchProductReviews, fetchReviewSummary } from '@/api/reviews'
import type { ProductReview, ReviewSummary } from '@/api/types'
import { formatDateTime } from '@/utils/datetime'

/**
 * 商品页的评价区：汇总 + 已通过评价列表 + 分页。
 *
 * 待审与已拒绝的评价由服务端过滤掉，这里拿到的每一条都可以直接显示；
 * 正文一律用文本插值（`{{ }}`），不拼进 `v-html`，所以 `<script>` 只会显示成文字。
 */
const props = defineProps<{ productId: string }>()

const PAGE_SIZE = 5

const summary = ref<ReviewSummary | null>(null)
const items = ref<ProductReview[]>([])
const page = ref(1)
const total = ref(0)
const loading = ref(true)
const error = ref('')

const totalPages = computed(() => Math.max(1, Math.ceil(total.value / PAGE_SIZE)))
const isEmpty = computed(() => !loading.value && !error.value && items.value.length === 0)

function stars(rating: number): string {
  const value = Math.min(Math.max(Math.trunc(rating), 0), 5)
  return '★'.repeat(value) + '☆'.repeat(5 - value)
}

function describe(err: unknown): string {
  if (err instanceof ApiRequestError) return err.message
  if (err instanceof Error && err.message) return err.message
  return '评价加载失败，请稍后重试'
}

async function load(target: number): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    const [summaryData, list] = await Promise.all([
      fetchReviewSummary(props.productId),
      fetchProductReviews(props.productId, { page: target, page_size: PAGE_SIZE }),
    ])
    summary.value = summaryData
    // 服务端字段缺失时退回空列表：评价区坏掉不该把整页商品详情拖垮。
    items.value = list.items ?? []
    page.value = list.page ?? target
    total.value = list.total ?? 0
  } catch (err) {
    error.value = describe(err)
  } finally {
    loading.value = false
  }
}

function goto(target: number): void {
  if (target < 1 || target > totalPages.value || target === page.value) return
  void load(target)
}

onMounted(() => load(1))
</script>

<template>
  <section class="section" data-test="product-reviews">
    <div class="section__head">
      <h2 class="section__title">用户评价</h2>
      <span v-if="summary" class="section__hint" data-test="review-summary">
        <template v-if="summary.review_count > 0">
          <strong>{{ summary.rating_average }}</strong> 分 · {{ summary.review_count }} 条评价
        </template>
        <template v-else>还没有评价</template>
      </span>
    </div>

    <div v-if="loading" class="panel" style="height: 120px" />

    <div v-else-if="error" class="empty">
      <p style="margin: 0 0 12px">{{ error }}</p>
      <button class="btn btn--ghost" type="button" @click="load(page)">重新加载</button>
    </div>

    <div v-else-if="isEmpty" class="empty" data-test="review-empty">
      <p style="margin: 0 0 6px">这件商品还没有公开评价。</p>
      <p class="review-hint">购买并确认收货后可以评价，审核通过后会显示在这里。</p>
    </div>

    <template v-else>
      <ul class="panel review-list">
        <li v-for="row in items" :key="row.id" class="review-row" data-test="review-row">
          <div class="review-row__head">
            <span class="review-row__stars">{{ stars(row.rating) }}</span>
            <span class="review-row__who">{{ row.reviewer }}</span>
            <span class="review-row__meta">{{ formatDateTime(row.created_at) }}</span>
          </div>
          <p v-if="row.content" class="review-row__content">{{ row.content }}</p>
          <p class="review-row__meta">{{ row.sku_code }}</p>
        </li>
      </ul>

      <div v-if="totalPages > 1" class="review-pager">
        <button
          class="btn btn--ghost"
          type="button"
          :disabled="page <= 1"
          data-test="review-prev"
          @click="goto(page - 1)"
        >
          上一页
        </button>
        <span class="review-hint">第 {{ page }} / {{ totalPages }} 页 · 共 {{ total }} 条</span>
        <button
          class="btn btn--ghost"
          type="button"
          :disabled="page >= totalPages"
          data-test="review-next"
          @click="goto(page + 1)"
        >
          下一页
        </button>
      </div>
    </template>
  </section>
</template>

<style scoped>
.review-hint {
  font-size: 12.5px;
  color: var(--muted);
  margin: 0;
}
.review-list {
  margin: 0;
  padding: 0;
  list-style: none;
  display: grid;
  gap: 12px;
}
.review-row {
  padding-bottom: 12px;
  border-bottom: 1px solid var(--line, #eceff5);
}
.review-row:last-child {
  padding-bottom: 0;
  border-bottom: none;
}
.review-row__head {
  display: flex;
  align-items: baseline;
  gap: 10px;
  flex-wrap: wrap;
}
.review-row__stars {
  color: #f59e0b;
  letter-spacing: 1px;
}
.review-row__who {
  font-size: 13px;
  font-weight: 600;
}
.review-row__meta {
  font-size: 12.5px;
  color: var(--muted);
  margin: 0;
}
.review-row__content {
  margin: 6px 0 0;
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 13.5px;
}
.review-pager {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-top: 12px;
  flex-wrap: wrap;
}
</style>
