<script setup lang="ts">
import { formatPrice } from '@/api/types'
import type { QuoteLine } from '@/api/types'

/** 结算页的报价行列表；行金额一律取服务端返回值，前端不做乘加。 */
defineProps<{ lines: QuoteLine[] }>()

function lineLabel(attributes: Record<string, string>): string {
  const text = Object.entries(attributes || {})
    .map(([key, value]) => `${key}: ${value}`)
    .join(' / ')
  return text || '默认规格'
}
</script>

<template>
  <ul class="quote-lines">
    <li v-for="line in lines" :key="line.sku_id" class="quote-line">
      <div>
        <strong>{{ line.product_title }}</strong>
        <div class="quote-line__meta">{{ lineLabel(line.attributes) }} · ×{{ line.quantity }}</div>
        <div v-if="!line.available" class="error-text quote-line__meta">
          {{ line.unavailable_reason }}（不计入小计）
        </div>
      </div>
      <div class="quote-line__amount">¥{{ formatPrice(line.line_amount) }}</div>
    </li>
  </ul>
</template>

<style scoped>
.quote-lines {
  margin: 12px 0 0;
  padding: 0;
  list-style: none;
  display: grid;
  gap: 10px;
}

.quote-line {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--line, #eceff5);
  font-size: 14px;
}

.quote-line:last-child {
  border-bottom: none;
  padding-bottom: 0;
}

.quote-line__meta {
  font-size: 12.5px;
  color: var(--muted);
  margin-top: 3px;
}

.quote-line__amount {
  white-space: nowrap;
  font-weight: 600;
}
</style>
