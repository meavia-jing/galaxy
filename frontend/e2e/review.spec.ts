import { execFileSync } from 'node:child_process'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { expect, test, type APIRequestContext, type Page } from '@playwright/test'

import { registerViaUi, uniqueUsername } from './helpers'

/**
 * 评价闭环（I08-T03）：已购可以评、评完看到状态、待审不公开。
 *
 * 审核只有 Django Admin 入口（无 API），所以用例停在「待审核」——
 * 这恰好是要证明的最关键一条：**没通过审核的内容不会出现在商品页**。
 * 结束后删单并归还库存，避免反复跑耗尽演示库存。
 */
const PHONE = '13800138000'
const API_BASE = process.env.E2E_API_URL ?? 'http://127.0.0.1:8000'
const OPERATOR = { username: 'operator', password: 'ShopOperator2026' }
const here = path.dirname(fileURLToPath(import.meta.url))
const backendDir = path.resolve(here, '..', '..', 'backend')
const python = path.resolve(here, '..', '..', '.venv', 'Scripts', 'python.exe')

async function createAddress(page: Page): Promise<void> {
  await page.goto('/account/addresses')
  await page.getByRole('button', { name: '新增地址' }).click()
  const form = page.locator('form.addr-form')
  await form.getByLabel('收件人').fill('评价用例')
  await form.getByLabel('联系电话').fill(PHONE)
  await form.getByLabel('省', { exact: true }).fill('广东省')
  await form.getByLabel('市', { exact: true }).fill('深圳市')
  await form.getByLabel('区/县').fill('南山区')
  await form.getByLabel('详细地址').fill('科技南路 66 号')
  await page.getByRole('button', { name: '保存地址' }).click()
  await expect(page.getByRole('status')).toHaveText('地址已添加')
}

/** 运营发货没有前台入口（I05-T03 只提供 API），真实登录后调接口。 */
async function shipAsOperator(request: APIRequestContext, orderNo: string): Promise<void> {
  const login = await request.post(`${API_BASE}/api/v1/auth/login/`, { data: OPERATOR })
  expect(login.status(), await login.text()).toBe(200)
  const body = (await login.json()) as { data: { access: string } }
  const shipped = await request.post(`${API_BASE}/api/v1/orders/${orderNo}/ship/`, {
    headers: { Authorization: `Bearer ${body.data.access}` },
    data: { note: '评价用例发货' },
  })
  expect(shipped.status(), await shipped.text()).toBe(200)
}

/** 评价随订单级联删除；完成态订单还要把已转出的库存补回。 */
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

test.describe('用户评价', () => {
  test('[E2E-15][I08-T03] 已完成订单可评价，状态可见，待审内容不公开', async ({
    page,
    request,
  }) => {
    const username = uniqueUsername('review')
    await registerViaUi(page, username, `REVIEW${username.slice(-4)}`)
    await createAddress(page)

    let orderNo = ''
    let productPath = ''
    // 内容带随机后缀：商品页断言「看不到」时不会被种子数据干扰。
    const reviewText = `手感不错 ${username}`

    try {
      await page.goto('/products')
      const firstCard = page.locator('.grid .card').first()
      await expect(firstCard).toBeVisible()
      await firstCard.click()
      await expect(page).toHaveURL(/\/products\/\d+$/)
      productPath = new URL(page.url()).pathname

      await page.getByRole('button', { name: '加入购物车' }).click()
      await expect(page.getByRole('status')).toContainText('已加入购物车')

      await page.goto('/checkout')
      await page.getByRole('button', { name: '提交订单' }).click()
      await expect(page).toHaveURL(/\/orders\/\d{14}[0-9A-Z]{6}(\?.*)?$/)
      orderNo = page.url().split('/orders/')[1].split('?')[0]

      // 未完成订单不给评价入口：入口由服务端 can_review 决定，不靠前端隐藏。
      await expect(page.locator('[data-test="order-reviews"]')).toHaveCount(0)

      await page.getByRole('link', { name: '去支付（模拟）' }).click()
      await page.getByRole('button', { name: '模拟支付成功' }).click()
      await expect(page.locator('.order-badge')).toHaveText('已支付')

      await shipAsOperator(request, orderNo)
      await page.reload()
      await page.getByRole('button', { name: '确认收货' }).click()
      await expect(page.getByRole('status')).toContainText('已确认收货，订单完成')
      await expect(page.locator('.order-badge')).toHaveText('已完成')

      // 已完成 → 出现评价入口；提交后立即回显「待审核」，入口收起。
      const reviews = page.locator('[data-test="order-reviews"]')
      await expect(reviews).toBeVisible()
      await reviews.getByRole('button', { name: '5 星' }).click()
      await reviews.locator('textarea').fill(reviewText)
      await reviews.locator('[data-test="review-submit"]').click()
      await expect(page.getByRole('status')).toContainText('评价已提交')
      await expect(reviews.locator('[data-test="review-status"]')).toHaveText('待审核')
      await expect(reviews.locator('form.review-form')).toHaveCount(0)
      await expect(reviews).toContainText(reviewText)

      // 待审内容不得公开：商品页既看不到这条文字，汇总也不计入它。
      await page.goto(productPath)
      const section = page.locator('[data-test="product-reviews"]')
      await expect(section).toBeVisible()
      await expect(section).not.toContainText(reviewText)
    } finally {
      if (orderNo) {
        try {
          cleanupOrder(orderNo)
        } catch (error) {
          console.warn('[e2e] 清理评价订单失败：', (error as Error).message)
        }
      }
    }
  })
})
