<script setup lang="ts">
import { onMounted, ref } from 'vue'

import { claimCoupon, fetchCouponTemplates, fetchMyCoupons } from '@/api/coupons'
import { ApiRequestError } from '@/api/http'
import { formatPrice } from '@/api/types'
import type { Coupon, CouponTemplate } from '@/api/types'
import { formatDateTime } from '@/utils/datetime'

const templates = ref<CouponTemplate[]>([])
const coupons = ref<Coupon[]>([])
const loading = ref(true)
const loadError = ref('')
const claiming = ref('')
const claimError = ref('')
const claimNotice = ref('')

/** 领取成功后直接提示，不依赖页面刷新才能看到结果。 */
function describe(err: unknown, fallback: string): string {
  if (err instanceof ApiRequestError) {
    return Object.values(err.fields)[0] || err.message || fallback
  }
  if (err instanceof Error && err.message) return err.message
  return fallback
}

async function load(): Promise<void> {
  loading.value = true
  loadError.value = ''
  try {
    const [templateRows, couponPage] = await Promise.all([
      fetchCouponTemplates(),
      fetchMyCoupons(),
    ])
    templates.value = templateRows
    coupons.value = couponPage.items
  } catch (err) {
    loadError.value = describe(err, '优惠券加载失败，请稍后重试')
  } finally {
    loading.value = false
  }
}

onMounted(load)

/** 领取按钮的可用性完全由服务端 `claimable` 决定，前端不猜时间与余量。 */
async function claim(template: CouponTemplate): Promise<void> {
  if (!template.claimable) return
  claiming.value = template.id
  claimError.value = ''
  claimNotice.value = ''
  try {
    await claimCoupon(template.id)
    claimNotice.value = `已领取「${template.name}」，可在结算时使用。`
    await load()
  } catch (err) {
    // 已领过 / 已领完 / 未生效：服务端带具体原因，原样展示。
    claimError.value = describe(err, '领取失败，请稍后重试')
    await load()
  } finally {
    claiming.value = ''
  }
}
</script>

<template>
  <div class="container">
    <div class="section__head" style="margin-top: 26px">
      <h2 class="section__title">优惠券</h2>
      <span class="section__hint">同一种券每人限领一张，结算时每单最多用一张</span>
    </div>

    <div v-if="loading" class="panel skeleton" style="height: 220px" />

    <div v-else-if="loadError" class="empty">
      <p style="margin: 0 0 12px">{{ loadError }}</p>
      <button class="btn btn--ghost" type="button" @click="load()">重新加载</button>
    </div>

    <template v-else>
      <p v-if="claimNotice" class="notice" role="status">{{ claimNotice }}</p>
      <p v-if="claimError" class="error-text" role="alert">{{ claimError }}</p>

      <section class="panel coupon-block">
        <h3 class="coupon-block__title">可领取</h3>
        <p v-if="!templates.length" class="coupon-meta">暂时没有可领取的优惠券。</p>
        <ul v-else class="coupon-grid">
          <li v-for="template in templates" :key="template.id" class="coupon-card">
            <div class="coupon-card__amount">
              <strong>¥{{ formatPrice(template.discount_amount) }}</strong>
              <span class="coupon-meta">满 {{ formatPrice(template.min_spend) }} 元可用</span>
            </div>
            <div class="coupon-card__body">
              <strong>{{ template.name }}</strong>
              <p class="coupon-meta">{{ template.description || '领取后按有效期使用' }}</p>
              <p class="coupon-meta">
                有效 {{ template.valid_days }} 天 · 剩余 {{ template.remaining }} 张
              </p>
              <p v-if="template.claim_start || template.claim_end" class="coupon-meta">
                领取时间 {{ formatDateTime(template.claim_start) }} 至
                {{ formatDateTime(template.claim_end) }}
              </p>
            </div>
            <div class="coupon-card__action">
              <button
                v-if="template.claimable"
                class="btn"
                type="button"
                :disabled="claiming === template.id"
                @click="claim(template)"
              >
                {{ claiming === template.id ? '领取中…' : '立即领取' }}
              </button>
              <span v-else class="coupon-meta" data-test="block-reason">
                {{ template.claimed ? '已领取' : template.claim_block_reason || '暂不可领取' }}
              </span>
            </div>
          </li>
        </ul>
      </section>

      <section class="panel coupon-block">
        <h3 class="coupon-block__title">我的优惠券</h3>
        <p v-if="!coupons.length" class="coupon-meta">还没有优惠券，先领一张再结算。</p>
        <ul v-else class="coupon-grid">
          <li v-for="coupon in coupons" :key="coupon.id" class="coupon-card">
            <div class="coupon-card__amount">
              <strong>¥{{ formatPrice(coupon.discount_amount) }}</strong>
              <span class="coupon-meta">满 {{ formatPrice(coupon.min_spend) }} 元可用</span>
            </div>
            <div class="coupon-card__body">
              <strong>{{ coupon.template_name }}</strong>
              <p class="coupon-meta">券号 {{ coupon.coupon_no }}</p>
              <p class="coupon-meta">
                {{ coupon.status_display }} · 有效期至 {{ formatDateTime(coupon.valid_until) }}
              </p>
              <p v-if="coupon.unusable_reason" class="coupon-meta" data-test="unusable-reason">
                {{ coupon.unusable_reason }}
              </p>
            </div>
            <div class="coupon-card__action">
              <RouterLink
                v-if="coupon.status === 'unused'"
                class="btn btn--ghost"
                :to="{ name: 'checkout' }"
              >
                去使用
              </RouterLink>
              <span v-else class="coupon-meta">{{ coupon.status_display }}</span>
            </div>
          </li>
        </ul>
      </section>
    </template>
  </div>
</template>

<style scoped>
.coupon-block {
  margin-top: 14px;
}

.coupon-block__title {
  margin: 0 0 12px;
  font-size: 16px;
}

.coupon-grid {
  margin: 0;
  padding: 0;
  list-style: none;
  display: grid;
  gap: 12px;
}

.coupon-card {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
  padding: 14px;
  border: 1px solid var(--line, #eceff5);
  border-radius: 10px;
}

.coupon-card__amount {
  display: grid;
  gap: 4px;
  min-width: 130px;
  color: var(--danger);
}

.coupon-card__amount strong {
  font-size: 22px;
}

.coupon-card__body {
  flex: 1 1 240px;
  display: grid;
  gap: 4px;
  font-size: 14px;
}

.coupon-card__action {
  display: flex;
  align-items: center;
  gap: 8px;
}

.coupon-meta {
  margin: 0;
  font-size: 12.5px;
  color: var(--muted);
}
</style>
