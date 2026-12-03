<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import {
  claimSupportConversation,
  fetchSupportQueue,
} from '@/api/conversations'
import type { ConversationStatus, ConversationSummary } from '@/api/conversationTypes'
import { ApiRequestError } from '@/api/http'
import type { PageResult } from '@/api/types'
import { useAuthStore } from '@/stores/auth'
import { formatDateTime } from '@/utils/datetime'

/** 客服工作台：待领取队列 + 我的会话（I09-T04）。 */

type Tab = ConversationStatus

const TABS: Array<{ value: Tab; label: string }> = [
  { value: 'waiting', label: '待领取' },
  { value: 'active', label: '处理中' },
  { value: 'closed', label: '已关闭' },
]

const router = useRouter()
const auth = useAuthStore()

const activeTab = ref<Tab>('waiting')
const result = ref<PageResult<ConversationSummary> | null>(null)
const loading = ref(true)
const error = ref('')
const notice = ref('')
const actionError = ref('')
const claimingId = ref('')

const isAgent = computed(() => auth.user?.role === 'agent')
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
    result.value = await fetchSupportQueue({ status: activeTab.value })
  } catch (err) {
    error.value = describe(err, '队列加载失败，请稍后重试')
  } finally {
    loading.value = false
  }
}

async function pick(tab: Tab): Promise<void> {
  activeTab.value = tab
  actionError.value = ''
  notice.value = ''
  await load()
}

function openConversation(id: string): void {
  void router.push({ name: 'conversation-detail', params: { id } })
}

/** 领取：并发只有一个成功；输的一方提示并刷新队列，不会自动重试。 */
async function claim(row: ConversationSummary): Promise<void> {
  if (claimingId.value) return
  claimingId.value = row.id
  actionError.value = ''
  notice.value = ''
  try {
    const claimed = await claimSupportConversation(row.id)
    notice.value = claimed.changed
      ? `已领取订单 ${row.order.order_no} 的会话。`
      : '这条会话已在你的处理中列表。'
    openConversation(claimed.id)
  } catch (err) {
    actionError.value = describe(err, '领取失败，会话可能已被其他客服领取')
    await load()
  } finally {
    claimingId.value = ''
  }
}

onMounted(async () => {
  if (!isAgent.value) {
    loading.value = false
    return
  }
  await load()
})
</script>

<template>
  <div class="container" style="padding-top: 26px">
    <div class="section__head">
      <h2 class="section__title">客服工作台</h2>
      <span class="section__hint">待领取是公共池，处理中 / 已关闭只显示你领取的会话</span>
    </div>

    <div v-if="!isAgent" class="empty">
      <p style="margin: 0">客服工作台仅对客服角色开放。</p>
    </div>

    <template v-else>
      <div class="toolbar">
        <button
          v-for="tab in TABS"
          :key="tab.value"
          class="chip"
          :class="activeTab === tab.value ? 'chip--active' : ''"
          type="button"
          @click="pick(tab.value)"
        >
          {{ tab.label }}
        </button>
      </div>

      <p v-if="notice" class="notice" role="status">{{ notice }}</p>
      <p v-if="actionError" class="error-text" role="alert">{{ actionError }}</p>

      <div v-if="loading" class="panel skeleton" style="height: 180px" />

      <div v-else-if="error" class="empty">
        <p style="margin: 0 0 12px">{{ error }}</p>
        <button class="btn btn--ghost" type="button" @click="load()">重新加载</button>
      </div>

      <div v-else-if="!result || result.total === 0" class="empty">
        <p style="margin: 0">
          {{ activeTab === 'waiting' ? '暂时没有待领取会话。' : '这里还没有你的会话。' }}
        </p>
      </div>

      <template v-else>
        <ul class="work-list">
          <li v-for="row in result.items" :key="row.id" class="panel work-row">
            <div class="work-row__main">
              <div>
                <strong class="work-row__order">{{ row.order.order_no }}</strong>
                <div class="work-row__meta">
                  下单 {{ formatDateTime(row.order.created_at) }} ·
                  应付 ¥{{ row.order.payable_amount }} ·
                  创建 {{ formatDateTime(row.created_at) }}
                </div>
                <div class="work-row__meta">
                  关联客服：{{ row.assigned_agent || '尚未领取' }}
                  <span v-if="row.unread_count > 0"> · 未读 {{ row.unread_count }}</span>
                </div>
              </div>
              <div class="work-row__right">
                <button
                  v-if="row.status === 'waiting'"
                  class="btn"
                  type="button"
                  :disabled="claimingId === row.id"
                  data-test="claim-button"
                  @click="claim(row)"
                >
                  {{ claimingId === row.id ? '领取中…' : '领取' }}
                </button>
                <button
                  v-else
                  class="btn btn--ghost"
                  type="button"
                  @click="openConversation(row.id)"
                >
                  打开会话
                </button>
              </div>
            </div>
          </li>
        </ul>

        <div v-if="totalPages > 1" class="work-pager">
          <span class="work-row__meta">
            第 {{ result.page }} / {{ totalPages }} 页，共 {{ result.total }} 条
          </span>
        </div>
      </template>
    </template>
  </div>
</template>

<style scoped>
.work-list {
  margin: 14px 0 0;
  padding: 0;
  list-style: none;
  display: grid;
  gap: 10px;
}

.work-row {
  padding: 14px;
}

.work-row__main {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.work-row__order {
  font-variant-numeric: tabular-nums;
}

.work-row__meta {
  font-size: 12.5px;
  color: var(--muted);
  margin-top: 4px;
}

.work-row__right {
  display: flex;
  gap: 8px;
  align-items: center;
}

.work-pager {
  display: flex;
  justify-content: center;
  margin-top: 14px;
}
</style>
