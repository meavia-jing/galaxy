import { execFileSync } from 'node:child_process'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { expect, test, type Page } from '@playwright/test'

import { registerViaUi, uniqueUsername } from './helpers'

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

/**
 * 支付成功会真实扣减演示 SKU 的 stock_total（占用转出库），
 * 用例结束必须删单并把件数补回，否则反复跑 E2E 会把演示库存耗尽。
 */
function cleanupPaidOrder(orderNo: string): void {
  const script = `
from django.db.models import F
from apps.catalog.models import SKU
from apps.orders.models import Order
order = Order.objects.filter(order_no='${orderNo}').first()
if order is not None:
    if order.status in ('paid', 'shipped', 'completed'):
        for item in order.items.all():
            if item.sku_id:
                SKU.objects.filter(pk=item.sku_id).update(
                    stock_total=F('stock_total') + item.quantity
                )
    order.delete()
`
  execFileSync(python, ['manage.py', 'shell', '-c', script], {
    cwd: backendDir,
    stdio: 'pipe',
    timeout: 60_000,
  })
}

test.describe('模拟支付链路', () => {
  test('[E2E-10][I05-T04] 下单 → 模拟支付成功 → 订单已支付 → 交易记录', async ({ page }) => {
    const username = uniqueUsername('pay')
    await registerViaUi(page, username, `PAY${username.slice(-4)}`)
    await createAddress(page, 'E2E 支付收件人', '科苑路 7 号')

    let orderNo = ''
    try {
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

      // 按钮来自 allowed_actions：待支付 → 有「去支付」，没有支付功能未开放的占位说明。
      await expect(page.getByRole('note')).toContainText('模拟支付，不发生资金交易')
      await page.getByRole('link', { name: '去支付（模拟）' }).click()
      await expect(page).toHaveURL(new RegExp(`/orders/${orderNo}/pay$`))

      // 支付页不采集任何银行卡信息：整页没有输入控件。
      await expect(page.getByRole('heading', { name: '模拟支付' })).toBeVisible()
      await expect(page.getByRole('note')).toContainText('不发生资金交易')
      await expect(page.getByRole('note')).toContainText('不采集银行卡信息')
      await expect(page.locator('input')).toHaveCount(0)
      await expect(page.locator('.pay-meta')).toContainText('剩余时间')

      await page.getByRole('button', { name: '模拟支付成功' }).click()

      // 成功 → 回到订单详情，状态由服务端刷新为「已支付」。
      await expect(page).toHaveURL(new RegExp(`/orders/${orderNo}$`))
      await expect(page.locator('.order-badge')).toHaveText('已支付')
      await expect(page.getByRole('button', { name: '取消订单' })).toHaveCount(0)
      await expect(page.getByRole('link', { name: '去支付（模拟）' })).toHaveCount(0)
      await expect(page.locator('.order-timeline')).toContainText('支付成功')

      // 交易记录只显示本人流水，金额来自订单快照。
      await page.locator('.site-header').getByRole('link', { name: '交易记录' }).click()
      await expect(page.getByRole('heading', { name: '交易记录' })).toBeVisible()
      await expect(page.getByRole('note')).toContainText('模拟支付，不发生资金交易')
      await expect(page.locator('.pay-row')).toHaveCount(1)
      await expect(page.locator('.pay-row')).toContainText('模拟支付成功')
      await expect(page.locator('.pay-row')).toContainText(orderNo)
    } finally {
      if (orderNo) {
        try {
          cleanupPaidOrder(orderNo)
        } catch (error) {
          console.warn('[e2e] 清理支付订单失败：', (error as Error).message)
        }
      }
    }
  })
})
