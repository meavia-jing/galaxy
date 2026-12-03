import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import type { ConversationMessage } from '@/api/conversationTypes'
import ConversationMessageList from '@/components/ConversationMessageList.vue'

/** 消息列表（I09-T04）：纯文本渲染、自己/对方区分、空态与加载态。 */

function message(id: number, overrides: Partial<ConversationMessage> = {}): ConversationMessage {
  return {
    id: String(id),
    conversation_id: '3',
    sender_role: 'user',
    sender_display: '买家',
    body: `第 ${id} 条`,
    is_mine: true,
    created_at: '2026-12-03T02:00:00Z',
    ...overrides,
  }
}

describe('ConversationMessageList', () => {
  it('[UNIT-FE-138][I09-T04] 正文按纯文本渲染：<script> 原样显示为文字，不产生脚本节点', () => {
    const body = '<script>alert("x")</script><b>粗体不生效</b>'
    const wrapper = mount(ConversationMessageList, {
      props: { messages: [message(1, { body })] },
    })

    const rendered = wrapper.get('[data-test="message-body"]')
    expect(rendered.text()).toBe(body)
    expect(wrapper.find('script').exists()).toBe(false)
    expect(wrapper.find('b').exists()).toBe(false)
  })

  it('[UNIT-FE-139][I09-T04] 自己的消息与对方的消息用不同样式类区分', () => {
    const wrapper = mount(ConversationMessageList, {
      props: {
        messages: [
          message(1, { is_mine: true }),
          message(2, { is_mine: false, sender_role: 'agent', sender_display: '客服小林' }),
        ],
      },
    })

    const rows = wrapper.findAll('[data-test="message-row"]')
    expect(rows).toHaveLength(2)
    expect(rows[0].classes()).toContain('msg--mine')
    expect(rows[1].classes()).toContain('msg--other')
    expect(rows[1].text()).toContain('客服小林')
  })

  it('[UNIT-FE-140][I09-T04] 空列表显示自定义提示；加载中显示加载文案', async () => {
    const wrapper = mount(ConversationMessageList, {
      props: { messages: [], emptyHint: '会话已关闭' },
    })
    expect(wrapper.text()).toContain('会话已关闭')

    await wrapper.setProps({ loading: true })
    expect(wrapper.text()).toContain('正在加载消息…')
  })

  it('[UNIT-FE-141][I09-T04] 消息按传入顺序渲染，不做二次排序（顺序以服务端 id 升序为准）', () => {
    const wrapper = mount(ConversationMessageList, {
      props: { messages: [message(1), message(2), message(3)] },
    })
    const bodies = wrapper.findAll('[data-test="message-body"]').map((row) => row.text())
    expect(bodies).toEqual(['第 1 条', '第 2 条', '第 3 条'])
  })
})
