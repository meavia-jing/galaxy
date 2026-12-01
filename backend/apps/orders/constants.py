"""订单领域常量。"""

from datetime import timedelta

# 待支付订单的支付时限；T04 的定时任务据此关闭超时订单。
PAYMENT_TTL = timedelta(minutes=30)

# 单价、小计与应付的量化精度（两位小数，Decimal 上下文）。
CENT = "0.01"
