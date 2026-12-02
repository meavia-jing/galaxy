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

test.describe('领券到结算链路', () => {
  test('[E2E-12][I06-T04] 领券 → 结算选券 → 抵扣后下单 → 订单显示券快照', async ({ page }) => {
    const username = uniqueUsername('coupon')
    await registerViaUi(page, username, `CPN${username.slice(-4)}`)
    await createAddress(page, 'E2E 领券收件人', '科技园路 12 号')

    let orderNo = ''
    try {
      // 1) 领券：卡片状态由服务端 claimable 驱动，领完立即变「已领取」。
      await page.goto('/coupons')
      await expect(page.getByRole('heading', { name: '优惠券', exact: true })).toBeVisible()
      const card = page.locator('.coupon-card', { hasText: '新客立减 100' }).first()
      await card.getByRole('button', { name: '立即领取' }).click()
      await expect(page.getByRole('status')).toContainText('已领取「新客立减 100」')
      await expect(card.getByRole('button', { name: '立即领取' })).toHaveCount(0)
      // 再领一张高门槛券，结算页用它验证「不可用原因」是服务端给的而不是前端猜的。
      const highCard = page.locator('.coupon-card', { hasText: '满 2000 减 300' }).first()
      await highCard.getByRole('button', { name: '立即领取' }).click()
      await expect(page.getByRole('status')).toContainText('已领取「满 2000 减 300」')
      await expect(page.getByText('我的优惠券')).toBeVisible()
      await expect(page.locator('.coupon-card', { hasText: '新客立减 100' }).last()).toContainText(
        '未使用',
      )

      // 2) 加购：与既有结算链路一致，从商品详情进购物车。
      await page.goto('/products')
      const firstCard = page.locator('.grid .card').first()
      await expect(firstCard).toBeVisible()
      await firstCard.click()
      await page.getByLabel('购买数量').fill('1')
      await page.getByRole('button', { name: '加入购物车' }).click()
      await expect(page.getByRole('status')).toContainText('已加入购物车')

      // 3) 结算选券：可用券显示可减金额，高门槛券显示具体不可用原因。
      await page.goto('/checkout')
      await expect(page.getByRole('heading', { name: '结算' })).toBeVisible()
      await expect(page.getByText('未达到使用门槛（满 2000.00 元可用）')).toBeVisible()
      await page.locator('label.picker-item', { hasText: '新客立减 100' }).click()
      await expect(page.getByText('已选优惠券：新客立减 100')).toBeVisible()
      // 优惠最多到小计：小计不足 100 时应付为 0.00，这条链路顺带覆盖零元订单。
      const subtotal = Number(
        (await page.locator('.sum dd').first().innerText()).replace(/[^\d.]/g, ''),
      )
      const discount = Math.min(100, subtotal)
      const payable = Math.max(subtotal - discount, 0)
      await expect(page.locator('.sum')).toContainText(`-¥${discount.toFixed(2)}`)
      await expect(page.locator('.sum__total')).toContainText(`¥${payable.toFixed(2)}`)

      // 4) 下单：优惠来自服务端报价，订单快照保留券号与券名。
      await page.getByRole('button', { name: '提交订单' }).click()
      await expect(page).toHaveURL(/\/orders\/\d{14}[0-9A-Z]{6}(\?.*)?$/)
      orderNo = page.url().split('/orders/')[1].split('?')[0]
      await expect(page.getByRole('heading', { name: '订单详情' })).toBeVisible()
      await expect(page.locator('[data-test="order-coupon"]')).toContainText('新客立减 100')
      await expect(page.locator('.snapshot__money')).toContainText(`-¥${discount.toFixed(2)}`)
      await expect(page.locator('.snapshot__total')).toContainText(`¥${payable.toFixed(2)}`)
    } finally {
      // 演示库库存有限：失败也尽力取消，避免遗留待支付单继续占库存与券。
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
