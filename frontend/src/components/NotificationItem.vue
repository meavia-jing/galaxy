<script setup lang="ts">
import type { NotificationItem } from '@/api/types'
import { formatDateTime } from '@/utils/datetime'

/**
 * 单条通知的展示组件（I07-T04）。
 *
 * 只负责渲染与发事件；「点开后做什么」由通知中心决定
 * （先标已读再跳转，跳转后由目标页自己做权限校验）。
 */
defineProps<{ item: NotificationItem }>()

const emit = defineEmits<{
  open: [item: NotificationItem]
  read: [item: NotificationItem]
}>()
</script>

<template>
  <li class="notif" :class="{ 'notif--unread': !item.is_read }" :data-test="`notif-${item.id}`">
    <button type="button" class="notif__main" @click="emit('open', item)">
      <span class="notif__head">
        <span class="badge">{{ item.category_display }}</span>
        <strong class="notif__title">{{ item.title }}</strong>
        <span v-if="!item.is_read" class="notif__dot" data-test="unread-dot">未读</span>
      </span>
      <span class="notif__body">{{ item.body }}</span>
      <span class="notif__meta">
        {{ formatDateTime(item.created_at) }}
        <template v-if="item.order_no"> · 订单 {{ item.order_no }}</template>
        <template v-else-if="item.coupon_no"> · 券号 {{ item.coupon_no }}</template>
      </span>
    </button>
    <button
      v-if="!item.is_read"
      class="btn btn--ghost notif__action"
      type="button"
      @click="emit('read', item)"
    >
      标记已读
    </button>
  </li>
</template>

<style scoped>
.notif {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 14px;
  border: 1px solid var(--line);
  border-radius: 12px;
  background: #fff;
}

.notif--unread {
  border-color: #c7d7ff;
  background: #f8faff;
}

.notif__main {
  flex: 1 1 auto;
  min-width: 0;
  display: grid;
  gap: 5px;
  padding: 0;
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;
}

.notif__head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.notif__title {
  font-size: 15px;
}

.notif__dot {
  padding: 1px 7px;
  border-radius: 999px;
  background: rgba(229, 72, 77, 0.12);
  color: var(--danger);
  font-size: 11.5px;
  font-weight: 600;
}

.notif__body {
  color: var(--text);
  font-size: 13.5px;
  line-height: 1.55;
}

.notif__meta {
  color: var(--muted);
  font-size: 12.5px;
}

.notif__action {
  flex: 0 0 auto;
}
</style>
