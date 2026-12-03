import { flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'

const mocks = vi.hoisted(() => ({
  fetchConversationMessages: vi.fn(),
}))

vi.mock('@/api/conversations', () => ({
  ...mocks,
}))

import type { ConversationMessage } from '@/api/conversationTypes'
import { ApiRequestError } from '@/api/http'
import {
  BACKOFF_STEPS_MS,
  POLL_INTERVAL_MS,
  backoffDelay,
  mergeMessages,
  useMessagePolling,
} from '@/composables/useMessagePolling'

function message(id: number, overrides: Partial<ConversationMessage> = {}): ConversationMessage {
  return {
    id: String(id),
    conversation_id: '7',
    sender_role: 'user',
    sender_display: '买家',
    body: `第 ${id} 条`,
    is_mine: true,
    created_at: '2026-12-03T02:00:00Z',
    ...overrides,
  }
}

function page(ids: number[], nextAfter: number, hasMore = false) {
  return {
    items: ids.map((id) => message(id)),
    next_after_id: String(nextAfter),
    has_more: hasMore,
  }
}

/**
 * jsdom 的 `document.visibilityState` 是只读的，直接 `spyOn` 会让 getter 自己调自己
 * （tinyspy 递归爆栈）。这里改成可配置的 own property，改状态后再派发事件。
 */
let visibility: DocumentVisibilityState = 'visible'

function setVisibility(next: DocumentVisibilityState): void {
  visibility = next
  document.dispatchEvent(new Event('visibilitychange'))
}

beforeEach(() => {
  vi.useFakeTimers()
  visibility = 'visible'
  Object.defineProperty(document, 'visibilityState', {
    configurable: true,
    get: () => visibility,
  })
  mocks.fetchConversationMessages.mockReset().mockResolvedValue(page([], 0))
})

afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
  delete (document as unknown as { visibilityState?: DocumentVisibilityState }).visibilityState
})

describe('mergeMessages', () => {
  it('[UNIT-FE-124][I09-T04] 以 id 为键去重并按数字 id 升序，重复返回不重复插入', () => {
    const merged = mergeMessages(
      [message(3, { body: '旧' }), message(1)],
      [message(3, { body: '新' }), message(10)],
    )
    expect(merged.map((row) => row.id)).toEqual(['1', '3', '10'])
    // 同一 id 以后到的为准：轮询拿到的是服务端最终版。
    expect(merged.find((row) => row.id === '3')?.body).toBe('新')
  })
})

describe('backoffDelay', () => {
  it('[UNIT-FE-125][I09-T04] 退避 5→10→20→30 秒封顶，成功后回到 5 秒', () => {
    expect(backoffDelay(0)).toBe(POLL_INTERVAL_MS)
    expect(BACKOFF_STEPS_MS).toEqual([5_000, 10_000, 20_000, 30_000])
    expect(backoffDelay(1)).toBe(5_000)
    expect(backoffDelay(2)).toBe(10_000)
    expect(backoffDelay(3)).toBe(20_000)
    expect(backoffDelay(4)).toBe(30_000)
    expect(backoffDelay(99)).toBe(30_000)
  })
})

