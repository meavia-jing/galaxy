import { getCurrentInstance, onBeforeUnmount, ref, type Ref } from 'vue'

import { fetchConversationMessages } from '@/api/conversations'
import type { ConversationMessage } from '@/api/conversationTypes'
import { ApiRequestError } from '@/api/http'

/**
 * 会话消息轮询（I09-T04）。
 *
 * 口径（`docs/plans/I09.md` §3.3，逐条对应验收清单）：
 *
 * * 间隔 **5 秒**，按 `after_id` 只拉新增，不重拉全量；
 * * 页面隐藏（`visibilityState === "hidden"`）立刻停表，回到前台**立即补拉一次**
 *   再恢复 5 秒节奏，断网期间错过的消息不会丢；
 * * 网络失败退避 **5 → 10 → 20 → 30 秒封顶**，成功后重置为 5 秒；
 * * 以消息 `id` 为键合并，重复返回的同一 `id` 不重复插入。
 *
 * 发送失败**不自动重发**：自动重发会让「服务端其实写成功了」变成两条，
 * 草稿留在输入框由用户决定。
 */

export const POLL_INTERVAL_MS = 5_000

/** 失败次数 → 下一次等待时长（毫秒）；下标即「连续失败次数 - 1」。 */
export const BACKOFF_STEPS_MS = [5_000, 10_000, 20_000, 30_000] as const

export function backoffDelay(failures: number): number {
  if (failures <= 0) return POLL_INTERVAL_MS
  const index = Math.min(failures, BACKOFF_STEPS_MS.length) - 1
  return BACKOFF_STEPS_MS[index]
}

/**
 * 合并增量消息：按数字 `id` 去重 + 升序。
 *
 * 用 `id` 而不是 `client_message_id`：轮询回来的是服务端顺序，
 * 临时项由发送方自己替换，合并函数只负责「同一 id 只留一条」。
 */
export function mergeMessages(
  existing: ConversationMessage[],
  incoming: ConversationMessage[],
): ConversationMessage[] {
  const byId = new Map<string, ConversationMessage>()
  for (const row of existing) byId.set(row.id, row)
  for (const row of incoming) byId.set(row.id, row)
  return [...byId.values()].sort((a, b) => Number(a.id) - Number(b.id))
}

function describe(err: unknown): string {
  if (err instanceof ApiRequestError) return err.message || '消息同步失败'
  if (err instanceof Error && err.message) return err.message
  return '消息同步失败'
}

export interface UseMessagePollingOptions {
  /** 单页拉取上限，默认 50（服务端默认值），上限 100。 */
  pageSize?: number
  /** 积压时连续补拉的次数上限，避免服务端不前进时死循环。 */
  maxCatchUpRounds?: number
}

export function useMessagePolling(
  conversationId: Ref<string> | string,
  options: UseMessagePollingOptions = {},
) {
  const pageSize = options.pageSize ?? 50
  const maxRounds = options.maxCatchUpRounds ?? 10

  const messages = ref<ConversationMessage[]>([])
  const afterId = ref(0)
  const error = ref('')
  const failures = ref(0)
  const polling = ref(false)
  const active = ref(false)

  let timer: ReturnType<typeof setTimeout> | null = null
  let inFlight = false
  let disposed = false

  function currentId(): string {
    return typeof conversationId === 'string' ? conversationId : conversationId.value
  }

  function isHidden(): boolean {
    return typeof document !== 'undefined' && document.visibilityState === 'hidden'
  }

  function clearTimer(): void {
    if (timer !== null) {
      clearTimeout(timer)
      timer = null
    }
  }

  function schedule(delay: number): void {
    clearTimer()
    if (!active.value || disposed) return
    timer = setTimeout(() => {
      timer = null
      void tick()
    }, delay)
  }

  async function pullOnce(): Promise<boolean> {
    const page = await fetchConversationMessages(currentId(), {
      after_id: afterId.value,
      limit: pageSize,
    })
    messages.value = mergeMessages(messages.value, page.items)
    const next = Number.parseInt(page.next_after_id, 10)
    if (Number.isFinite(next) && next > afterId.value) afterId.value = next
    return page.has_more
  }

  /** 拉一轮：积压时连续补拉，成功重置退避，失败计入退避。 */
  async function tick(): Promise<void> {
    if (inFlight || !active.value || disposed) return
    if (isHidden()) {
      // 隐藏就彻底停表：回到前台由 visibilitychange 立即补拉。
      clearTimer()
      return
    }
    inFlight = true
    polling.value = true
    try {
      let hasMore = await pullOnce()
      let rounds = 1
      while (hasMore && rounds < maxRounds && active.value && !disposed) {
        hasMore = await pullOnce()
        rounds += 1
      }
      failures.value = 0
      error.value = ''
    } catch (err) {
      failures.value += 1
      error.value = describe(err)
    } finally {
      inFlight = false
      polling.value = false
      schedule(backoffDelay(failures.value))
    }
  }

  function handleVisibilityChange(): void {
    if (!active.value) return
    if (isHidden()) {
      clearTimer()
      return
    }
    // 回到前台：立刻补拉一次（不等满 5 秒），之后由 tick 自己续上节奏。
    clearTimer()
    void tick()
  }

  /** 开始轮询：立刻拉一次，然后按 5 秒 / 退避节奏继续。 */
  function start(): void {
    if (active.value || disposed) return
    active.value = true
    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', handleVisibilityChange)
    }
    void tick()
  }

  /** 停止轮询并解绑监听（离开详情页 / 组件卸载时调用）。 */
  function stop(): void {
    active.value = false
    clearTimer()
    if (typeof document !== 'undefined') {
      document.removeEventListener('visibilitychange', handleVisibilityChange)
    }
  }

  /** 错误态的「重试」按钮：跳过等待，立即再拉一次。 */
  function retryNow(): void {
    if (!active.value) return
    clearTimer()
    void tick()
  }

  if (getCurrentInstance()) {
    onBeforeUnmount(() => {
      disposed = true
      stop()
    })
  }

  return {
    messages,
    afterId,
    error,
    failures,
    polling,
    active,
    start,
    stop,
    retryNow,
    /** 测试与「发完消息立刻刷新」共用：直接拉一轮。 */
    refresh: tick,
  }
}
