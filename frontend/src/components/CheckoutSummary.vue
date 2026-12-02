<script setup lang="ts">
import { formatPrice } from '@/api/types'
import type { Quote } from '@/api/types'

/** 只负责把服务端报价摊开显示：本组件不做任何加减。 */
defineProps<{ quote: Quote }>()
</script>

<template>
  <dl class="sum">
    <div><dt>商品小计</dt><dd>¥{{ formatPrice(quote.subtotal) }}</dd></div>
    <div><dt>运费</dt><dd>¥{{ formatPrice(quote.shipping_amount) }}</dd></div>
    <div><dt>优惠</dt><dd>-¥{{ formatPrice(quote.discount_amount) }}</dd></div>
    <div class="sum__total">
      <dt>应付金额</dt><dd>¥{{ formatPrice(quote.payable_amount) }}</dd>
    </div>
  </dl>
  <p v-if="quote.coupon" class="sum__coupon">
    已选优惠券：{{ quote.coupon.template_name }}（券号 {{ quote.coupon.coupon_no }}）
  </p>
</template>

<style scoped>
.sum {
  margin: 0;
  display: grid;
  gap: 8px;
  font-size: 14px;
}

.sum div {
  display: flex;
  justify-content: space-between;
  gap: 12px;
}

.sum dt {
  color: var(--muted);
}

.sum dd {
  margin: 0;
}

.sum__total {
  padding-top: 10px;
  border-top: 1px solid var(--line, #eceff5);
  font-size: 16px;
  font-weight: 700;
}

.sum__total dd {
  color: var(--danger);
}

.sum__coupon {
  margin: 8px 0 0;
  font-size: 12.5px;
  color: var(--muted);
}
</style>
