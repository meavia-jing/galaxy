import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import ConversationComposer from '@/components/ConversationComposer.vue'

/**
 * 消息输入框（I09-T04）：
 * 纯文本、最多 2000 字、空内容不可发送、发送中禁用、提交前 trim。
 */
function mountComposer(props: Record<string, unknown> = {}) {
  return mount(ConversationComposer, {
    props: { modelValue: '', ...props },
  })
}

describe('ConversationComposer', () => {
  it('[UNIT-FE-132][I09-T04] 空内容或纯空白时发送按钮禁用，有内容才可点', async () => {
    const wrapper = mountComposer()
    const button = wrapper.get('[data-test="composer-send"]')
    expect(button.attributes('disabled')).toBeDefined()

    await wrapper.setProps({ modelValue: '   ' })
    expect(wrapper.get('[data-test="composer-send"]').attributes('disabled')).toBeDefined()

    await wrapper.setProps({ modelValue: '你好' })
    expect(wrapper.get('[data-test="composer-send"]').attributes('disabled')).toBeUndefined()
  })

  it('[UNIT-FE-133][I09-T04] 提交前 trim，并带上字数统计', async () => {
    const wrapper = mountComposer({ modelValue: '  请问什么时候发货？  ' })
    expect(wrapper.get('[data-test="composer-count"]').text()).toContain('13')

    await wrapper.get('form').trigger('submit')
    expect(wrapper.emitted('send')).toEqual([['请问什么时候发货？']])
  })

  it('[UNIT-FE-134][I09-T04] 发送中禁用输入与按钮，按钮文案改为「发送中…」', async () => {
    const wrapper = mountComposer({ modelValue: '你好', sending: true })

    expect(wrapper.get('[data-test="composer-input"]').attributes('disabled')).toBeDefined()
    const button = wrapper.get('[data-test="composer-send"]')
    expect(button.attributes('disabled')).toBeDefined()
    expect(button.text()).toBe('发送中…')

    await wrapper.get('form').trigger('submit')
    expect(wrapper.emitted('send')).toBeUndefined()
  })

  it('[UNIT-FE-135][I09-T04] 超过上限时提示并禁止发送；textarea 自带 maxlength', async () => {
    const wrapper = mountComposer({ modelValue: 'x'.repeat(2001) })

    expect(wrapper.text()).toContain('内容超出长度上限')
    expect(wrapper.get('[data-test="composer-send"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-test="composer-input"]').attributes('maxlength')).toBe('2000')
  })

  it('[UNIT-FE-136][I09-T04] 输入变化通过 update:modelValue 上抛，组件自身不改值', async () => {
    const wrapper = mountComposer()
    await wrapper.get('[data-test="composer-input"]').setValue('新内容')
    expect(wrapper.emitted('update:modelValue')).toEqual([['新内容']])
    expect((wrapper.props('modelValue') as string)).toBe('')
  })

  it('[UNIT-FE-137][I09-T04] disabled 时即使有内容也不能发送（管理员只读 / 已关闭）', async () => {
    const wrapper = mountComposer({ modelValue: '你好', disabled: true })
    expect(wrapper.get('[data-test="composer-send"]').attributes('disabled')).toBeDefined()
    await wrapper.get('form').trigger('submit')
    expect(wrapper.emitted('send')).toBeUndefined()
  })
})
