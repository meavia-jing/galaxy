import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  apiGet: vi.fn(),
  apiPost: vi.fn(),
}))

vi.mock('@/api/http', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/http')>()
  return { ...actual, ...mocks }
})

import { claimCoupon, fetchCouponTemplates, fetchMyCoupons } from '@/api/coupons'

beforeEach(() => {
  mocks.apiGet.mockReset().mockResolvedValue([])
  mocks.apiPost.mockReset().mockResolvedValue({ id: 'c-1' })
})

describe('coupons API', () => {
  it('[UNIT-FE-79][I06-T04] 模板列表打到 /coupon-templates/', async () => {
    await fetchCouponTemplates()
    expect(mocks.apiGet).toHaveBeenCalledWith('/coupon-templates/')
  })

  it('[UNIT-FE-80][I06-T04] 领取以 POST 打到模板下的 claim/', async () => {
    await claimCoupon('t-1')
    expect(mocks.apiPost).toHaveBeenCalledWith('/coupon-templates/t-1/claim/')
  })

  it('[UNIT-FE-81][I06-T04] 我的券按 subtotal 可选地询价，不带时省略参数', async () => {
    await fetchMyCoupons()
    expect(mocks.apiGet).toHaveBeenCalledWith('/coupons/', undefined)

    await fetchMyCoupons('198.00')
    expect(mocks.apiGet).toHaveBeenLastCalledWith('/coupons/', { subtotal: '198.00' })
  })
})
