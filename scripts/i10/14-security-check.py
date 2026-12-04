"""I10-T03 安全自查：把验收清单第一条变成一条可复现命令。

覆盖 `docs/plans/I10.md` §2 I10-T03 的安全四项：
  对象级权限 / CSRF / 上传 / XSS / 失效令牌（外加生产配置自检）。

与 pytest 的区别：这里用真实 HTTP（Django test client 走完整中间件链）**逐条打印**
请求与响应，便于人工对照验收清单判定；断言独立书写，不复用 `tests/` 的 fixture。
临时数据统一带 ``i10sec_`` 前缀，结束时自清理。

用法（仓库根目录）：

    .venv\\Scripts\\python.exe scripts\\i10\\14-security-check.py
    .venv\\Scripts\\python.exe scripts\\i10\\14-security-check.py --markdown
    .venv\\Scripts\\python.exe scripts\\i10\\14-security-check.py --only authz

退出码：0 全通过；1 存在失败项。
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.development")

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402

RESULTS: list[tuple[str, str, bool, str]] = []
SUFFIX = uuid.uuid4().hex[:8]
PREFIX = f"i10sec_{SUFFIX}_"

if "testserver" not in settings.ALLOWED_HOSTS:
    settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, "testserver"]

# 本脚本会故意制造 400/403/404；只静音「请求被业务规则拒绝」那一类日志。
for noisy in ("django.request",):
    logging.getLogger(noisy).setLevel(logging.ERROR)


def record(check_id: str, group: str, ok: bool, detail: str) -> None:
    RESULTS.append((check_id, group, ok, detail))
    mark = "PASS" if ok else "FAIL"
    print(f"[{mark}] {check_id:<9} {detail}")


def code_of(response) -> str:
    data = getattr(response, "data", None) or {}
    return ((data.get("error") or {}) or {}).get("code", "")


def status_of(response) -> int:
    return int(getattr(response, "status_code", 0))


def body_text(response) -> str:
    try:
        return json.dumps(response.data, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        return str(getattr(response, "content", b""))[:400]


# --- 造数 -------------------------------------------------------------------
from django.contrib.auth import get_user_model  # noqa: E402
from rest_framework.test import APIClient  # noqa: E402

from apps.accounts.models import Address  # noqa: E402
from apps.cart.models import CartItem  # noqa: E402
from apps.catalog.models import Category, Product, SKU  # noqa: E402
from apps.cms.models import ContentPage, PublishStatus  # noqa: E402
from apps.notifications.models import Notification  # noqa: E402
from apps.orders.models import Order, OrderItem  # noqa: E402
from apps.support.models import Conversation  # noqa: E402

User = get_user_model()
CREATED_USERS: list = []


def make_user(tag: str, **extra):
    user = User.objects.create_user(
        username=f"{PREFIX}{tag}", password="Pass2026!", **extra
    )
    CREATED_USERS.append(user)
    return user


def client_for(user, *, api: bool = True) -> APIClient:
    """api=True 用 Bearer；api=False 用 Cookie 会话（用于 CSRF 检查）。"""
    client = APIClient()
    if user is not None:
        client.force_authenticate(user=user)
    return client


def make_catalog():
    category = Category.objects.order_by("pk").first()
    if category is None:
        raise SystemExit("演示库没有分类，请先执行 manage.py seed_demo")
    product = Product.objects.create(
        category=category,
        title=f"安全自查商品-{SUFFIX}",
        slug=f"i10sec-{SUFFIX}",
        status=Product.Status.ACTIVE,
    )
    sku = SKU.objects.create(
        product=product, sku_code=f"I10SEC-{SUFFIX}", price="10.00", stock_total=100
    )
    return product, sku


def make_address(user) -> Address:
    return Address.objects.create(
        user=user,
        recipient="安全自查",
        phone="13800138000",
        province="上海市",
        city="上海市",
        district="浦东新区",
        detail=f"安全自查地址 {SUFFIX}",
        is_default=True,
    )


def make_order(user, sku) -> Order:
    order = Order.objects.create(
        user=user,
        subtotal=sku.price,
        payable_amount=sku.price,
        address_snapshot={"recipient": "安全自查", "phone": "13800138000", "detail": "自查"},
    )
    OrderItem.objects.create(
        order=order,
        sku=sku,
        product_title=sku.product.title,
        sku_code=sku.sku_code,
        attributes={},
        unit_price=sku.price,
        quantity=1,
        line_amount=sku.price,
    )
    return order


# --- 检查项 -----------------------------------------------------------------
def check_authz(owner, stranger, product, sku):
    """SEC-01~09 对象级权限：他人资源一律 404/403，且不泄露存在性。"""
    address = make_address(owner)
    order = make_order(owner, sku)
    cart = CartItem.objects.create(user=owner, sku=sku, quantity=2)
    notification = Notification.objects.create(
        user=owner,
        event_key=f"i10sec:authz:{SUFFIX}",
        title="自查通知",
        body="正文",
        category=Notification.Category.ORDER,
    )
    conversation = Conversation.objects.create(user=owner, order=order)

    stranger_client = client_for(stranger)

    checks = [
        (
            "SEC-01",
            "订单详情",
            "/api/v1/orders/{}/",
            (order.order_no,),
            "GET",
            None,
        ),
        ("SEC-02", "地址详情", "/api/v1/addresses/{}/", (address.pk,), "GET", None),
        ("SEC-03", "购物车项", "/api/v1/cart-items/{}/", (cart.pk,), "PATCH", {"quantity": 1}),
        ("SEC-04", "通知已读", "/api/v1/notifications/{}/read/", (notification.pk,), "POST", {}),
        ("SEC-05", "会话详情", "/api/v1/conversations/{}/", (conversation.pk,), "GET", None),
        ("SEC-06", "订单流水", "/api/v1/payments/?order_no={}", (order.order_no,), "GET", None),
        (
            "SEC-07",
            "评价提交",
            "/api/v1/orders/{}/items/{}/reviews/",
            (order.order_no, order.items.first().pk),
            "POST",
            {"rating": 5, "content": "越权"},
        ),
    ]
    for cid, label, path, args, method, payload in checks:
        url = path.format(*args)
        response = getattr(stranger_client, method.lower())(url, payload, format="json")
        ok = status_of(response) == 404
        record(cid, "authz", ok, f"{label} 他人访问 → {status_of(response)} {code_of(response)}")

    # 不泄露存在性：他人与不存在的响应体必须一字不差（request_id 每次都变，排除后比对）。
    other = stranger_client.get(f"/api/v1/orders/{order.order_no}/")
    missing = stranger_client.get("/api/v1/orders/20990101000000000NONE/")
    same = (other.data or {}).get("error") == (missing.data or {}).get("error")
    record(
        "SEC-08",
        "authz",
        same and status_of(other) == status_of(missing) == 404,
        f"他人订单与不存在订单 error 体一致（{status_of(other)}/{status_of(missing)}，一致={same}）",
    )

    normal = client_for(owner)
    ship = normal.post(f"/api/v1/orders/{order.order_no}/ship/", {}, format="json")
    record("SEC-09", "authz", status_of(ship) == 403, f"普通用户发货 → {status_of(ship)}")

    queue = normal.get("/api/v1/support/conversations/")
    record("SEC-10", "authz", status_of(queue) == 403, f"普通用户进客服队列 → {status_of(queue)}")


def check_csrf():
    """SEC-11~14 Cookie 认证写接口必须带 X-CSRFToken，且头与 Cookie 一致。"""

    def cookie_client(user) -> APIClient:
        client = APIClient(enforce_csrf_checks=True)
        client.force_login(user)
        return client

    victim = make_user("csrf")

    client = cookie_client(victim)
    no_header = client.post("/api/v1/auth/refresh/")
    record(
        "SEC-11",
        "csrf",
        status_of(no_header) == 403 and code_of(no_header) == "CSRF_FAILED",
        f"refresh 缺 X-CSRFToken → {status_of(no_header)} {code_of(no_header)}",
    )

    client = cookie_client(victim)
    client.cookies["csrftoken"] = "a" * 32
    mismatch = client.post("/api/v1/auth/refresh/", HTTP_X_CSRFTOKEN="b" * 32)
    record(
        "SEC-12",
        "csrf",
        status_of(mismatch) == 403,
        f"refresh 头与 Cookie 不一致 → {status_of(mismatch)} {code_of(mismatch)}",
    )

    client = cookie_client(victim)
    logout = client.post("/api/v1/auth/logout/")
    record("SEC-13", "csrf", status_of(logout) == 403, f"logout 缺 X-CSRFToken → {status_of(logout)}")

    # 会话 Cookie 不能单独发起写操作：DRF 只挂 JWT，没有 SessionAuthentication，
    # 因此「跨站带上登录 Cookie 改状态」这条路在服务端就不存在。
    victim2 = make_user("csrf2")
    notification = Notification.objects.create(
        user=victim2,
        event_key=f"i10sec:csrf:{SUFFIX}",
        title="跨站写",
        body="正文",
        category=Notification.Category.ORDER,
    )
    client = cookie_client(victim2)
    csrf_hit = client.post(f"/api/v1/notifications/{notification.pk}/read/")
    notification.refresh_from_db()
    record(
        "SEC-14",
        "csrf",
        status_of(csrf_hit) in {401, 403} and notification.read_at is None,
        f"仅会话 Cookie 的通知已读 → {status_of(csrf_hit)}，库内仍未读={notification.read_at is None}",
    )


def check_upload():
    """SEC-15~18 上传校验：扩展名白名单 + 内容解码 + 尺寸/大小上限 + 地址协议。"""
    from django.core.files.uploadedfile import SimpleUploadedFile
    from django.core.exceptions import ValidationError

    from common.images import validate_image_file, validate_image_path

    fake = SimpleUploadedFile("shell.png", b"<?php echo 1; ?>", content_type="image/png")
    try:
        validate_image_file(fake)
        rejected = False
        detail = "未拒绝"
    except ValidationError as exc:
        rejected = True
        detail = str(exc.messages[0])
    record("SEC-15", "upload", rejected, f"伪装成 png 的 PHP → {'拒绝' if rejected else '放行'}（{detail}）")

    bad_ext = SimpleUploadedFile("shell.svg", b"<svg onload=alert(1)>", content_type="image/svg+xml")
    try:
        validate_image_file(bad_ext)
        rejected = False
        detail = "未拒绝"
    except ValidationError as exc:
        rejected = True
        detail = str(exc.messages[0])
    record("SEC-16", "upload", rejected, f"非白名单扩展名 .svg → {'拒绝' if rejected else '放行'}（{detail}）")

    huge = SimpleUploadedFile("big.png", b"\x00" * (5 * 1024 * 1024 + 1), content_type="image/png")
    try:
        validate_image_file(huge)
        rejected = False
        detail = "未拒绝"
    except ValidationError as exc:
        rejected = True
        detail = str(exc.messages[0])
    record("SEC-17", "upload", rejected, f"超过 5 MB → {'拒绝' if rejected else '放行'}（{detail}）")

    protocols_ok = True
    for bad in ("javascript:alert(1)", "data:image/png;base64,AAA", "//evil.example/x.png"):
        try:
            validate_image_path(bad)
            protocols_ok = False
        except ValidationError:
            pass
    record("SEC-18", "upload", protocols_ok, "图片地址拒绝 javascript:/data:/协议相对地址")


def check_xss():
    """SEC-19~21 存储型 XSS：CMS 富文本入库即净化；评价正文按纯文本；前端无 v-html。"""
    from common.sanitizer import sanitize_html

    payload = "<script>alert('x')</script><img src=x onerror=alert(1)><a href='javascript:1'>x</a>"
    cleaned = sanitize_html(payload)
    safe = "<script" not in cleaned and "onerror" not in cleaned and "javascript:" not in cleaned
    record("SEC-19", "xss", safe, f"富文本净化后无可执行片段（{len(cleaned)} 字符）")

    page = ContentPage.objects.create(
        title=f"自查页面 {SUFFIX}",
        slug=f"i10sec-{SUFFIX}",
        body=payload,
        status=PublishStatus.PUBLISHED,
    )
    anonymous = APIClient()
    response = anonymous.get(f"/api/v1/pages/{page.slug}/")
    text = body_text(response)
    safe = status_of(response) == 200 and "<script" not in text and "onerror" not in text
    record("SEC-20", "xss", safe, f"CMS 公开接口输出无可执行片段（{status_of(response)}）")

    frontend = ROOT / "frontend" / "src"
    # 只认真正的指令用法（`v-html=` / `innerHTML =`），注释里提到的不算。
    usage = re.compile(r"\bv-html\s*=|\binnerHTML\s*=|\bdangerouslySetInnerHTML\b")
    hits = []
    for path in frontend.rglob("*"):
        if path.suffix not in {".vue", ".ts", ".tsx"}:
            continue
        try:
            content = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if usage.search(content):
            hits.append(str(path.relative_to(ROOT)))
    record(
        "SEC-21",
        "xss",
        not hits,
        f"前端 v-html / innerHTML 实际用法扫描：{('无' if not hits else hits)}",
    )


def check_tokens():
    """SEC-22~25 失效令牌：登出/改密/停用后旧 access 必须 401；畸形令牌不得 500。"""
    from rest_framework_simplejwt.tokens import RefreshToken

    user = make_user("tok")
    refresh = RefreshToken.for_user(user)
    refresh["auth_version"] = user.auth_version
    access = str(refresh.access_token)
    access_obj = refresh.access_token
    access_obj["auth_version"] = user.auth_version
    access = str(access_obj)

    def probe(token: str):
        client = APIClient()
        return client.get("/api/v1/users/me/", HTTP_AUTHORIZATION=f"Bearer {token}")

    alive = probe(access)
    record("SEC-22", "token", status_of(alive) == 200, f"有效 access 读 /users/me/ → {status_of(alive)}")

    user.auth_version += 1  # 等价于登出 / 改密：认证层把旧令牌判死
    user.save(update_fields=["auth_version"])
    dead = probe(access)
    record("SEC-23", "token", status_of(dead) == 401, f"登出（auth_version+1）后旧 access → {status_of(dead)}")

    inactive = make_user("tok2")
    r2 = RefreshToken.for_user(inactive)
    r2["auth_version"] = inactive.auth_version
    a2 = r2.access_token
    a2["auth_version"] = inactive.auth_version
    inactive.is_active = False
    inactive.save(update_fields=["is_active"])
    disabled = probe(str(a2))
    record(
        "SEC-24",
        "token",
        status_of(disabled) == 401,
        f"账号停用后旧 access → {status_of(disabled)}",
    )

    bads = {
        "乱码": "not-a-jwt",
        "篡改签名": str(a2)[:-4] + "AAAA",
        "空串": "",
    }
    results = {name: status_of(probe(tok)) for name, tok in bads.items()}
    ok = all(code in {401, 403} for code in results.values())
    record("SEC-25", "token", ok, f"畸形令牌全部 401/403，无 500：{results}")


def check_production_config():
    """SEC-26~28 生产配置：check --deploy 干净、密钥缺失即失败、安全开关到位。"""
    import subprocess

    env = dict(os.environ)
    env.update(
        {
            "DJANGO_SETTINGS_MODULE": "config.settings.production",
            # 长度与随机性都够，避免 W009 干扰「配置本身是否到位」的判断。
            "DJANGO_SECRET_KEY": "i10-deploy-check-" + uuid.uuid4().hex + uuid.uuid4().hex,
            "DJANGO_ALLOWED_HOSTS": "127.0.0.1",
            "DB_ENGINE": "mysql",
        }
    )
    proc = subprocess.run(
        [sys.executable, "manage.py", "check", "--deploy"],
        cwd=ROOT / "backend",
        env=env,
        capture_output=True,
        text=True,
    )
    output = (proc.stdout + proc.stderr).strip()
    issues = [line for line in output.splitlines() if line.startswith(("?:", "WARNINGS", "ERRORS"))]
    record(
        "SEC-26",
        "config",
        proc.returncode == 0 and "no issues" in output,
        f"check --deploy → {output.splitlines()[-1] if output else 'no output'}"
        + (f"（{issues}）" if issues else ""),
    )

    proc = subprocess.run(
        [sys.executable, "manage.py", "check"],
        cwd=ROOT / "backend",
        env={**env, "DJANGO_SECRET_KEY": ""},
        capture_output=True,
        text=True,
    )
    output = (proc.stdout + proc.stderr).strip()
    record(
        "SEC-27",
        "config",
        proc.returncode != 0 and "DJANGO_SECRET_KEY" in output,
        f"生产缺 DJANGO_SECRET_KEY → 启动失败（退出码 {proc.returncode}）",
    )

    from config.settings import production as prod

    flags = {
        "SESSION_COOKIE_SECURE": prod.SESSION_COOKIE_SECURE,
        "CSRF_COOKIE_SECURE": prod.CSRF_COOKIE_SECURE,
        "SECURE_CONTENT_TYPE_NOSNIFF": prod.SECURE_CONTENT_TYPE_NOSNIFF,
        "X_FRAME_OPTIONS=DENY": prod.X_FRAME_OPTIONS == "DENY",
        "SECURE_HSTS_SECONDS>0": prod.SECURE_HSTS_SECONDS > 0,
        "SECURE_REFERRER_POLICY": prod.SECURE_REFERRER_POLICY == "same-origin",
    }
    record("SEC-28", "config", all(flags.values()), f"生产安全开关：{flags}")


# --- 收尾 -------------------------------------------------------------------
def cleanup() -> None:
    pks = [u.pk for u in CREATED_USERS if u.pk]
    products = Product.objects.filter(slug__endswith=SUFFIX)
    safe_ops = [
        ("会话", lambda: Conversation.objects.filter(user_id__in=pks).delete()),
        ("通知", lambda: Notification.objects.filter(user_id__in=pks).delete()),
        ("购物车", lambda: CartItem.objects.filter(user_id__in=pks).delete()),
        ("订单", lambda: Order.objects.filter(user_id__in=pks).delete()),
        ("地址", lambda: Address.objects.filter(user_id__in=pks).delete()),
        ("商品", lambda: products.delete()),
        ("页面", lambda: ContentPage.objects.filter(slug__endswith=SUFFIX).delete()),
        ("用户", lambda: User.objects.filter(pk__in=pks).delete()),
    ]
    for label, fn in safe_ops:
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            print(f"[WARN] 清理{label}失败：{exc}")

    leftover = User.objects.filter(username__startswith=f"i10sec_{SUFFIX}").count()
    if leftover:
        print(f"[WARN] 仍有 {leftover} 个自查用户残留，请手工清理")


def main() -> int:
    parser = argparse.ArgumentParser(description="I10-T03 安全自查")
    parser.add_argument("--markdown", action="store_true", help="按 Markdown 表格输出")
    parser.add_argument(
        "--only",
        choices=["authz", "csrf", "upload", "xss", "token", "config"],
        help="只跑某一组",
    )
    args = parser.parse_args()

    owner = make_user("owner")
    stranger = make_user("stranger")
    product, sku = make_catalog()

    groups = {"authz": check_authz, "csrf": check_csrf, "upload": check_upload,
              "xss": check_xss, "token": check_tokens, "config": check_production_config}
    try:
        for name, fn in groups.items():
            if args.only and args.only != name:
                continue
            if name == "authz":
                fn(owner, stranger, product, sku)
            else:
                fn()
    finally:
        cleanup()

    passed = sum(1 for *_, ok, _ in [(c, g, ok, d) for c, g, ok, d in RESULTS] if ok)
    total = len(RESULTS)
    print()
    print(f"安全自查 {passed}/{total} 通过")
    if args.markdown:
        print()
        print("| 编号 | 分组 | 结论 | 证据 |")
        print("| --- | --- | --- | --- |")
        for cid, group, ok, detail in RESULTS:
            print(f"| {cid} | {group} | {'通过' if ok else '失败'} | {detail} |")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
