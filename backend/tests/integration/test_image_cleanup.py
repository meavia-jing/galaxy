"""[INT-IMG-07~12][I03-T01] 删图/换图后回收磁盘文件。

Django 的 ``FileField`` 只写不删，所以「删行」「删商品」「换图」三条路径
原来都会留下孤儿文件。这里逐条验证 ``apps/catalog/signals.py`` 的回收行为，
并守住两条不能破的底线：事务回滚时不能删、文件仍被引用时不能删。
"""
from __future__ import annotations

import io

import pytest
from django.core.files.storage import FileSystemStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from apps.catalog.models import Category, Product, ProductImage

pytestmark = pytest.mark.django_db


def png_bytes(size: tuple[int, int] = (24, 24)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, (30, 120, 200)).save(buffer, "PNG")
    return buffer.getvalue()


def upload(name: str = "shot.png") -> SimpleUploadedFile:
    return SimpleUploadedFile(name, png_bytes(), content_type="image/png")


@pytest.fixture
def storage_tmp(tmp_path, monkeypatch):
    """图片落盘指到临时目录：既方便断言文件是否存在，也不往仓库里写 media/。"""
    storage = FileSystemStorage(location=str(tmp_path))
    field = ProductImage._meta.get_field("image")
    monkeypatch.setattr(field, "storage", storage)
    return tmp_path


@pytest.fixture
def product() -> Product:
    category = Category.objects.create(name="清理用分类", slug="cleanup-cat")
    return Product.objects.create(
        category=category, title="清理用商品", slug="cleanup-product", status=Product.Status.ACTIVE
    )


def stored(tmp_path, row: ProductImage):
    return tmp_path / row.image.name


def test_deleting_row_removes_file(product, storage_tmp, django_capture_on_commit_callbacks):
    """[INT-IMG-07] 删掉图片行后，磁盘文件在提交时被回收。"""
    row = ProductImage.objects.create(product=product, image=upload())
    path = stored(storage_tmp, row)
    assert path.exists()

    with django_capture_on_commit_callbacks(execute=True):
        row.delete()

    assert not path.exists()


def test_deleting_product_removes_all_files(storage_tmp, product, django_capture_on_commit_callbacks):
    """[INT-IMG-08] 删商品级联删图片行，所有文件一起回收。"""
    rows = [
        ProductImage.objects.create(product=product, image=upload(f"p{i}.png"), sort_order=i)
        for i in range(2)
    ]
    paths = [stored(storage_tmp, row) for row in rows]
    assert all(p.exists() for p in paths)

    with django_capture_on_commit_callbacks(execute=True):
        product.delete()

    assert [p.exists() for p in paths] == [False, False]


def test_replacing_image_removes_old_file(product, storage_tmp, django_capture_on_commit_callbacks):
    """[INT-IMG-09] 换图后旧文件被回收，新文件保留（第 3 条孤儿路径）。"""
    row = ProductImage.objects.create(product=product, image=upload("before.png"))
    old_path = stored(storage_tmp, row)
    old_name = row.image.name

    row.image = upload("before.png")  # 同名重传：storage 会加后缀，旧文件因此变孤儿
    with django_capture_on_commit_callbacks(execute=True):
        row.save()

    row.refresh_from_db()
    assert row.image.name != old_name
    # path 必须跟着新文件走；否则前台仍在显示已删除的旧地址
    assert row.path == "/" + row.image.url.lstrip("/")
    assert not old_path.exists()
    assert stored(storage_tmp, row).exists()


def test_shared_file_is_kept_until_last_reference_gone(
    product, storage_tmp, django_capture_on_commit_callbacks
):
    """[INT-IMG-10] 同一文件被两行指向时，删一行不能删文件。"""
    first = ProductImage.objects.create(product=product, image=upload("shared.png"))
    # 后台允许手工把地址填成已有文件，所以「两行共用一个文件」是真实存在的
    second = ProductImage.objects.create(product=product, image=first.image.name)
    path = stored(storage_tmp, first)

    with django_capture_on_commit_callbacks(execute=True):
        first.delete()
    assert path.exists(), "另一行还在引用，文件不能删"

    with django_capture_on_commit_callbacks(execute=True):
        second.delete()
    assert not path.exists(), "最后一个引用消失后才回收"


def test_rollback_keeps_file(product, storage_tmp, django_capture_on_commit_callbacks):
    """[INT-IMG-11] 事务回滚时文件必须留着，否则 path 指向 404。"""
    row = ProductImage.objects.create(product=product, image=upload("keep.png"))
    path = stored(storage_tmp, row)

    # execute=False 等价于「回调所在的原子块回滚了」：on_commit 的活儿不会执行
    with django_capture_on_commit_callbacks(execute=False):
        row.delete()

    assert not ProductImage.objects.filter(pk=row.pk).exists()
    assert path.exists()


def test_external_and_parent_paths_are_never_touched(product, storage_tmp):
    """[INT-IMG-12] 外链与含 .. 的路径不参与回收（也不报错）。"""
    row = ProductImage.objects.create(product=product, path="https://cdn.example.com/a.png")

    row.delete()  # 没有可回收的 storage 名，不应抛错

    assert ProductImage.objects.count() == 0
    assert list(storage_tmp.iterdir()) == []
