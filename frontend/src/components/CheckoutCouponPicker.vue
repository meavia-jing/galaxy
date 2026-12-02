<script setup lang="ts">
import { formatPrice } from '@/api/types'
import type { Coupon } from '@/api/types'

/**
 * 结算页选券：可用性只看服务端 `usable`，不可用原因原样展示。
 * 组件不做门槛判断，也不自行算优惠金额。
 */
defineProps<{ options: Coupon[]; modelValue: string }>()
const emit = defineEmits<{
  (event: 'update:modelValue', value: string): void
  (event: 'change'): void
}>()

function pick(value: string): void {
  emit('update:modelValue', value)
  emit('change')
}
</script>

<template>
  <div>
    <p v-if="!options.length" class="picker-hint">
      当前订单没有可用优惠券，<RouterLink :to="{ name: 'coupons' }">去领一张</RouterLink>。
    </p>
    <div v-else class="picker-list">
      <label class="picker-item">
        <input
          :checked="modelValue === ''"
          type="radio"
          name="checkout-coupon"
          value=""
          @change="pick('')"
        />
        <span>不使用优惠券</span>
      </label>
      <label
        v-for="coupon in options"
        :key="coupon.id"
        class="picker-item"
        :class="{ 'picker-item--disabled': !coupon.usable }"
      >
        <input
          :checked="modelValue === coupon.id"
          type="radio"
          name="checkout-coupon"
          :value="coupon.id"
          :disabled="!coupon.usable"
          @change="pick(coupon.id)"
        />
        <span>
          <strong>{{ coupon.template_name }}</strong>
          <span class="picker-item__phone">
            减 ¥{{ formatPrice(coupon.discount_amount) }} · 满
            {{ formatPrice(coupon.min_spend) }} 元可用
          </span>
          <br />
          <span class="picker-item__text">
            <template v-if="coupon.unusable_reason" data-test="coupon-reason">
              {{ coupon.unusable_reason }}
            </template>
            <template v-else>本单可优惠 ¥{{ formatPrice(coupon.discount_preview) }}</template>
          </span>
        </span>
      </label>
    </div>
  </div>
</template>

<style scoped>
.picker-hint {
  margin: 10px 0 0;
  font-size: 13px;
  color: var(--muted);
}

.picker-list {
  display: grid;
  gap: 10px;
  margin-top: 12px;
}

.picker-item {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  font-size: 14px;
  cursor: pointer;
}

.picker-item--disabled {
  cursor: not-allowed;
  opacity: 0.65;
}

.picker-item__phone {
  margin-left: 8px;
  color: var(--muted);
  font-size: 13px;
}

.picker-item__text {
  font-size: 13px;
  color: var(--muted);
  line-height: 1.6;
}
</style>
