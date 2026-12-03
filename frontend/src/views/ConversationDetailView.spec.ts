import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { ref } from 'vue'

import type { ConversationSummary } from '@/api/conversationTypes'
import { ApiRequestError } from '@/api/http'

const mocks = vi.hoisted(() => ({
  fetchConversation: vi.fn(),
  sendConversationMessage: vi.fn(),
  markConversationRead: vi.fn(),
  closeConversation: vi.fn(),
  start: vi.fn(),
  retryNow: vi.fn(),
}))

// 用真实 ref：详情页 watch 的是 `messages.value.length`，普通对象不会触发。
const pollingState = {
  messages: ref<unknown[]>([]),
  pollError: ref(''),
  pollInFlight: ref(false),
}

vi.mock('@/api/conversations', () => ({
  fetchConversation: mocks.fetchConversation,
  sendConversationMessage: mocks.sendConversationMessage,
  markConversationRead: mocks.markConversationRead,
  closeConversation: mocks.closeConversation,
}))

vi.mock('@/composables/useMessagePolling', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/composables/useMessagePolling')>()
  return {
    ...actual,
    useMessagePolling: () => ({
      messages: pollingState.messages,
      error: pollingState.pollError,
      polling: pollingState.pollInFlight,
      start: mocks.start,
      retryNow: mocks.retryNow,
    }),
  }
})

import ConversationDetailView from '@/views/ConversationDetailView.vue'

/** 会话详情（I09-T04）：轮询启动、已读、发送失败保留草稿、关闭、只读与终态。 */

function conversation(overrides: Partial<ConversationSummary> = {}): ConversationSummary {
  return {
    id: '5',
    status: 'active',
    status_display: '处理中',
    viewer_role: 'user',
    order: {
      order_no: '20261203000000CC0003',
      status: 'completed',
      status_display: '已完成',
      created_at: '2026-12-02T04:00:00Z',
      payable_amount: '56.00',
    },
    assigned_agent: '客服小林',
    unread_count: 2,
    last_message_at: '2026-12-03T04:10:00Z',
    created_at: '2026-12-03T04:00:00Z',
    claimed_at: '2026-12-03T04:05:00Z',
    closed_at: null,
    ...overrides,
  }
}

function message(id: number, overrides: Record<string, unknown> = {}) {
  return {
    id: String(id),
    conversation_id: '5',
    sender_role: 'agent',
    sender_display: '客服小林',
    body: `第 ${id} 条`,
    is_mine: false,
    created_at: '2026-12-03T04:10:00Z',
    ...overrides,
  }
}

async function mountView() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/conversations', name: 'conversations', component: { template: '<div />' } },
      { path: '/conversations/:id', name: 'conversation-detail', component: { template: '<div />' } },
    ],
  })
  await router.push({ name: 'conversation-detail', params: { id: '5' } })
  await router.isReady()
  const wrapper = mount(ConversationDetailView, {
    props: { id: '5' },
    global: { plugins: [router] },
  })
  // 多个用例共享同一份轮询 ref，旧组件不卸载会跟着新数据触发已读，
  // 这里统一记住最后一个实例，afterEach 卸载。
  mounted = wrapper
  await flushPromises()
  return wrapper
}

let mounted: Awaited<ReturnType<typeof mount>> | null = null

afterEach(() => {
  mounted?.unmount()
  mounted = null
})

beforeEach(() => {
  pollingState.messages.value = []
  pollingState.pollError.value = ''
  pollingState.pollInFlight.value = false
  mocks.fetchConversation.mockReset().mockResolvedValue(conversation())
  mocks.sendConversationMessage.mockReset()
  mocks.markConversationRead.mockReset().mockResolvedValue({
    last_read_message_id: 0,
    unread_count: 0,
    changed: true,
  })
  mocks.closeConversation.mockReset()
  mocks.start.mockReset()
  mocks.retryNow.mockReset()
})

