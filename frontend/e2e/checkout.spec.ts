import { expect, test, type Page } from '@playwright/test'

import { registerViaUi, uniqueUsername } from './helpers'

const PHONE = '13800138000'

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

test.describe('结算下单链路', () => {
  test('[E2E-09][I04-T05] 加购 → 结算 → 提交订单 → 待支付页 → 取消', async ({ page }) => {
    const username = uniqueUsername('order')
    await registerViaUi(page, username, `ORD${username.slice(-4)}`)
    // 新用户没有地址，先建一条，避免依赖 demo 的演示数据。
    await createAddress(page, 'E2E 下单收件人', '科技园路 9 号')

    let orderNo = ''
    try {
      // 从列表进详情加购，回到购物车再结算（走的是购物车勾选项这条主链路）。
      await page.goto('/products')
      const firstCard = page.locator('.grid .card').first()
      await expect(firstCard).toBeVisible()
      await firstCard.click()
      await page.getByLabel('购买数量').fill('1')
      await page.getByRole('button', { name: '加入购物车' }).click()
      await expect(page.getByRole('status')).toContainText('已加入购物车')

      await page.goto('/checkout')
      await expect(page.getByRole('heading', { name: '结算' })).toBeVisible()
      const submit = page.getByRole('button', { name: '提交订单' })
      await expect(submit).toBeEnabled()
      await submit.click()

      // 落库成功 → 待支付页。模拟支付不接真实渠道，页面必须说清楚不采集卡信息、不扣款。
      await expect(page).toHaveURL(/\/orders\/\d{14}[0-9A-Z]{6}(\?.*)?$/)
      orderNo = page.url().split('/orders/')[1].split('?')[0]
      await expect(page.getByRole('heading', { name: '订单详情' })).toBeVisible()
      await expect(page.getByText('订单已创建，库存已为你锁定')).toBeVisible()
      const notice = page.locator('[role="note"]')
      await expect(notice).toContainText('模拟支付，不发生资金交易')
      await expect(notice).toContainText('不采集银行卡信息')

      // 取消：状态改为已取消，并提示库存已释放，取消入口消失。
      await page.getByRole('button', { name: '取消订单' }).click()
      await expect(page.getByRole('status')).toContainText('库存已释放')
      await expect(page.getByRole('button', { name: '取消订单' })).toHaveCount(0)
      await expect(page.getByText('取消原因：用户在前台取消')).toBeVisible()

      // 订单列表里能查到这一单，状态是已取消（只显示自己的订单）。
      await page.goto('/orders')
      await expect(page.getByRole('heading', { name: '我的订单' })).toBeVisible()
      await expect(page.locator('.order-row')).toHaveCount(1)
      await expect(page.locator('.order-row__status')).toHaveText('已取消')
    } finally {
      // 用例中途失败时尽力释放占用：演示库的 SKU 库存有限，遗留待支付单会把
      // 下一次加购挡住（库存被占满后详情页没有购买入口）。
      if (orderNo && page.url().includes('/orders/')) {
        const cancel = page.getByRole('button', { name: '取消订单' })
        if ((await cancel.count()) > 0) {
          await cancel.click().catch(() => undefined)
        }
      }
    }
  })
})
