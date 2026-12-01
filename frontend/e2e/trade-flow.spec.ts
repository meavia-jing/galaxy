import { execFileSync } from 'node:child_process'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { expect, test, type APIRequestContext, type Page } from '@playwright/test'

import { registerViaUi, uniqueUsername } from './helpers'

const PHONE = '13800138000'
const API_BASE = process.env.E2E_API_URL ?? 'http://127.0.0.1:8000'
const OPERATOR = { username: 'operator', password: 'ShopOperator2026' }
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

/** 运营发货没有前台入口（I05-T03 只提供 API），这里用真实接口登录运营账号后调用。 */
async function shipAsOperator(request: APIRequestContext, orderNo: string): Promise<void> {
  const login = await request.post(`${API_BASE}/api/v1/auth/login/`, { data: OPERATOR })
  expect(login.status(), await login.text()).toBe(200)
  const body = (await login.json()) as { data: { access: string } }
  const access = body.data.access
  const shipped = await request.post(`${API_BASE}/api/v1/orders/${orderNo}/ship/`, {
    headers: { Authorization: `Bearer ${access}` },
    data: { note: 'E2E 闭环发货' },
  })
  expect(shipped.status(), await shipped.text()).toBe(200)
}

/** 完成态订单已把占用转出库，删单时必须把件数补回，否则反复跑会耗尽演示库存。 */
function cleanupOrder(orderNo: string): void {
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

test.describe('无优惠交易闭环', () => {
  test('[E2E-11][I05-T05] 注册 → 下单 → 支付失败重试成功 → 运营发货 → 确认收货', async ({
    page,
    request,
  }) => {
    const username = uniqueUsername('flow')
    await registerViaUi(page, username, `FLOW${username.slice(-4)}`)
    await createAddress(page, 'E2E 闭环收件人', '科技南路 88 号')

    let orderNo = ''
    try {
      await page.goto('/products')
      const firstCard = page.locator('.grid .card').first()
      await expect(firstCard).toBeVisible()
      await firstCard.click()
      await page.getByLabel('购买数量').fill('2')
      await page.getByRole('button', { name: '加入购物车' }).click()
      await expect(page.getByRole('status')).toContainText('已加入购物车')

      await page.goto('/checkout')
      await page.getByRole('button', { name: '提交订单' }).click()
      await expect(page).toHaveURL(/\/orders\/\d{14}[0-9A-Z]{6}(\?.*)?$/)
      orderNo = page.url().split('/orders/')[1].split('?')[0]
      await expect(page.locator('.order-badge')).toHaveText('待支付')

      // 第一次尝试：失败只留一条流水，订单仍可继续支付。
      await page.getByRole('link', { name: '去支付（模拟）' }).click()
      await expect(page).toHaveURL(new RegExp(`/orders/${orderNo}/pay$`))
      await expect(page.locator('.pay-amount')).toContainText('¥')
      await page.getByRole('button', { name: '模拟支付失败' }).click()
      await expect(page.getByRole('status')).toContainText('订单仍可继续支付')
      await expect(page.locator('.order-badge')).toHaveText('待支付')

      // 换新幂等键重试成功：回到详情页，状态与服务端一致。
      await page.getByRole('button', { name: '模拟支付成功' }).click()
      await expect(page).toHaveURL(new RegExp(`/orders/${orderNo}$`))
      await expect(page.locator('.order-badge')).toHaveText('已支付')
      await expect(page.locator('.order-timeline')).toContainText('支付成功')
      await expect(page.getByRole('button', { name: '确认收货' })).toHaveCount(0)

      await shipAsOperator(request, orderNo)

      // 发货后按钮只由 allowed_actions 驱动：出现「确认收货」。
      await page.reload()
      await expect(page.locator('.order-badge')).toHaveText('已发货')
      await expect(page.locator('.order-timeline')).toContainText('模拟发货')
      await page.getByRole('button', { name: '确认收货' }).click()
      await expect(page.getByRole('status')).toContainText('已确认收货，订单完成')
      await expect(page.locator('.order-badge')).toHaveText('已完成')
      await expect(page.locator('.order-timeline')).toContainText('确认收货')
      await expect(page.getByRole('button', { name: '确认收货' })).toHaveCount(0)

      // 交易记录留痕：失败 + 成功两条，金额与订单一致。
      await page.goto('/payments')
      await expect(page.getByRole('heading', { name: '交易记录' })).toBeVisible()
      const rows = page.locator('.pay-row')
      await expect(rows).toHaveCount(2)
      await expect(rows.first()).toContainText('模拟支付成功')
      await expect(rows.nth(1)).toContainText('模拟支付失败')
    } finally {
      if (orderNo) {
        try {
          cleanupOrder(orderNo)
        } catch (error) {
          console.warn('[e2e] 清理闭环订单失败：', (error as Error).message)
        }
      }
    }
  })
})