describe('ConversationDetailView', () => {
  it('[UNIT-FE-154][I09-T04] 加载详情后启动轮询，并展示订单与客服信息', async () => {
    const wrapper = await mountView()

    expect(mocks.fetchConversation).toHaveBeenCalledWith('5')
    expect(mocks.start).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('20261203000000CC0003')
    expect(wrapper.text()).toContain('客服小林')
  })

  it('[UNIT-FE-155][I09-T04] 详情加载失败不启动轮询，并给返回入口', async () => {
    mocks.fetchConversation.mockRejectedValue(
      new ApiRequestError({ code: 'CONVERSATION_NOT_FOUND', message: '会话不存在' }),
    )
    const wrapper = await mountView()

    expect(wrapper.text()).toContain('会话不存在')
    expect(mocks.start).not.toHaveBeenCalled()
  })

  it('[UNIT-FE-156][I09-T04] 消息到达后把游标推进到最后一条，并回写未读数', async () => {
    mocks.markConversationRead.mockResolvedValue({
      last_read_message_id: 9,
      unread_count: 0,
      changed: true,
    })
    const wrapper = await mountView()

    pollingState.messages.value = [message(8), message(9)]
    await flushPromises()

    expect(mocks.markConversationRead).toHaveBeenCalledWith('5', 9)
    expect((wrapper.vm as unknown as { conversation: ConversationSummary }).conversation.unread_count).toBe(0)
  })

  it('[UNIT-FE-157][I09-T04] 已读推进失败不打断阅读，不弹出错误', async () => {
    mocks.markConversationRead.mockRejectedValue(
      new ApiRequestError({ code: 'CURSOR_NOT_ADVANCING', message: '已读位置不能后退' }),
    )
    const wrapper = await mountView()

    pollingState.messages.value = [message(3)]
    await flushPromises()

    expect(wrapper.text()).not.toContain('已读位置不能后退')
    expect(wrapper.find('[data-test="message-row"]').exists()).toBe(true)
  })

  it('[UNIT-FE-158][I09-T04] 发送成功合并进列表并清空草稿', async () => {
    mocks.sendConversationMessage.mockResolvedValue({
      ...message(11),
      is_mine: true,
      deduplicated: false,
    })
    const wrapper = await mountView()

    await wrapper.get('[data-test="composer-input"]').setValue('你好')
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(mocks.sendConversationMessage).toHaveBeenCalledWith('5', '你好', expect.any(String))
    expect((wrapper.get('[data-test="composer-input"]').element as HTMLTextAreaElement).value).toBe('')
    expect(wrapper.text()).toContain('第 11 条')
  })

  it('[UNIT-FE-159][I09-T04] 发送失败保留草稿并提示，不自动重发', async () => {
    mocks.sendConversationMessage.mockRejectedValue(
      new ApiRequestError({ code: 'NETWORK_ERROR', message: '网络异常' }),
    )
    const wrapper = await mountView()

    await wrapper.get('[data-test="composer-input"]').setValue('重要内容')
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(mocks.sendConversationMessage).toHaveBeenCalledTimes(1)
    expect((wrapper.get('[data-test="composer-input"]').element as HTMLTextAreaElement).value).toBe('重要内容')
    expect(wrapper.text()).toContain('草稿已保留')
  })

  it('[UNIT-FE-160][I09-T04] 关闭会话后隐藏输入框并按 changed 给不同提示', async () => {
    mocks.closeConversation.mockResolvedValue({
      ...conversation({ status: 'closed', status_display: '已关闭', closed_at: '2026-12-03T05:00:00Z' }),
      changed: true,
    })
    const wrapper = await mountView()

    await wrapper.get('[data-test="close-button"]').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('会话已关闭')
    expect(wrapper.find('[data-test="composer-input"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="close-button"]').exists()).toBe(false)
  })

  it('[UNIT-FE-161][I09-T04] 重复关闭 changed=false 时提示此前已关闭', async () => {
    mocks.closeConversation.mockResolvedValue({
      ...conversation({ status: 'closed', status_display: '已关闭' }),
      changed: false,
    })
    const wrapper = await mountView()

    await wrapper.get('[data-test="close-button"]').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('会话此前已关闭')
  })

  it('[UNIT-FE-162][I09-T04] 管理员只读：提示不可回复、无输入框、无结束按钮、不推进游标', async () => {
    mocks.fetchConversation.mockResolvedValue(conversation({ viewer_role: 'admin' }))
    const wrapper = await mountView()

    expect(wrapper.text()).toContain('管理员为只读身份')
    expect(wrapper.find('[data-test="composer-input"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="close-button"]').exists()).toBe(false)
    expect(mocks.markConversationRead).not.toHaveBeenCalled()
  })

  it('[UNIT-FE-163][I09-T04] 轮询错误时显示退避提示，重试按钮调用 retryNow', async () => {
    pollingState.pollError.value = '网络异常'
    const wrapper = await mountView()

    expect(wrapper.get('[data-test="poll-error"]').text()).toContain('网络异常')
    const retry = wrapper.findAll('button').find((btn) => btn.text() === '立即重试')
    await retry!.trigger('click')
    expect(mocks.retryNow).toHaveBeenCalledTimes(1)
  })

  it('[UNIT-FE-164][I09-T04] 已关闭会话不再推进已读游标', async () => {
    mocks.fetchConversation.mockResolvedValue(
      conversation({ status: 'closed', status_display: '已关闭' }),
    )
    await mountView()

    pollingState.messages.value = [message(5)]
    await flushPromises()

    expect(mocks.markConversationRead).not.toHaveBeenCalled()
  })
})
