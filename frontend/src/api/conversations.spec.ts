import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  apiGet: vi.fn(),
  apiPost: vi.fn(),
}))

vi.mock('@/api/http', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/http')>()
  return { ...actual, ...mocks }
})

import {
  claimSupportConversation,
  closeConversation,
  createConversation,
  fetchConversation,
  fetchConversationMessages,
  fetchConversations,
  fetchSupportQueue,
  markConversationRead,
  sendConversationMessage,
} from '@/api/conversations'

beforeEach(() => {
  mocks.apiGet.mockReset().mockResolvedValue({ items: [], total: 0 })
  mocks.apiPost.mockReset().mockResolvedValue({})
})

describe('conversations API', () => {
  it('[UNIT-FE-119][I09-T04] 列表与详情：本人入口不带用户 ID，第一页不带 page 参数', async () => {
    await fetchConversations()
    expect(mocks.apiGet).toHaveBeenCalledWith('/conversations/', undefined)

    await fetchConversations({ page: 1, page_size: 20 })
    expect(mocks.apiGet).toHaveBeenLastCalledWith('/conversations/', { page_size: 20 })

    await fetchConversations({ page: 2 })
    expect(mocks.apiGet).toHaveBeenLastCalledWith('/conversations/', { page: 2 })

    await fetchConversation('9')
    expect(mocks.apiGet).toHaveBeenLastCalledWith('/conversations/9/')
  })

  it('[UNIT-FE-120][I09-T04] 创建只提交 order_no，不提交用户或状态', async () => {
    await createConversation('20261203000000ABCDEF')
    expect(mocks.apiPost).toHaveBeenCalledWith('/conversations/', {
      order_no: '20261203000000ABCDEF',
    })
  })

  it('[UNIT-FE-121][I09-T04] 增量拉取只带 after_id / limit，缺省时不带空参数', async () => {
    await fetchConversationMessages('9')
    expect(mocks.apiGet).toHaveBeenCalledWith('/conversations/9/messages/', undefined)

    await fetchConversationMessages('9', { after_id: 12, limit: 50 })
    expect(mocks.apiGet).toHaveBeenLastCalledWith('/conversations/9/messages/', {
      after_id: 12,
      limit: 50,
    })
  })

  it('[UNIT-FE-122][I09-T04] 发送携带 client_message_id；已读把 message_id 传成字符串', async () => {
    await sendConversationMessage('9', '你好', 'cmid-1')
    expect(mocks.apiPost).toHaveBeenCalledWith('/conversations/9/messages/', {
      client_message_id: 'cmid-1',
      body: '你好',
    })

    await markConversationRead('9', '42')
    expect(mocks.apiPost).toHaveBeenLastCalledWith('/conversations/9/read/', {
      message_id: '42',
    })

    await closeConversation('9')
    expect(mocks.apiPost).toHaveBeenLastCalledWith('/conversations/9/close/')
  })

  it('[UNIT-FE-123][I09-T04] 客服队列带 status，领取打到 support 前缀路径', async () => {
    await fetchSupportQueue({ status: 'waiting' })
    expect(mocks.apiGet).toHaveBeenCalledWith('/support/conversations/', {
      status: 'waiting',
    })

    await claimSupportConversation('9')
    expect(mocks.apiPost).toHaveBeenLastCalledWith(
      '/support/conversations/9/claim/',
    )
  })
})
