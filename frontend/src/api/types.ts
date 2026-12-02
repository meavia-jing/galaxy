import type { ItemReview } from './reviewTypes'
import type { Coupon } from './couponTypes'

export type { Coupon, CouponStatus, CouponTemplate } from './couponTypes'
export type {
  ItemReview,
  ProductReview,
  ReviewStatus,
  ReviewSummary,
  SubmittedReview,
} from './reviewTypes'
export type {
  MarkReadResult,
  NotificationCategory,
  NotificationItem,
  ReadAllResult,
  UnreadCount,
} from './notificationTypes'

export interface Category {
  id: string
  name: string
  slug: string
  parent_id: string | number | null
  sort_order: number
}

export interface ProductSummary {
  id: string
  title: string
  slug: string
  subtitle: string
  category_id: string
  category_name: string
  price_min: string
  price_max: string
  cover_image: string
  is_featured: boolean
}

export interface Sku {
  id: string
  sku_code: string
  attributes: Record<string, string>
  price: string
  stock_available: number
  is_active: boolean
}

export interface ProductImage {
  id: string
  path: string
  alt_text: string
  sort_order: number
}

export interface ProductDetail extends ProductSummary {
  description: string
  images: ProductImage[]
  skus: Sku[]
}

export interface Banner {
  id: string
  title: string
  image_path: string
  target_url: string
  sort_order: number
}

export interface ContentPage {
  slug: string
  title: string
  body: string
  published_at: string
}

export interface PageResult<T> {
  items: T[]
  page: number
  page_size: number
  total: number
}

export interface UserProfile {
  id: string
  username: string
  nickname: string
  email: string
  role: string
  must_change_password: boolean
  date_joined: string
}

/** 收货地址，字段与 `accounts.AddressSerializer` 对齐。 */
export interface Address {
  id: string
  recipient: string
  phone: string
  province: string
  city: string
  district: string
  detail: string
  is_default: boolean
  created_at: string
  updated_at: string
}

export type AddressPayload = Pick<
  Address,
  'recipient' | 'phone' | 'province' | 'city' | 'district' | 'detail' | 'is_default'
>

export const ADDRESS_FIELDS: Array<keyof AddressPayload> = [
  'recipient',
  'phone',
  'province',
  'city',
  'district',
  'detail',
]

export function formatPrice(value: string | number): string {
  const num = typeof value === 'number' ? value : Number.parseFloat(value || '0')
  // 后端返回空串或脏数据时回落到 0.00，避免界面上出现 ¥NaN
  return (Number.isFinite(num) ? num : 0).toFixed(2)
}

/** 购物车项，字段与 `cart.CartItemSerializer` 对齐。 */
export interface CartItem {
  id: string
  sku_id: string
  product_id: string
  product_title: string
  sku_code: string
  attributes: Record<string, string>
  unit_price: string
  quantity: number
  line_amount: string
  selected: boolean
  stock_available: number
  available: boolean
  unavailable_reason: string
}

/** `GET /api/v1/cart/` 的汇总体。小计一律由服务端计算。 */
export interface CartSummary {
  items: CartItem[]
  selected_count: number
  subtotal: string
  has_unavailable: boolean
}

/** 报价行，字段与 `orders.serializers.QuoteLineSerializer` 对齐。 */
export interface QuoteLine {
  sku_id: string
  product_id: string
  product_title: string
  sku_code: string
  attributes: Record<string, string>
  unit_price: string
  quantity: number
  line_amount: string
  available: boolean
  unavailable_reason: string
}

/** 报价中的收货地址快照（仅本人在用，不含 user）。 */
export interface QuoteAddress {
  id: string
  recipient: string
  phone: string
  province: string
  city: string
  district: string
  detail: string
  full_address: string
}

/** `POST /api/v1/checkout/quote/`。金额只读服务端，不读前端计算值。 */
export interface Quote {
  items: QuoteLine[]
  item_count: number
  subtotal: string
  discount_amount: string
  shipping_amount: string
  payable_amount: string
  address: QuoteAddress | null
  can_submit: boolean
  blocking_reasons: string[]
  /** 本单选中的券；旧版后端不返回时为 null。 */
  coupon?: Coupon | null
  /** 当前小计下可选的券；不可用的也在这里，带具体原因。 */
  coupon_options?: Coupon[]
}

