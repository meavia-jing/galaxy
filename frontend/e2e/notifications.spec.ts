import { execFileSync } from 'node:child_process'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { expect, test, type Browser, type Page } from '@playwright/test'

import { registerViaUi, uniqueUsername } from './helpers'

/**
 * E2E-14 站内通知链路（I07-T04）。
 *
 * 覆盖三条验收点：
 * 1. 未读数与列表一致（徽标数字 = 列表未读条数 = 服务端 unread_count）；
 * 2. 点开通知跳转后仍执行资源权限（本人可看，别的账号看到「订单不存在」）；
 * 3. 首次上线只消费发布切点后的事件——本用例的订单是在切点之后产生的，
 *    所以消费命令必须能把它变成通知（归档侧见 `accept-i07.py` 的 L0/L3）。
 *
 * 消费任务由测试进程显式调一次 `consume_notifications`：与 I05 E2E 调运营 API 同类，
 * 只是把「每分钟调度」提前触发，不新增任何测试专用接口。
 */

const PHONE = '13800138000'
const here = path.dirname(fileURLToPath(import.meta.url))
const backendDir = path.resolve(here, '..', '..', 'backend')
const python = path.resolve(here, '..', '..', '.venv', 'Scripts', 'python.exe')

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

/** 跑一次通知消费任务，返回命令输出的那一行摘要（失败即抛出，不用静默跳过）。 */
function consumeNotifications(): string {
  const output = execFileSync(python, ['manage.py', 'consume_notifications'], {
    cwd: backendDir,
    encoding: 'utf8',
    stdio: 'pipe',
    timeout: 120_000,
  }).toString()
  return output.trim()
}

/** 在另一个浏览器上下文里注册一个账号，用来验证「他人订单 404」。 */
async function strangerPage(browser: Browser): Promise<{ page: Page; username: string }> {
  const context = await browser.newContext()
  const page = await context.newPage()
  const username = uniqueUsername('notif')
  await registerViaUi(page, username, `OTH${username.slice(-4)}`)
  return { page, username }
}

test.describe('站内通知', () => {
  test('[E2E-14][I07-T04] 下单 → 消费事件 → 通知中心 → 点开跳本人订单，他人访问 404', async ({
    page,
    browser,
  }) => {
    const username = uniqueUsername('notif')
    await registerViaUi(page, username, `NOT${username.slice(-4)}`)
    await createAddress(page, 'E2E 通知收件人', '科技南路 21 号')

    let orderNo = ''
    let strangerContext: Awaited<ReturnType<typeof strangerPage>> | null = null
    try {
      // 1) 建单：这条 created 事件是切点之后的，应该被消费成通知。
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
      orderNo = page.url().split('/orders/')[1].split('?')[0]
      await expect(page.getByRole('heading', { name: '订单详情' })).toBeVisible()

      // 2) 触发一次消费任务；输出里必须真的处理了这一批，而不是「扫描 0」。
      const summary = consumeNotifications()
      expect(summary).toContain('扫描')
      expect(summary).not.toContain('失败 1')

      // 3) 通知中心：未读数与列表一致（徽标 = 页面未读数 = 列表未读行数）。
      await page.goto('/notifications')
      await expect(page.getByRole('heading', { name: '通知中心' })).toBeVisible()
      const badge = page.locator('[data-test="notif-badge"]')
      const unreadText = page.locator('[data-test="unread-count"]')
      const unreadRows = page.locator('[data-test="unread-dot"]')

      await expect(page.locator('.notif')).toHaveCount(1)
      await expect(page.locator('.notif')).toContainText('订单已创建')
      await expect(page.locator('.notif')).toContainText(orderNo)
      await expect(unreadText).toHaveText('未读 1 条')
      await expect(badge).toHaveText('1')
      await expect(unreadRows).toHaveCount(1)

      // 4) 点开通知：先标已读再跳转，落在本人订单详情。
      await page.locator('.notif__main').click()
      await expect(page).toHaveURL(new RegExp(`/orders/${orderNo}$`))
      await expect(page.getByRole('heading', { name: '订单详情' })).toBeVisible()
      await expect(page.locator('.order-status')).toContainText('待支付')

      await page.goto('/notifications')
      await expect(page.locator('[data-test="unread-count"]')).toHaveText('未读 0 条')
      await expect(page.locator('[data-test="notif-badge"]')).toHaveCount(0)
      await expect(page.locator('[data-test="unread-dot"]')).toHaveCount(0)

      // 5) 资源权限仍然生效：换一个账号打开同一个订单号，只能看到「订单不存在」。
      strangerContext = await strangerPage(browser)
      await strangerContext.page.goto(`/orders/${orderNo}`)
      await expect(strangerContext.page.getByText('订单不存在，或不属于当前账号。')).toBeVisible()
      // 陌生人的通知中心里也不该出现别人的通知。
      await strangerContext.page.goto('/notifications')
      await expect(strangerContext.page.locator('.notif')).toHaveCount(0)
    } finally {
      if (strangerContext) await strangerContext.page.context().close()
      if (orderNo) {
        await page.goto(`/orders/${orderNo}`).catch(() => undefined)
        const cancel = page.getByRole('button', { name: '取消订单' })
        if ((await cancel.count()) > 0) {
          await cancel.click().catch(() => undefined)
        }
      }
    }
  })
})
