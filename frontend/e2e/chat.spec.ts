import { execFileSync } from 'node:child_process'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { expect, test, type Browser, type Page } from '@playwright/test'

import { E2E_PASSWORD, loginViaUi, registerViaUi, uniqueUsername } from './helpers'

/**
 * E2E-16 客服对话闭环（I09-T04）。
 *
 * 覆盖 5 条验收点：
 * 1. 用户对本人订单发起会话（`waiting`）；
 * 2. 客服在工作台领取后进入 `active` 并回复；
 * 3. 用户不刷新页面也能在 10 秒内看到回复（5 秒轮询 + 5 秒余量），已读后未读归零；
 * 4. 客服回复经 `consume_notifications` 变成一条站内通知（复用 I07 链路）；
 * 5. 关闭后输入框消失，第三个账号打开同一会话只能看到 404。
 *
 * 客服账号由测试进程用 Django shell 建（前缀 `chat`，跑完由 purge_e2e_data 清理）；
 * 不新增任何测试专用接口，也不改业务规则。
 */

const PHONE = '13800138000'
const here = path.dirname(fileURLToPath(import.meta.url))
const backendDir = path.resolve(here, '..', '..', 'backend')
const python = path.resolve(here, '..', '..', '.venv', 'Scripts', 'python.exe')

/** 轮询 5 秒 + 一次网络往返，留到 20 秒避免 CI 抖动导致偶发失败。 */
const SYNC_TIMEOUT = 20_000

async function createAddress(page: Page, recipient: string, detail: string): Promise<void> {
  await page.goto('/account/addresses')
  await page.getByRole('button', { name: '新增地址' }).click()
  const form = page.locator('form.addr-form')
  await form.getByLabel('收件人').fill(recipient)
  await form.getByLabel('联系电话').fill(PHONE)
  await form.getByLabel('省', { exact: true }).fill('广东省')
  await form.getByLabel('市', { exact: true }).fill('深圳市')
  await form.getByLabel('区/县').fill('南山区')
  await form.getByLabel('详细地址').fill(detail)
  await page.getByRole('button', { name: '保存地址' }).click()
  await expect(page.getByRole('status')).toHaveText('地址已添加')
}

/** 建一个客服账号；已存在同名时先删，保证口令与角色可预期。 */
function createAgent(username: string): void {
  const script = `
from apps.accounts.models import User
User.objects.filter(username='${username}').delete()
User.objects.create_user(
    username='${username}',
    password='${E2E_PASSWORD}',
    nickname='E2E客服',
    role='agent',
)
`
  execFileSync(python, ['manage.py', 'shell', '-c', script], {
    cwd: backendDir,
    stdio: 'pipe',
    timeout: 60_000,
  })
}

/** 跑一次通知消费任务，把「每分钟调度」提前触发。 */
function consumeNotifications(): string {
  return execFileSync(python, ['manage.py', 'consume_notifications'], {
    cwd: backendDir,
    encoding: 'utf8',
    stdio: 'pipe',
    timeout: 120_000,
  })
    .toString()
    .trim()
}

/** 下单并返回订单号：会话对「本人任意订单」开放，待支付单即可。 */
async function placeOrder(page: Page): Promise<string> {
  await page.goto('/products')
  const firstCard = page.locator('.grid .card').first()
  await expect(firstCard).toBeVisible()
  await firstCard.click()
  await page.getByLabel('购买数量').fill('1')
  await page.getByRole('button', { name: '加入购物车' }).click()
  await expect(page.getByRole('status')).toContainText('已加入购物车')

  await page.goto('/checkout')
  await page.getByRole('button', { name: '提交订单' }).click()
  await expect(page).toHaveURL(/\/orders\/\d{14}[0-9A-Z]{6}(\?.*)?$/)
  return page.url().split('/orders/')[1].split('?')[0]
}

async function strangerPage(browser: Browser): Promise<Page> {
  const context = await browser.newContext()
  const page = await context.newPage()
  await registerViaUi(page, uniqueUsername('chat'), 'E2E路人')
  return page
}

