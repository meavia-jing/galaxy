from django.apps import AppConfig
from django.contrib.admin import apps as admin_apps

# 注意：这里不能 ``from django.contrib.admin.apps import AdminConfig``。
# 那个类自带 ``default = True``，一旦出现在本模块命名空间里，Django 扫描
# "apps.core" 时会把它也算成一个候选配置，直接抛「多于一个默认 AppConfig」。


class CoreConfig(AppConfig):
    # 本模块有两个 AppConfig 子类，必须指明哪个属于 "apps.core" 这一项。
    default = True
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.core"
    verbose_name = "基础能力"


class ShopAdminConfig(admin_apps.AdminConfig):
    """把 ``django.contrib.admin`` 的默认站点换成云集商城自己的站点。

    在 ``INSTALLED_APPS`` 里用它替代 ``django.contrib.admin`` 即可：
    所有 ``@admin.register`` 会自动注册到 ``ShopAdminSite``，各 app 的
    ``admin.py`` 一行都不用改。
    """

    # CoreConfig 已经占了 "apps.core" 这个默认位；这里显式关掉，否则两处都
    # 声明 default=True 时同样会报「多于一个默认 AppConfig」。
    default = False
    default_site = "apps.core.admin_site.ShopAdminSite"
