"""删除或替换商品图片时回收磁盘文件。

``FileField`` 只负责写、不负责删，于是三条常见路径都会留下再也不被引用的
孤儿文件：

1. 后台删掉一行图片（``post_delete``）；
2. 删掉整个商品（级联删除图片行，同样触发 ``post_delete``）；
3. 编辑时换一张图（旧文件在库里已经找不到名字了）。

第 3 条最隐蔽：运营「更新主图」每换一次就多一个死文件，界面上毫无提示。

两个不能省的细节：

* **提交后再删**。删除可能发生在一个之后会回滚的事务里；先删文件再回滚，
  库里的 ``path`` 就指向 404。统一走 ``transaction.on_commit``。
* **删前复查引用**。``path`` 是自由文本字段，后台可以手工填成已有文件，
  ``seed_demo`` 也复用同名图；同一文件被多行指向时不能删。
"""
from __future__ import annotations

import logging
from pathlib import Path

from django.db import transaction
from django.db.models import Q
from django.db.models.signals import post_delete, post_save, pre_save
from django.dispatch import receiver

from .models import ProductImage

logger = logging.getLogger(__name__)

# pre_save 只能看到「即将写入」的旧状态，名字要暂存到实例上交给 post_save。
PENDING_ATTR = "_replaced_image_name"


def storage_name(value) -> str:
    """收敛成 storage 内的相对名；外链、绝对路径、空值一律返回空串。

    只处理 ``products/xxx.png`` 这种相对名，因为 ``MEDIA_ROOT`` 之外的东西
    （CDN 外链、手工填的 ``/media/...``）删不删都不该由这里决定。
    """
    raw = getattr(value, "name", value)
    if not isinstance(raw, str):
        return ""
    raw = raw.strip()
    if not raw or raw.startswith(("/", "//", "http://", "https://")):
        return ""
    if ".." in Path(raw).parts:
        return ""
    return raw


def _schedule_unlink(name: str) -> None:
    name = storage_name(name)
    if name:
        transaction.on_commit(lambda: _unlink_if_unreferenced(name))


def _unlink_if_unreferenced(name: str) -> None:
    storage = ProductImage._meta.get_field("image").storage
    clash = Q(image=name)
    try:
        url = storage.url(name)
    except Exception:  # pragma: no cover - 自定义 storage 可能不支持 url()
        url = ""
    if url:
        # path 与 image.url 是一一对应的（save() 里自动镜像），所以两种指向都要查。
        clash |= Q(path=url)
    if ProductImage.objects.filter(clash).exists():
        logger.info("商品图片仍被引用，跳过删除 name=%s", name)
        return
    try:
        storage.delete(name)
    except Exception:  # noqa: BLE001 - 回收失败不该让已经提交的请求变成 500
        logger.exception("商品图片回收失败 name=%s", name)


@receiver(pre_save, sender=ProductImage)
def remember_replaced_file(sender, instance, **kwargs):
    """换图时记下旧名字。

    不能在 ``pre_save`` 里直接排队：此时新文件还没落盘，而自动提交模式下
    ``on_commit`` 会立刻执行，旧图先被删、新图再写失败就两头空。留到
    ``post_save`` 再排队。
    """
    if not instance.pk:
        return
    new = instance.image
    if not new or getattr(new, "_committed", True):
        return  # 没有上传新文件
    old = sender.objects.filter(pk=instance.pk).values_list("image", flat=True).first()
    if old:
        setattr(instance, PENDING_ATTR, old)


@receiver(post_save, sender=ProductImage)
def collect_replaced_file(sender, instance, **kwargs):
    """新文件已落盘，旧文件可以进回收队列了。"""
    old = getattr(instance, PENDING_ATTR, "")
    if old:
        setattr(instance, PENDING_ATTR, "")  # 同一实例再 save 时不要重复排队
        _schedule_unlink(old)


@receiver(post_delete, sender=ProductImage)
def collect_deleted_file(sender, instance, **kwargs):
    """删行或级联删除商品：文件进回收队列。"""
    _schedule_unlink(getattr(instance.image, "name", "") or "")
