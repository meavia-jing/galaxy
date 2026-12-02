import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { PageResult, ProductReview, ReviewSummary } from '@/api/types'

const mocks = vi.hoisted(() => ({
  fetchProductReviews: vi.fn(),
  fetchReviewSummary: vi.fn(),
}))

vi.mock('@/api/reviews', () => ({
  fetchProductReviews: mocks.fetchProductReviews,
  fetchReviewSummary: mocks.fetchReviewSummary,
}))

import ProductReviews from '@/components/ProductReviews.vue'

/**
 * 商品页评价区（I08-T03）。列表与汇总都由服务端过滤成「只有已通过」，
 * 这里只验证渲染、空态、分页与「正文按文本显示」。
 */
const PRODUCT_ID = '1'

function review(overrides: Partial<ProductReview> = {}): ProductReview {
  return {
    id: '1',
    rating: 5,
    content: '戴着很舒服',
    product_title: '云集蓝牙耳机',
    sku_code: 'EAR-BLACK',
    reviewer: 'd**',
    created_at: '2026-12-01T10:00:00Z',
    ...overrides,
  }
}

function page(
  items: ProductReview[],
  overrides: Partial<PageResult<ProductReview>> = {},
): PageResult<ProductReview> {
  return { items, page: 1, page_size: 5, total: items.length, ...overrides }
}

function summary(overrides: Partial<ReviewSummary> = {}): ReviewSummary {
  return { rating_average: '4.33', review_count: 3, ...overrides }
}

function mountReviews() {
  return mount(ProductReviews, { props: { productId: PRODUCT_ID } })
}

beforeEach(() => {
  mocks.fetchProductReviews.mockReset().mockResolvedValue(page([review()]))
  mocks.fetchReviewSummary.mockReset().mockResolvedValue(summary())
})

describe('ProductReviews', () => {
  it('[UNIT-FE-114][I08-T03] 汇总与列表都按商品 id 请求，平均值原样展示', async () => {
    mocks.fetchProductReviews.mockResolvedValue(page([review()], { total: 3 }))

    const wrapper = mountReviews()
    await flushPromises()

    expect(mocks.fetchReviewSummary).toHaveBeenCalledWith(PRODUCT_ID)
    expect(mocks.fetchProductReviews).toHaveBeenCalledWith(PRODUCT_ID, {
      page: 1,
      page_size: 5,
    })
    expect(wrapper.get('[data-test="review-summary"]').text()).toContain('4.33')
    expect(wrapper.get('[data-test="review-summary"]').text()).toContain('3 条评价')
    expect(wrapper.get('[data-test="review-row"]').text()).toContain('戴着很舒服')
    expect(wrapper.get('[data-test="review-row"]').text()).toContain('d**')
    expect(wrapper.get('[data-test="review-row"]').text()).toContain('★★★★★')
  })

  it('[UNIT-FE-115][I08-T03] 没有公开评价时显示空态，不给假数据也不给分页', async () => {
    mocks.fetchReviewSummary.mockResolvedValue(summary({ rating_average: '0.00', review_count: 0 }))
    mocks.fetchProductReviews.mockResolvedValue(page([]))

    const wrapper = mountReviews()
    await flushPromises()

    expect(wrapper.get('[data-test="review-empty"]').text()).toContain('还没有公开评价')
    expect(wrapper.get('[data-test="review-summary"]').text()).toContain('还没有评价')
    expect(wrapper.find('[data-test="review-prev"]').exists()).toBe(false)
  })

  it('[UNIT-FE-116][I08-T03] 分页：首页禁用上一页，下一页请求 page=2', async () => {
    mocks.fetchProductReviews
      .mockResolvedValueOnce(page([review()], { total: 12 }))
      .mockResolvedValueOnce(page([review({ id: '6', content: '第二页评价' })], { page: 2, total: 12 }))

    const wrapper = mountReviews()
    await flushPromises()

    const prev = wrapper.get('[data-test="review-prev"]')
    expect(prev.attributes('disabled')).toBeDefined()
    expect(wrapper.get('.review-pager').text()).toContain('第 1 / 3 页')

    await wrapper.get('[data-test="review-next"]').trigger('click')
    await flushPromises()

    expect(mocks.fetchProductReviews).toHaveBeenLastCalledWith(PRODUCT_ID, {
      page: 2,
      page_size: 5,
    })
    expect(wrapper.get('[data-test="review-row"]').text()).toContain('第二页评价')
    expect(wrapper.get('.review-pager').text()).toContain('第 2 / 3 页')
  })

  it('[UNIT-FE-117][I08-T03] 脚本与标签按文本显示，不生成 DOM 节点', async () => {
    const raw = "<script>alert('x')</script>"
    mocks.fetchProductReviews.mockResolvedValue(page([review({ content: raw })]))
    mocks.fetchReviewSummary.mockResolvedValue(summary({ review_count: 1 }))

    const wrapper = mountReviews()
    await flushPromises()

    expect(wrapper.find('script').exists()).toBe(false)
    expect(wrapper.get('[data-test="review-row"]').text()).toContain(raw)
    // 不能出现被「转义成实体」再显示一次的双重转义
    expect(wrapper.get('[data-test="review-row"]').text()).not.toContain('&lt;')
  })

  it('[UNIT-FE-118][I08-T03] 加载失败展示原因并可重试', async () => {
    mocks.fetchProductReviews.mockRejectedValueOnce(new Error('评价加载失败')).mockResolvedValue(page([review()]))
    mocks.fetchReviewSummary.mockResolvedValue(summary())

    const wrapper = mountReviews()
    await flushPromises()

    expect(wrapper.get('.empty').text()).toContain('评价加载失败')

    await wrapper.get('.empty button').trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-test="review-row"]').text()).toContain('戴着很舒服')
  })
})
