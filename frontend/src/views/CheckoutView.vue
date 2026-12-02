<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { fetchAddresses } from '@/api/addresses'
import { createOrder, fetchQuote, newIdempotencyKey } from '@/api/checkout'
import { ApiRequestError } from '@/api/http'
import { formatPrice } from '@/api/types'
import type { Address, Quote } from '@/api/types'
import CheckoutAddressPicker from '@/components/CheckoutAddressPicker.vue'
import CheckoutCouponPicker from '@/components/CheckoutCouponPicker.vue'
import CheckoutSummary from '@/components/CheckoutSummary.vue'
import QuoteLines from '@/components/QuoteLines.vue'

const router = useRouter()

const addresses = ref<Address[]>([])
const selectedAddressId = ref('')
/** 选中的券 id；空串表示本单不用券。 */
const selectedCouponId = ref('')
const quote = ref<Quote | null>(null)
const loading = ref(true)
const loadError = ref('')
const quoting = ref(false)
const quoteError = ref('')
const couponError = ref('')
const priceChange = ref('')

const couponOptions = computed(() => quote.value?.coupon_options ?? [])

/** 409 之后必须先「确认新金额」，避免用户以为看到的就是旧价。 */
const confirmed = ref(true)

const submitting = ref(false)
const submitError = ref('')

/**
 * 幂等键在「一次结算意图」内保持不变：双击、断网重试都会命中同一个键，
 * 服务端只会生成一张订单。确认新金额或换地址后更换，视为新的意图。
 */
const idempotencyKey = ref(newIdempotencyKey())

const canSubmit = computed(
  () =>
    !!quote.value &&
    quote.value.can_submit &&
    confirmed.value &&
    !quoting.value &&
    !submitting.value,
)

function describe(err: unknown, fallback: string): string {
  if (err instanceof ApiRequestError) {
    // 券错误的 fields 是门槛/小计等辅助数据，直接展示会变成一串数字。
    if (err.code.startsWith('COUPON_')) return err.message || fallback
    return Object.values(err.fields)[0] || err.message || fallback
  }
  if (err instanceof Error && err.message) return err.message
  return fallback
}

function describeChange(err: ApiRequestError): string {
  const before = err.fields.expected_total
  const after = err.fields.payable_amount
  if (before && after && before !== after) {
    return `价格已变化：你确认的是 ¥${formatPrice(before)}，最新应付为 ¥${formatPrice(after)}。`
  }
  return err.message || '商品价格已变化，请确认最新金额。'
}

function buildQuery(expected: string | null) {
  return {
    address_id: selectedAddressId.value || null,
    expected_total: expected,
    coupon_id: selectedCouponId.value || null,
  }
}

/** 只读报价：金额全部来自服务端，前端不参与计算。 */
async function loadQuote(expected: string | null): Promise<void> {
  quote.value = await fetchQuote(buildQuery(expected))
}

onMounted(async () => {
  try {
    addresses.value = await fetchAddresses()
    const preferred = addresses.value.find((row) => row.is_default) ?? addresses.value[0]
    selectedAddressId.value = preferred?.id ?? ''
    await loadQuote(null)
  } catch (err) {
    loadError.value = describe(err, '结算信息加载失败，请稍后重试')
  } finally {
    loading.value = false
  }
})

/** 主动刷新时带上当前应付金额：服务端一比对就能暴露涨价。 */
async function refresh(): Promise<void> {
  quoting.value = true
  loadError.value = ''
  quoteError.value = ''
  try {
    await loadQuote(quote.value?.payable_amount ?? null)
    priceChange.value = ''
    confirmed.value = true
  } catch (err) {
    if (err instanceof ApiRequestError && err.code === 'PRICE_CHANGED') {
      priceChange.value = describeChange(err)
      confirmed.value = false
      try {
        await loadQuote(null)
      } catch (inner) {
        quoteError.value = describe(inner, '最新报价获取失败')
      }
    } else {
      quoteError.value = describe(err, '报价获取失败，请稍后重试')
    }
  } finally {
    quoting.value = false
  }
}

async function changeAddress(): Promise<void> {
  await reprice()
}

/** 换券或撤券：确认的金额变了，属于新的结算意图，换幂等键并重新询价。 */
async function changeCoupon(): Promise<void> {
  await reprice()
}

async function reprice(): Promise<void> {
  confirmed.value = true
  priceChange.value = ''
  couponError.value = ''
  idempotencyKey.value = newIdempotencyKey()
  quoting.value = true
  quoteError.value = ''
  try {
    await loadQuote(null)
  } catch (err) {
    // 券在询价瞬间失效（过期/被占用/不再满足门槛）：给具体原因，并按无券重算。
    if (err instanceof ApiRequestError && err.code.startsWith('COUPON_')) {
      couponError.value = describe(err, '优惠券不可用，请重新选择')
      selectedCouponId.value = ''
      try {
        await loadQuote(null)
      } catch (inner) {
        quoteError.value = describe(inner, '报价获取失败，请稍后重试')
      }
    } else {
      quoteError.value = describe(err, '报价获取失败，请稍后重试')
    }
  } finally {
    quoting.value = false
  }
}

function confirmNewPrice(): void {
  priceChange.value = ''
  confirmed.value = true
  // 确认的是「新金额」，属于新的结算意图，换一个幂等键。
  idempotencyKey.value = newIdempotencyKey()
}

