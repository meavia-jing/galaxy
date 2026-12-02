<script setup lang="ts">
import { computed, ref } from 'vue'

import { ApiRequestError } from '@/api/http'
import { submitReview } from '@/api/reviews'
import type { ItemReview, OrderItemSnapshot } from '@/api/types'

/**
 * 一条订单项的评价入口 / 状态。
 *
 * 入口该不该出现只看服务端给的 `item.can_review`，组件不按订单状态猜；
 * 已评价时显示状态与拒绝理由，**不再给第二个提交框**（同订单项只允许一条）。
 */
const props = defineProps<{ orderNo: string; item: OrderItemSnapshot }>()
const emit = defineEmits<{ submitted: [review: ItemReview] }>()

const rating = ref(0)
const content = ref('')
const busy = ref(false)
const error = ref('')
const MAX_CONTENT = 1000

const review = computed<ItemReview | null>(() => props.item.review)

function statusTone(status: string): string {
  return `review-status review-status--${status}`
}

function describe(err: unknown): string {
  if (err instanceof ApiRequestError) return Object.values(err.fields)[0] || err.message
  if (err instanceof Error && err.message) return err.message
  return '提交失败，请稍后重试'
}

function pick(value: number): void {
  rating.value = value
  error.value = ''
}

async function submit(): Promise<void> {
  error.value = ''
  // 前端只做「明显不合法」的拦截，最终以服务端校验为准（星级 1..5、正文 ≤1000）。
  if (rating.value < 1 || rating.value > 5) {
    error.value = '请选择 1 至 5 星'
    return
  }
  if (content.value.length > MAX_CONTENT) {
    error.value = `评价正文最多 ${MAX_CONTENT} 字`
    return
  }
  busy.value = true
  try {
    const created = await submitReview(props.orderNo, props.item.id, {
      rating: rating.value,
      content: content.value,
    })
    emit('submitted', created)
  } catch (err) {
    error.value = describe(err)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="review-item" :data-test="`review-item-${item.id}`">
    <div class="review-item__head">
      <strong>{{ item.product_title }}</strong>
      <span class="review-item__meta">{{ item.sku_code }}</span>
    </div>

    <div v-if="review" class="review-done">
      <p class="review-done__line">
        <span class="review-stars">{{ '★'.repeat(review.rating) }}{{ '☆'.repeat(5 - review.rating) }}</span>
        <span :class="statusTone(review.status)" data-test="review-status">{{ review.status_display }}</span>
      </p>
      <p v-if="review.content" class="review-done__content">{{ review.content }}</p>
      <p v-if="review.reject_reason" class="review-done__reason" data-test="review-reason">
        拒绝理由：{{ review.reject_reason }}
      </p>
      <p v-else-if="review.status === 'pending'" class="review-item__meta">
        审核通过后会显示在商品页；审核前只有你自己能看到。
      </p>
    </div>

    <form v-else-if="item.can_review" class="review-form" @submit.prevent="submit">
      <div class="review-form__stars" role="group" aria-label="评分">
        <button
          v-for="value in 5"
          :key="value"
          type="button"
          class="review-star"
          :class="{ 'review-star--on': value <= rating }"
          :aria-label="`${value} 星`"
          :aria-pressed="value === rating"
          @click="pick(value)"
        >
          ★
        </button>
        <span class="review-form__hint">{{ rating ? `${rating} 星` : '请选择星级' }}</span>
      </div>
      <label class="review-form__label">
        <span class="review-item__meta">评价内容（选填，最多 {{ MAX_CONTENT }} 字）</span>
        <textarea
          v-model="content"
          class="input review-form__text"
          rows="3"
          :maxlength="MAX_CONTENT"
          placeholder="说说这件商品的真实体验"
        />
      </label>
      <p class="review-form__count">{{ content.length }} / {{ MAX_CONTENT }}</p>
      <p v-if="error" class="error-text" role="alert">{{ error }}</p>
      <button class="btn" type="submit" :disabled="busy" data-test="review-submit">
        {{ busy ? '提交中…' : '提交评价' }}
      </button>
    </form>

    <p v-else class="review-item__meta">当前不可评价。</p>
  </div>
</template>

<style scoped>
.review-item {
  padding: 12px 0;
  border-top: 1px solid var(--line, #eceff5);
}
.review-item:first-of-type {
  border-top: none;
  padding-top: 0;
}
.review-item__head {
  display: flex;
  gap: 10px;
  align-items: baseline;
  flex-wrap: wrap;
}
.review-item__meta {
  font-size: 12.5px;
  color: var(--muted);
}
.review-stars {
  color: #f59e0b;
  letter-spacing: 1px;
}
.review-status {
  font-size: 12.5px;
  padding: 1px 8px;
  border-radius: 999px;
  background: #f3f4f6;
  color: var(--muted);
}
.review-status--approved {
  background: #f0fdf4;
  color: #15803d;
}
.review-status--rejected {
  background: #fef2f2;
  color: #b91c1c;
}
.review-done__line {
  display: flex;
  gap: 10px;
  align-items: center;
  margin: 8px 0 0;
}
.review-done__content {
  margin: 6px 0 0;
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 13.5px;
}
.review-done__reason {
  margin: 6px 0 0;
  font-size: 13px;
  color: #b91c1c;
}
.review-form {
  margin-top: 10px;
  display: grid;
  gap: 8px;
  justify-items: start;
}
.review-form__stars {
  display: flex;
  align-items: center;
  gap: 2px;
}
.review-star {
  border: none;
  background: none;
  cursor: pointer;
  font-size: 22px;
  line-height: 1;
  color: #d1d5db;
  padding: 0 4px;
}
.review-star--on {
  color: #f59e0b;
}
.review-form__hint {
  margin-left: 8px;
  font-size: 12.5px;
  color: var(--muted);
}
.review-form__label {
  display: grid;
  gap: 4px;
  width: 100%;
}
.review-form__text {
  width: 100%;
  resize: vertical;
  font-family: inherit;
}
.review-form__count {
  margin: 0;
  font-size: 12px;
  color: var(--muted);
}
</style>