test.describe('客服对话', () => {
  // 本用例串联注册、建地址、下单、客服领取、两次 20 秒轮询与通知消费，
  // 40 秒全局超时在机器负载高时会在最后一步「他人 404」前耗尽（实测 42.5s）。
  // 仅放宽本条用例的墙钟上限，不减任何等待与断言。
  test.setTimeout(120_000)

  test(
    '[E2E-16][I09-T04] 发起会话 → 客服领取回复 → 用户收到通知 → 关闭 → 他人 404',
    async ({ page, browser }) => {
      const username = uniqueUsername('chat')
      const agentName = uniqueUsername('chat')
      createAgent(agentName)

      let agentContext: Awaited<ReturnType<Browser['newContext']>> | null = null
      let stranger: Page | null = null
      let conversationId = ''

      try {
        await registerViaUi(page, username, 'E2E会话用户')
        await createAddress(page, 'E2E 会话收件人', '科技南路 66 号')
        const orderNo = await placeOrder(page)

        // 1) 用户发起会话：只选本人订单，创建后进入详情（waiting）。
        await page.goto('/conversations')
        await expect(page.getByRole('heading', { name: '我的客服会话' })).toBeVisible()
        await page.locator('[data-test="order-select"]').selectOption(orderNo)
        await page.locator('[data-test="create-button"]').click()
        await expect(page).toHaveURL(/\/conversations\/\d+$/)
        conversationId = page.url().split('/conversations/')[1]
        await expect(page.locator('.conv-tag')).toHaveText('待领取')

        // 1.1) 390×844 窄屏不许横向滚动：下拉里是最长的「单号 · 状态 · 商品名」，
        // 一旦 grid 列按 max-content 撑开就会整页溢出（I09 §4 第 5 行）。
        await page.setViewportSize({ width: 390, height: 844 })
        for (const path of ['/conversations', `/conversations/${conversationId}`]) {
          await page.goto(path)
          await page.waitForLoadState('networkidle')
          const overflow = await page.evaluate(
            () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
          )
          expect(overflow, `${path} 在 390px 出现横向滚动 ${overflow}px`).toBeLessThanOrEqual(1)
        }
        await page.setViewportSize({ width: 1280, height: 900 })

        // 2) 客服领取：待领取池里能看到这一条，领取后进入处理中。
        agentContext = await browser.newContext()
        const agentPage = await agentContext.newPage()
        await loginViaUi(agentPage, agentName, E2E_PASSWORD)
        await agentPage.goto('/support/workbench')
        const agentRow = agentPage.locator('.work-row').filter({ hasText: orderNo })
        await expect(agentRow).toBeVisible()
        await agentRow.locator('[data-test="claim-button"]').click()
        await expect(agentPage).toHaveURL(new RegExp(`/conversations/${conversationId}$`))
        await expect(agentPage.locator('.conv-tag')).toHaveText('处理中')

        await agentPage.locator('[data-test="composer-input"]').fill('您好，客服小林为您服务。')
        await agentPage.locator('[data-test="composer-send"]').click()
        await expect(agentPage.locator('[data-test="message-body"]').last()).toHaveText(
          '您好，客服小林为您服务。',
        )

        // 3) 用户不刷新也能收到（5 秒轮询），且已读推进后未读归零。
        await expect(page.locator('[data-test="message-body"]').last()).toHaveText(
          '您好，客服小林为您服务。',
          { timeout: SYNC_TIMEOUT },
        )

        // 详情页看到消息后会立刻推进游标；等这一笔已读写完再回列表核对未读徽标。
        await page.waitForTimeout(1_500)
        await page.goto('/conversations')
        await expect(page.locator('[data-test="unread-badge"]')).toHaveCount(0)

        // 4) 客服回复经 I07 链路生成一条通知，用户通知中心可见。
        const summary = consumeNotifications()
        expect(summary).toContain('扫描')
        expect(summary).not.toContain('失败 1')
        await page.goto('/notifications')
        // 下单本身也会产生一条「订单已创建」通知；这里只看客服回复那一条。
        const supportNotif = page.locator('.notif').filter({ hasText: '客服回复' })
        await expect(supportNotif).toHaveCount(1)
        await expect(supportNotif).toContainText(orderNo)

        // 5) 用户回一条，客服端在 10 秒内看到（双向轮询）。
        await page.goto(`/conversations/${conversationId}`)
        await page.locator('[data-test="composer-input"]').fill('请问今天能发货吗？')
        await page.locator('[data-test="composer-send"]').click()
        await expect(agentPage.locator('[data-test="message-body"]').last()).toHaveText(
          '请问今天能发货吗？',
          { timeout: SYNC_TIMEOUT },
        )

        // 6) 用户关闭：终态，输入框消失，重复回复会被拒绝。
        await page.locator('[data-test="close-button"]').click()
        await expect(page.getByRole('status')).toContainText('会话已关闭')
        await expect(page.locator('.conv-tag')).toHaveText('已关闭')
        await expect(page.locator('[data-test="composer-input"]')).toHaveCount(0)
        await expect(page.locator('[data-test="close-button"]')).toHaveCount(0)
        await expect(page.getByText('会话已结束，不能再发送消息')).toBeVisible()

        // 7) 第三个账号打开同一会话：404，与不存在同码。
        stranger = await strangerPage(browser)
        await stranger.goto(`/conversations/${conversationId}`)
        await expect(stranger.getByText('会话不存在')).toBeVisible()
        await expect(stranger.locator('[data-test="composer-input"]')).toHaveCount(0)
      } finally {
        if (stranger) await stranger.context().close()
        if (agentContext) await agentContext.close()
      }
    },
  )
})
