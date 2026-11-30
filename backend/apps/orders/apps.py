"""订单域：报价（I04-T02）与订单创建（I04-T03 起）共用。

报价阶段只读，不建表；订单模型在 I04-T03 落地后追加到本模块。
"""
from django.apps import AppConfig


class OrdersConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.orders"
    verbose_name = "订单"
