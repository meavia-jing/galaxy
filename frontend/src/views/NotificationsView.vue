<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { ApiRequestError } from '@/api/http'
import { fetchNotifications } from '@/api/notifications'
import type { NotificationItem, PageResult } from '@/api/types'
import NotificationItemRow from '@/components/NotificationItem.vue'
import { useNotificationStore } from '@/stores/notifications'

/** 通知中心（I07-T04）：列表、未读数、单条已读、全部已读。 */

type Filter = '' | 'unread'

const FILTERS: Array<{ value: Filter; label: string }> = [
  { value: '', label: '全部' },
  { value: 'unread', label: '未读' },
]

const router = useRouter()
const store = useNotificationStore()

const activeFilter = ref<Filter>('')
const page = ref(1)
const result = ref<PageResult<NotificationItem> | null>(null)
const loading = ref(true)
const error = ref('')
const notice = ref('')
const actionError = ref('')
const busyId = ref('')
const markingAll = ref(false)

const totalPages = computed(() => {
  if (!result.value || result.value.total === 0) return 1
  return Math.max(1, Math.ceil(result.value.total / result.value.page_size))
})

/** 当前页未读条数；按钮可用性只看这一页，避免误以为「全部已读」能清空别的页。 */
const unreadOnPage = computed(
  () => (result.value?.items ?? []).filter((item) => !item.is_read).length,
)

/** 批量已读的截止 ID：必须是当前列表里的最大 ID，服务端只处理 `id <= through_id`。 */
const throughId = computed(() => {
  const ids = (result.value?.items ?? []).map((item) => Number.parseInt(item.id, 10))
  return ids.length ? Math.max(...ids) : 0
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
    // 列表与未读数同时刷新，两个数字都来自服务端，前端不互相推算。
    const [pageData] = await Promise.all([
      fetchNotifications({
        is_read: activeFilter.value === 'unread' ? false : undefined,
        page: page.value,
      }),
      store.fetchUnread(),
    ])
    result.value = pageData
  } catch (err) {
    error.value = describe(err, '通知加载失败，请稍后重试')
  } finally {
    loading.value = false
  }
}

async function pick(filter: Filter): Promise<void> {
  activeFilter.value = filter
  page.value = 1
  await load()
}

async function go(target: number): Promise<void> {
  if (target < 1 || target > totalPages.value || target === page.value) return
  page.value = target
  await load()
}

/** 单条已读：计数用服务端返回值覆盖，重复已读时提示「已是已读」。 */
async function readOne(item: NotificationItem): Promise<void> {
  if (item.is_read || busyId.value) return
  busyId.value = item.id
  actionError.value = ''
  notice.value = ''
  try {
    const outcome = await store.markRead(item.id)
    if (outcome.changed) notice.value = '已标记为已读。'
    await load()
  } catch (err) {
    actionError.value = describe(err, '标记已读失败，请稍后重试')
  } finally {
    busyId.value = ''
  }
}

/** 全部已读：只覆盖当前列表的最大 ID，之后新到的通知仍保持未读。 */
async function readAll(): Promise<void> {
  if (markingAll.value || throughId.value <= 0) return
  markingAll.value = true
  actionError.value = ''
  notice.value = ''
  try {
    const outcome = await store.markAllRead(throughId.value)
    notice.value = outcome.marked
      ? `已将 ${outcome.marked} 条通知标记为已读。`
      : '这些通知都已读过了。'
    await load()
  } catch (err) {
    actionError.value = describe(err, '批量已读失败，请稍后重试')
  } finally {
    markingAll.value = false
  }
}

/** 点开通知：先标已读（失败不拦截跳转），再按快照链接跳转。 */
async function open(item: NotificationItem): Promise<void> {
  if (!item.is_read) {
    try {
      await store.markRead(item.id)
      await load()
    } catch (err) {
      actionError.value = describe(err, '标记已读失败，仍为你打开详情')
    }
  }
  if (item.link) await router.push(item.link)
}

onMounted(load)
</script>

<template>
  <div class="container">
    <div class="section__head notif-head">
      <h2 class="section__title">通知中心</h2>
      <span class="section__hint" data-test="unread-count">
        未读 {{ store.unreadCount }} 条
      </span>
      <button
        class="btn notif-head__all"
        type="button"
        :disabled="markingAll || unreadOnPage === 0"
        @click="readAll"
      >
        {{ markingAll ? '处理中…' : '全部已读' }}
      </button>
    </div>

    <div class="toolbar">
      <button
        v-for="item in FILTERS"
        :key="item.value || 'all'"
        class="chip"
        :class="activeFilter === item.value ? 'chip--active' : ''"
        type="button"
        @click="pick(item.value)"
      >
        {{ item.label }}
      </button>
      <span class="section__hint">
        点开通知会跳转到对应订单或优惠券页，能否查看仍由目标页按登录身份判断
      </span>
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
        {{ activeFilter === 'unread' ? '没有未读通知，保持清爽。' : '还没有通知，订单与领券的进展会出现在这里。' }}
      </p>
    </div>

    <template v-else>
      <ul class="notif-list">
        <NotificationItemRow
          v-for="row in result.items"
          :key="row.id"
          :item="row"
          @open="open"
          @read="readOne"
        />
      </ul>

      <div v-if="totalPages > 1" class="pager">
        <button class="btn btn--ghost" type="button" :disabled="page <= 1" @click="go(page - 1)">
          上一页
        </button>
        <span>第 {{ page }} / {{ totalPages }} 页，共 {{ result.total }} 条</span>
        <button
          class="btn btn--ghost"
          type="button"
          :disabled="page >= totalPages"
          @click="go(page + 1)"
        >
          下一页
        </button>
      </div>
    </template>
  </div>
</template>

<style scoped>
.notif-head {
  margin-top: 26px;
  flex-wrap: wrap;
}

.notif-head__all {
  margin-left: auto;
}

.notif-list {
  margin: 0;
  padding: 0;
  list-style: none;
  display: grid;
  gap: 10px;
}
</style>
