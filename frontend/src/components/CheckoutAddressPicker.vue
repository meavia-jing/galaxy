<script setup lang="ts">
import type { Address } from '@/api/types'

defineProps<{ addresses: Address[]; modelValue: string }>()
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
    <p v-if="!addresses.length" class="picker-hint">
      还没有收货地址，<RouterLink :to="{ name: 'addresses' }">先去添加一个</RouterLink>。
    </p>
    <div v-else class="picker-list">
      <label v-for="address in addresses" :key="address.id" class="picker-item">
        <input
          :checked="modelValue === address.id"
          type="radio"
          name="checkout-address"
          :value="address.id"
          @change="pick(address.id)"
        />
        <span>
          <strong>{{ address.recipient }}</strong>
          <span class="picker-item__phone">{{ address.phone }}</span>
          <span v-if="address.is_default" class="badge">默认</span>
          <br />
          <span class="picker-item__text">
            {{ address.province }}{{ address.city }}{{ address.district }}{{ address.detail }}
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
