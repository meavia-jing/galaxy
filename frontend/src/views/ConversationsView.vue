<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { fetchConversations } from '@/api/conversations'
import type { ConversationSummary } from '@/api/conversationTypes'
import { ApiRequestError } from '@/api/http'
import type { PageResult } from '@/api/types'
import ConversationCreatePanel from '@/components/ConversationCreatePanel.vue'
import { formatDateTime } from '@/utils/datetime'

/** 用户会话列表 + 发起会话入口（I09-T04）。 */

const router = useRouter()

const result = ref<PageResult<ConversationSummary> | null>(null)
const loading = ref(true)
const error = ref('')
const notice = ref('')
const page = ref(1)

const totalPages = computed(() => {
  if (!result.value || result.value.total === 0) return 1
  return Math.max(1, Math.ceil(result.value.total / result.value.page_size))
})

function describe(err: unknown, fallback: string): string {
  if (err instanceof ApiRequestError) return err.message || fallback
  if (err instanceof Error && err.message) return err.message
  return fallback
}

async function load(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    result.value = await fetchConversations({ page: page.value })
  } catch (err) {
    error.value = describe(err, '会话列表加载失败，请稍后重试')
  } finally {
    loading.value = false
  }
}

async function go(target: number): Promise<void> {
  if (target < 1 || target > totalPages.value || target === page.value) return
  page.value = target
  await load()
}

function openConversation(id: string): void {
  void router.push({ name: 'conversation-detail', params: { id } })
}

/** 从面板创建成功（或命中已有会话）后进入详情。 */
function handleOpen(id: string): void {
  notice.value = '已为你打开会话。'
  openConversation(id)
}

onMounted(load)
</script>

<template>
  <div class="container">
    <div class="section__head" style="margin-top: 26px">
      <h2 class="section__title">我的客服会话</h2>
      <span class="section__hint">按最近活动排序，未读数为客服回复你的条数</span>
    </div>

    <ConversationCreatePanel @open="handleOpen" />

    <p v-if="notice" class="notice" role="status">{{ notice }}</p>

    <div v-if="loading" class="panel skeleton" style="height: 180px" />

    <div v-else-if="error" class="empty">
      <p style="margin: 0 0 12px">{{ error }}</p>
      <button class="btn btn--ghost" type="button" @click="load()">重新加载</button>
    </div>

    <div v-else-if="!result || result.total === 0" class="empty">
      <p style="margin: 0">还没有会话，选一笔订单就能开始咨询。</p>
    </div>

    <template v-else>
      <ul class="conv-list">
        <li v-for="row in result.items" :key="row.id" class="panel conv-row">
          <button class="conv-row__main" type="button" @click="openConversation(row.id)">
            <div class="conv-row__left">
              <strong class="conv-row__order">{{ row.order.order_no }}</strong>
              <span class="conv-row__meta">{{ row.order.status_display }}</span>
              <span class="conv-row__meta">
                {{ row.last_message_at ? formatDateTime(row.last_message_at) : formatDateTime(row.created_at) }}
              </span>
            </div>
            <div class="conv-row__right">
              <span class="conv-row__status" :class="`conv-row__status--${row.status}`">
                {{ row.status_display }}
              </span>
              <span v-if="row.unread_count > 0" class="conv-row__badge" data-test="unread-badge">
                {{ row.unread_count }}
              </span>
            </div>
          </button>
        </li>
      </ul>

      <div v-if="totalPages > 1" class="conv-pager">
        <button class="btn btn--ghost" type="button" :disabled="page <= 1" @click="go(page - 1)">
          上一页
        </button>
        <span class="conv-row__meta">第 {{ page }} / {{ totalPages }} 页，共 {{ result.total }} 条</span>
        <button class="btn btn--ghost" type="button" :disabled="page >= totalPages" @click="go(page + 1)">
          下一页
        </button>
      </div>
    </template>
  </div>
</template>

<style scoped>
.conv-list {
  margin: 14px 0 0;
  padding: 0;
  list-style: none;
  display: grid;
  gap: 10px;
}

.conv-row {
  padding: 0;
}

.conv-row__main {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 14px;
  background: none;
  border: 0;
  font: inherit;
  color: inherit;
  text-align: left;
  cursor: pointer;
}

.conv-row__left {
  display: flex;
  align-items: baseline;
  gap: 10px;
  flex-wrap: wrap;
}

.conv-row__order {
  font-variant-numeric: tabular-nums;
}

.conv-row__meta {
  font-size: 12.5px;
  color: var(--muted);
}

.conv-row__right {
  display: flex;
  align-items: center;
  gap: 8px;
}

.conv-row__status {
  font-size: 12.5px;
  padding: 2px 10px;
  border-radius: 999px;
  background: #eef2ff;
  color: var(--brand);
}

.conv-row__status--active {
  background: #ecfdf5;
  color: #047857;
}

.conv-row__status--closed {
  background: #f3f4f6;
  color: var(--muted);
}

.conv-row__badge {
  min-width: 20px;
  padding: 0 6px;
  border-radius: 999px;
  background: var(--danger);
  color: #fff;
  font-size: 11.5px;
  font-weight: 700;
  line-height: 20px;
  text-align: center;
}

.conv-pager {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
  margin-top: 14px;
  flex-wrap: wrap;
}
</style>
