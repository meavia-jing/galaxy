<script setup lang="ts">
import { computed, onMounted, onUnmounted, watch } from 'vue'
import { useRouter } from 'vue-router'

import { useAuthStore } from '@/stores/auth'
import { useNotificationStore } from '@/stores/notifications'

const auth = useAuthStore()
const notifications = useNotificationStore()
const router = useRouter()

/**
 * 未读数轮询间隔。消费任务是服务端每分钟跑一次，30s 足够接近实时，
 * 又不会把一个只想看看商品页的标签页变成请求发生器。
 */
const POLL_INTERVAL_MS = 30_000

const greeting = computed(() =>
  auth.displayName ? `你好，${auth.displayName}` : '',
)

/** 徽标超过 99 显示 99+，避免头部被长数字挤变形。 */
const badgeText = computed(() =>
  notifications.unreadCount > 99 ? '99+' : String(notifications.unreadCount),
)

let pollTimer: ReturnType<typeof setInterval> | null = null

function stopPolling(): void {
  if (pollTimer !== null) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

/** 已登录才拉未读数；未登录时一次请求都不发。 */
function refreshUnread(): void {
  if (auth.isLoggedIn) void notifications.fetchUnread()
}

/**
 * 页面在后台时跳过这一轮——看不见的徽标不值得耗电和流量；
 * 切回前台由 `visibilitychange` 立即补拉，不用等满一个周期。
 */
function startPolling(): void {
  stopPolling()
  pollTimer = setInterval(() => {
    if (document.hidden) return
    refreshUnread()
  }, POLL_INTERVAL_MS)
}

function handleVisibilityChange(): void {
  if (!document.hidden) refreshUnread()
}

// 登录态变化：登录后立刻拉一次并开始轮询，退出时停表并清零，
// 避免同一个浏览器里下一个账号看到上一个账号的徽标。
watch(
  () => auth.isLoggedIn,
  (loggedIn) => {
    if (loggedIn) {
      refreshUnread()
      startPolling()
    } else {
      stopPolling()
      notifications.reset()
    }
  },
)

onMounted(() => {
  document.addEventListener('visibilitychange', handleVisibilityChange)
  if (auth.isLoggedIn) {
    refreshUnread()
    startPolling()
  }
})

onUnmounted(() => {
  document.removeEventListener('visibilitychange', handleVisibilityChange)
  stopPolling()
})

async function handleLogout() {
  await auth.logout()
  router.push({ name: 'home' })
}
</script>

<template>
  <header class="site-header">
    <div class="container site-header__bar">
      <RouterLink to="/" class="logo">
        <span class="logo__mark">云</span>
        <span>云集商城</span>
      </RouterLink>

      <nav class="nav">
        <RouterLink to="/">首页</RouterLink>
        <RouterLink to="/products">全部商品</RouterLink>
        <RouterLink to="/cart">购物车</RouterLink>
        <RouterLink to="/coupons">优惠券</RouterLink>
        <RouterLink to="/orders">我的订单</RouterLink>
        <RouterLink v-if="auth.isLoggedIn" to="/conversations">客服会话</RouterLink>
        <RouterLink
          v-if="auth.isLoggedIn && auth.user?.role === 'agent'"
          to="/support/workbench"
        >
          客服工作台
        </RouterLink>
        <RouterLink to="/payments">交易记录</RouterLink>
        <RouterLink v-if="auth.isLoggedIn" to="/notifications" class="nav__notif">
          通知
          <span
            v-if="notifications.unreadCount > 0"
            class="nav__badge"
            data-test="notif-badge"
          >{{ badgeText }}</span>
        </RouterLink>
        <RouterLink to="/pages/help">帮助中心</RouterLink>
      </nav>

      <div class="header-actions">
        <template v-if="auth.isLoggedIn">
          <span style="color: var(--muted)">{{ greeting }}</span>
          <RouterLink to="/account" class="btn btn--ghost">个人中心</RouterLink>
          <button class="btn" type="button" @click="handleLogout">退出</button>
        </template>
        <template v-else>
          <RouterLink to="/login" class="btn btn--ghost">登录</RouterLink>
          <RouterLink to="/register" class="btn">注册</RouterLink>
        </template>
      </div>
    </div>
  </header>
</template>

<style scoped>
.nav__notif {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.nav__badge {
  display: inline-block;
  min-width: 18px;
  padding: 0 5px;
  border-radius: 999px;
  background: var(--danger);
  color: #fff;
  font-size: 11px;
  font-weight: 700;
  line-height: 18px;
  text-align: center;
}
</style>
