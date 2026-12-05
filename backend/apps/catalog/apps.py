from django.apps import AppConfig


class CatalogConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.catalog"
    verbose_name = "商品"

    def ready(self):
        # 注册图片回收信号：删行/删商品/换图时把孤儿文件清掉。
        from . import signals  # noqa: F401