/** 提交订单：金额与库存完全由服务端决定，成功后跳到待支付页。 */
async function submit(): Promise<void> {
  if (!canSubmit.value) return
  submitting.value = true
  submitError.value = ''
  try {
    const order = await createOrder(
      {
        address_id: selectedAddressId.value || null,
        expected_total: quote.value?.payable_amount ?? null,
        coupon_id: selectedCouponId.value || null,
      },
      idempotencyKey.value,
    )
    await router.push({
      name: 'order-detail',
      params: { orderNo: order.order_no },
      query: { created: '1' },
    })
  } catch (err) {
    if (err instanceof ApiRequestError && err.code === 'PRICE_CHANGED') {
      // 服务端在提交瞬间又发现涨价：把新价拉回页面并要求重新确认。
      priceChange.value = describeChange(err)
      confirmed.value = false
      try {
        await loadQuote(null)
      } catch (inner) {
        quoteError.value = describe(inner, '最新报价获取失败')
      }
    } else if (err instanceof ApiRequestError && err.code === 'SKU_UNAVAILABLE') {
      submitError.value = describe(err, '商品已不可售，请刷新后重试')
      try {
        await loadQuote(null)
      } catch {
        // 报价失败不覆盖上面更具体的错误提示
      }
    } else if (err instanceof ApiRequestError && err.code.startsWith('COUPON_')) {
      // 券在创建瞬间失效：保留具体原因，撤券后按最新金额重算，用户可重新选券。
      submitError.value = describe(err, '优惠券不可用，请重新选择')
      couponError.value = submitError.value
      selectedCouponId.value = ''
      idempotencyKey.value = newIdempotencyKey()
      try {
        await loadQuote(null)
      } catch {
        // 同上：错误提示已经足够具体
      }
    } else {
      submitError.value = describe(err, '提交订单失败，请稍后重试')
    }
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <div class="container">
    <div class="section__head" style="margin-top: 26px">
      <h2 class="section__title">结算</h2>
      <span class="section__hint">金额以服务端报价为准</span>
    </div>

    <div v-if="loading" class="panel skeleton" style="height: 220px" />

    <div v-else-if="loadError" class="empty">
      <p style="margin: 0 0 12px">{{ loadError }}</p>
      <button class="btn btn--ghost" type="button" @click="refresh()">重新加载</button>
    </div>

    <template v-else>
      <section class="panel checkout-block">
        <div class="checkout-block__head">
          <h3 class="checkout-block__title">收货地址</h3>
          <RouterLink class="checkout-link" :to="{ name: 'addresses' }">管理地址</RouterLink>
        </div>
        <CheckoutAddressPicker
          v-model="selectedAddressId"
          :addresses="addresses"
          @change="changeAddress()"
        />
      </section>

      <section class="panel checkout-block">
        <div class="checkout-block__head">
          <h3 class="checkout-block__title">优惠券</h3>
          <RouterLink class="checkout-link" :to="{ name: 'coupons' }">领券中心</RouterLink>
        </div>
        <p v-if="couponError" class="error-text checkout-hint" role="alert">{{ couponError }}</p>
        <CheckoutCouponPicker
          v-model="selectedCouponId"
          :options="couponOptions"
          @change="changeCoupon()"
        />
      </section>

      <section class="panel checkout-block">
        <div class="checkout-block__head">
          <h3 class="checkout-block__title">商品清单</h3>
          <button class="btn btn--ghost" type="button" :disabled="quoting" @click="refresh()">
            {{ quoting ? '刷新中…' : '刷新价格' }}
          </button>
        </div>
        <p v-if="quoteError" class="error-text checkout-hint" role="alert">{{ quoteError }}</p>
        <p v-if="priceChange" class="notice notice--warn" role="alert">
          {{ priceChange }}
          <button class="btn btn--ghost" type="button" @click="confirmNewPrice()">我已确认新金额</button>
        </p>

        <QuoteLines v-if="quote" :lines="quote.items" />
      </section>

      <section v-if="quote" class="panel checkout-block">
        <CheckoutSummary :quote="quote" />

        <p v-if="!canSubmit && quote.blocking_reasons.length" class="notice notice--warn">
          {{ quote.blocking_reasons.join('；') }}
        </p>
        <p v-if="submitError" class="error-text checkout-hint" role="alert">{{ submitError }}</p>

        <div class="checkout-actions">
          <RouterLink class="btn btn--ghost" :to="{ name: 'cart' }">返回购物车</RouterLink>
          <button class="btn" type="button" :disabled="!canSubmit" @click="submit()">
            {{ submitting ? '提交中…' : '提交订单' }}
          </button>
        </div>
        <p class="checkout-hint">
          提交后生成为「待支付」订单并锁定库存，30 分钟内未支付会自动关闭。
          本站为模拟支付，不接入任何真实支付渠道。
        </p>
      </section>
    </template>
  </div>
</template>

<style scoped>
.checkout-block { margin-top: 14px; }
.checkout-block__head { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.checkout-block__title { margin: 0; font-size: 16px; }
.checkout-link { font-size: 13px; color: var(--brand); }
.checkout-hint { margin: 10px 0 0; font-size: 13px; color: var(--muted); }
.notice--warn {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  border-left: 3px solid var(--danger);
}
.checkout-actions { display: flex; gap: 10px; margin-top: 16px; flex-wrap: wrap; }
</style>