export interface QuoteRequest {
  items?: Array<{ sku_id: string; quantity: number }>
  address_id?: string | null
  expected_total?: string | null
  coupon_id?: string | null
}

/** 订单项快照：下单当时的标题/规格/单价，改商品不回溯。 */
export interface OrderItemSnapshot {
  id: number
  sku_id: string | null
  product_title: string
  sku_code: string
  attributes: Record<string, string>
  unit_price: string
  quantity: number
  line_amount: string
  /** 本人对这条订单项的评价；未评价为 null。 */
  review: ItemReview | null
  /** 是否显示提交入口：本人 + 已完成 + 尚未评价，由服务端判定。 */
  can_review: boolean
}

/** 订单状态机：`pending_payment → paid → shipped → completed`，取消/关闭为支线终态。 */
export type OrderStatus =
  | 'pending_payment'
  | 'paid'
  | 'shipped'
  | 'completed'
  | 'cancelled'
  | 'closed'

/** 服务端给出的可用动作，是「按钮该不该出现」的唯一口径，前端不得按 status 猜。 */
export type OrderAllowedAction = 'pay' | 'cancel' | 'ship' | 'confirm_receipt'

/** 模拟支付的三种结果：成功 / 失败 / 用户中止。 */
export type MockPaymentResult = 'success' | 'failed' | 'cancelled'

/** `POST /api/v1/checkout/orders/` 的响应；金额与地址均来自下单当时的快照。 */
export interface Order {
  id: string
  order_no: string
  status: OrderStatus
  status_display: string
  subtotal: string
  discount_amount: string
  shipping_amount: string
  payable_amount: string
  address: QuoteAddress | null
  items: OrderItemSnapshot[]
  created_at: string
  expires_at: string | null
  paid_at: string | null
  shipped_at: string | null
  completed_at: string | null
  cancelled_at: string | null
  closed_at: string | null
  cancel_reason: string
  /** 当前操作者可执行的动作；`paid` 之后普通用户拿不到 `cancel`。 */
  allowed_actions: OrderAllowedAction[]
  /** 下单时使用的券号快照；I06 之前的旧订单为空串。 */
  coupon_no?: string
  /** 下单时的券名快照；旧订单为空串。 */
  coupon_title?: string
  /** 同幂等键重放时为 true，此时不应提示「已创建新订单」。 */
  replayed: boolean
  /** 取消接口专用：本次是否真的释放了库存（重复取消为 false）。 */
  stock_released: boolean
}

/** 订单状态日志一行，字段与 `orders.serializers.OrderEventSerializer` 对齐。 */
export interface OrderEvent {
  id: number
  event_type: 'created' | 'paid' | 'shipped' | 'completed' | 'cancelled' | 'closed'
  event_type_display: string
  from_status: string
  to_status: string
  to_status_display: string
  source: 'user' | 'operator' | 'system'
  source_display: string
  created_at: string
}

/** `GET /api/v1/orders/<order_no>/`：详情比创建响应多一段状态日志。 */
export interface OrderDetail extends Order {
  events: OrderEvent[]
}

/** `GET /api/v1/payments/` 的一条模拟支付流水；金额只来自订单，`is_mock` 恒为 true。 */
export interface PaymentRecord {
  id: string
  attempt_no: string
  order_no: string
  order_status: OrderStatus
  order_status_display: string
  result: MockPaymentResult
  result_display: string
  amount: string
  is_mock: boolean
  note: string
  created_at: string
  replayed: boolean
}

/** `GET /api/v1/orders/` 的列表行。 */
export interface OrderSummary {
  id: string
  order_no: string
  status: OrderStatus
  status_display: string
  payable_amount: string
  item_count: number
  titles: string[]
  created_at: string
  expires_at: string | null
  cancelled_at: string | null
  closed_at: string | null
}

export interface OrderCreateRequest {
  items?: Array<{ sku_id: string; quantity: number }>
  address_id?: string | null
  expected_total?: string | null
  coupon_id?: string | null
  idempotency_key?: string
}
