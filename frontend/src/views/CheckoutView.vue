<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { fetchAddresses } from '@/api/addresses'
import { fetchQuote } from '@/api/checkout'
import { ApiRequestError } from '@/api/http'
import { formatPrice } from '@/api/types'
import type { Address, Quote } from '@/api/types'
import CheckoutAddressPicker from '@/components/CheckoutAddressPicker.vue'
import CheckoutSummary from '@/components/CheckoutSummary.vue'

const addresses = ref<Address[]>([])
const selectedAddressId = ref('')
const quote = ref<Quote | null>(null)
const loading = ref(true)
const loadError = ref('')
const quoting = ref(false)
const quoteError = ref('')
const priceChange = ref('')

/** 409 之后必须先「确认新金额」，避免用户以为看到的就是旧价。 */
const confirmed = ref(true)

const canSubmit = computed(
  () => !!quote.value && quote.value.can_submit && confirmed.value && !quoting.value,
)

function describe(err: unknown, fallback: string): string {
  if (err instanceof ApiRequestError) {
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
  return { address_id: selectedAddressId.value || null, expected_total: expected }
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
  confirmed.value = true
  priceChange.value = ''
  quoting.value = true
  quoteError.value = ''
  try {
    await loadQuote(null)
  } catch (err) {
    quoteError.value = describe(err, '报价获取失败，请稍后重试')
  } finally {
    quoting.value = false
  }
}

function confirmNewPrice(): void {
  priceChange.value = ''
  confirmed.value = true
}

function lineLabel(attributes: Record<string, string>): string {
  const text = Object.entries(attributes || {})
    .map(([key, value]) => `${key}: ${value}`)
    .join(' / ')
  return text || '默认规格'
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

        <ul v-if="quote" class="checkout-lines">
          <li v-for="line in quote.items" :key="line.sku_id" class="checkout-line">
            <div>
              <strong>{{ line.product_title }}</strong>
              <div class="checkout-line__meta">{{ lineLabel(line.attributes) }} · ×{{ line.quantity }}</div>
              <div v-if="!line.available" class="error-text checkout-line__meta">
                {{ line.unavailable_reason }}（不计入小计）
              </div>
            </div>
            <div class="checkout-line__amount">¥{{ formatPrice(line.line_amount) }}</div>
          </li>
        </ul>
      </section>

      <section v-if="quote" class="panel checkout-block">
        <CheckoutSummary :quote="quote" />

        <p v-if="!canSubmit && quote.blocking_reasons.length" class="notice notice--warn">
          {{ quote.blocking_reasons.join('；') }}
        </p>

        <div class="checkout-actions">
          <RouterLink class="btn btn--ghost" :to="{ name: 'cart' }">返回购物车</RouterLink>
          <button class="btn" type="button" disabled>提交订单</button>
        </div>
        <p class="checkout-hint">
          下单与库存占用将在 I04-T03 开放；本页只做报价，不产生订单，也不锁定库存。
        </p>
      </section>
    </template>
  </div>
</template>

<style scoped>
.checkout-block {
  margin-top: 14px;
}

.checkout-block__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.checkout-block__title {
  margin: 0;
  font-size: 16px;
}

.checkout-link {
  font-size: 13px;
  color: var(--brand);
}

.checkout-hint {
  margin: 10px 0 0;
  font-size: 13px;
  color: var(--muted);
}

.checkout-lines {
  margin: 12px 0 0;
  padding: 0;
  list-style: none;
  display: grid;
  gap: 10px;
}

.checkout-line {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--line, #eceff5);
  font-size: 14px;
}

.checkout-line:last-child {
  border-bottom: none;
  padding-bottom: 0;
}

.checkout-line__meta {
  font-size: 12.5px;
  color: var(--muted);
  margin-top: 3px;
}

.checkout-line__amount {
  white-space: nowrap;
  font-weight: 600;
}

.notice--warn {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  border-left: 3px solid var(--danger);
}

.checkout-actions {
  display: flex;
  gap: 10px;
  margin-top: 16px;
  flex-wrap: wrap;
}
</style>