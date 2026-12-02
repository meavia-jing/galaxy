<script setup lang="ts">
import { formatPrice } from '@/api/types'
import type { OrderItemSnapshot } from '@/api/types'

/** 订单快照面板：商品行 + 金额小结，数据全部来自下单当时的副本。 */
defineProps<{
  items: OrderItemSnapshot[]
  subtotal: string
  shippingAmount: string
  discountAmount: string
  payableAmount: string
  couponNo?: string
  couponTitle?: string
}>()

function lineLabel(attributes: Record<string, string>): string {
  const text = Object.entries(attributes || {})
    .map(([key, value]) => `${key}: ${value}`)
    .join(' / ')
  return text || '默认规格'
}
</script>

<template>
  <section class="panel snapshot">
    <h3 class="snapshot__title">商品快照</h3>
    <ul class="snapshot__lines">
      <li v-for="item in items" :key="item.id" class="snapshot__line">
        <div>
          <strong>{{ item.product_title }}</strong>
          <div class="snapshot__meta">{{ lineLabel(item.attributes) }} · {{ item.sku_code }}</div>
        </div>
        <div class="snapshot__amount">
          ¥{{ formatPrice(item.unit_price) }} × {{ item.quantity }}
          <div class="snapshot__meta">¥{{ formatPrice(item.line_amount) }}</div>
        </div>
      </li>
    </ul>

    <dl class="snapshot__money">
      <div><dt>商品小计</dt><dd>¥{{ formatPrice(subtotal) }}</dd></div>
      <div><dt>运费</dt><dd>¥{{ formatPrice(shippingAmount) }}</dd></div>
      <div><dt>优惠</dt><dd>-¥{{ formatPrice(discountAmount) }}</dd></div>
      <div class="snapshot__total"><dt>应付</dt><dd>¥{{ formatPrice(payableAmount) }}</dd></div>
    </dl>
    <p v-if="couponTitle || couponNo" class="snapshot__meta" data-test="order-coupon">
      优惠券：{{ couponTitle || '优惠券' }}<template v-if="couponNo"> · {{ couponNo }}</template>
    </p>
    <p class="snapshot__meta">
      以上标题、规格与单价都是下单当时的快照，之后商品改价改名不会回溯。
    </p>
  </section>
</template>

<style scoped>
.snapshot {
  margin-top: 14px;
}

.snapshot__title {
  margin: 0 0 10px;
  font-size: 16px;
}

.snapshot__meta {
  font-size: 12.5px;
  color: var(--muted);
  margin: 4px 0 0;
}

.snapshot__lines {
  margin: 0;
  padding: 0;
  list-style: none;
  display: grid;
  gap: 10px;
}

.snapshot__line {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--line, #eceff5);
  font-size: 14px;
}

.snapshot__line:last-child {
  border-bottom: none;
  padding-bottom: 0;
}

.snapshot__amount {
  text-align: right;
  white-space: nowrap;
  font-weight: 600;
}

.snapshot__money {
  margin: 14px 0 0;
  display: grid;
  gap: 6px;
  font-size: 14px;
}

.snapshot__money div {
  display: flex;
  justify-content: space-between;
}

.snapshot__money dt {
  color: var(--muted);
}

.snapshot__money dd {
  margin: 0;
  font-variant-numeric: tabular-nums;
}

.snapshot__total {
  border-top: 1px solid var(--line, #eceff5);
  padding-top: 8px;
  font-weight: 700;
}
</style>