describe('useMessagePolling', () => {
  it('[UNIT-FE-126][I09-T04] 启动立即拉一次，之后每 5 秒按 after_id 增量拉取', async () => {
    mocks.fetchConversationMessages
      .mockResolvedValueOnce(page([1, 2], 2))
      .mockResolvedValueOnce(page([3], 3))

    const polling = useMessagePolling('7')
    polling.start()
    await flushPromises()

    expect(mocks.fetchConversationMessages).toHaveBeenCalledTimes(1)
    expect(mocks.fetchConversationMessages).toHaveBeenLastCalledWith('7', {
      after_id: 0,
      limit: 50,
    })
    expect(polling.messages.value.map((row) => row.id)).toEqual(['1', '2'])
    expect(polling.afterId.value).toBe(2)

    await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS - 1)
    expect(mocks.fetchConversationMessages).toHaveBeenCalledTimes(1)

    await vi.advanceTimersByTimeAsync(1)
    expect(mocks.fetchConversationMessages).toHaveBeenLastCalledWith('7', {
      after_id: 2,
      limit: 50,
    })
    expect(polling.messages.value.map((row) => row.id)).toEqual(['1', '2', '3'])

    polling.stop()
  })

  it('[UNIT-FE-127][I09-T04] has_more 时立刻补拉，不睡满一个周期', async () => {
    mocks.fetchConversationMessages
      .mockResolvedValueOnce(page([1], 1, true))
      .mockResolvedValueOnce(page([2], 2, false))

    const polling = useMessagePolling('7')
    polling.start()
    await flushPromises()

    expect(mocks.fetchConversationMessages).toHaveBeenCalledTimes(2)
    expect(polling.messages.value.map((row) => row.id)).toEqual(['1', '2'])
    polling.stop()
  })

  it('[UNIT-FE-128][I09-T04] 网络失败进错误态并按退避重试，成功后清零', async () => {
    mocks.fetchConversationMessages
      .mockRejectedValueOnce(new ApiRequestError({ code: 'NETWORK_ERROR', message: '网络异常' }))
      .mockResolvedValueOnce(page([1], 1))

    const polling = useMessagePolling('7')
    polling.start()
    await flushPromises()

    expect(polling.failures.value).toBe(1)
    expect(polling.error.value).toBe('网络异常')
    expect(polling.messages.value).toHaveLength(0)

    // 第一次失败等 5 秒；成功后退避归零。
    await vi.advanceTimersByTimeAsync(5_000)
    expect(mocks.fetchConversationMessages).toHaveBeenCalledTimes(2)
    expect(polling.failures.value).toBe(0)
    expect(polling.error.value).toBe('')
    expect(polling.messages.value.map((row) => row.id)).toEqual(['1'])

    await vi.advanceTimersByTimeAsync(5_000 - 1)
    expect(mocks.fetchConversationMessages).toHaveBeenCalledTimes(2)
    polling.stop()
  })

  it('[UNIT-FE-129][I09-T04] 连续失败按 5/10/20 递增等待，30 秒封顶', async () => {
    const error = new ApiRequestError({ code: 'NETWORK_ERROR', message: '网络异常' })
    mocks.fetchConversationMessages.mockRejectedValue(error)

    const polling = useMessagePolling('7')
    polling.start()
    await flushPromises()
    expect(mocks.fetchConversationMessages).toHaveBeenCalledTimes(1)

    await vi.advanceTimersByTimeAsync(5_000)
    expect(mocks.fetchConversationMessages).toHaveBeenCalledTimes(2)
    // 第二次失败后退避 10 秒。
    await vi.advanceTimersByTimeAsync(9_999)
    expect(mocks.fetchConversationMessages).toHaveBeenCalledTimes(2)
    await vi.advanceTimersByTimeAsync(1)
    expect(mocks.fetchConversationMessages).toHaveBeenCalledTimes(3)

    // 第三次失败后等 20 秒、第四次后 30 秒封顶。
    await vi.advanceTimersByTimeAsync(19_999)
    expect(mocks.fetchConversationMessages).toHaveBeenCalledTimes(3)
    await vi.advanceTimersByTimeAsync(1)
    expect(mocks.fetchConversationMessages).toHaveBeenCalledTimes(4)
    await vi.advanceTimersByTimeAsync(29_999)
    expect(mocks.fetchConversationMessages).toHaveBeenCalledTimes(4)
    await vi.advanceTimersByTimeAsync(1)
    expect(mocks.fetchConversationMessages).toHaveBeenCalledTimes(5)

    polling.stop()
  })

  it('[UNIT-FE-130][I09-T04] 页面隐藏停表，回到前台立即补拉一次再恢复 5 秒节奏', async () => {
    mocks.fetchConversationMessages
      .mockResolvedValueOnce(page([1], 1))
      .mockResolvedValueOnce(page([2], 2))

    const polling = useMessagePolling('7')
    polling.start()
    await flushPromises()
    expect(mocks.fetchConversationMessages).toHaveBeenCalledTimes(1)

    // 隐藏：定时器被清掉，即使过很久也不会请求。
    setVisibility('hidden')
    await vi.advanceTimersByTimeAsync(60_000)
    expect(mocks.fetchConversationMessages).toHaveBeenCalledTimes(1)

    // 回到前台：立刻补拉，不用等 5 秒。
    setVisibility('visible')
    await flushPromises()
    expect(mocks.fetchConversationMessages).toHaveBeenCalledTimes(2)
    expect(polling.messages.value.map((row) => row.id)).toEqual(['1', '2'])

    polling.stop()
  })

  it('[UNIT-FE-131][I09-T04] stop 之后不再请求；同一会话重复 start 不叠加定时器', async () => {
    const polling = useMessagePolling(ref('7'))
    polling.start()
    polling.start()
    await flushPromises()
    expect(mocks.fetchConversationMessages).toHaveBeenCalledTimes(1)

    polling.stop()
    await vi.advanceTimersByTimeAsync(60_000)
    expect(mocks.fetchConversationMessages).toHaveBeenCalledTimes(1)
    expect(polling.active.value).toBe(false)
  })
})
