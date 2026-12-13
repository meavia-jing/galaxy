"""Base settings shared by every environment.

Secrets are read from environment variables (see .env.example).
Nothing sensitive is committed to git.
"""
from datetime import timedelta
from pathlib import Path
import os

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent.parent
PROJECT_DIR = BASE_DIR.parent

load_dotenv(PROJECT_DIR / ".env")
load_dotenv(BASE_DIR / ".env")


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def env_bool(name: str, default: bool = False) -> bool:
    return env(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def env_list(name: str, default: str = "") -> list[str]:
    return [item.strip() for item in env(name, default).split(",") if item.strip()]


SECRET_KEY = env("DJANGO_SECRET_KEY", "dev-only-insecure-key-change-me")
DEBUG = env_bool("DJANGO_DEBUG", False)
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost")

INSTALLED_APPS = [
    # 自定义 AdminSite 子类（外观 + 首页），替代 "django.contrib.admin"；
    # 注册行为与默认站点完全一致，各 app 的 admin.py 无需改动。
    "apps.core.apps.ShopAdminConfig",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework_simplejwt.token_blacklist",
    "corsheaders",
    "drf_spectacular",
    "apps.accounts",
    "apps.catalog",
    "apps.cart",
    "apps.cms",
    "apps.coupons",
    "apps.orders",
    "apps.payments",
    "apps.notifications",
    "apps.reviews",
    "apps.support",
    "apps.core",
]

MIDDLEWARE = [
    # 放在最外层：任何路径的最终响应（含中间件短路与异常兜底）都补齐安全头；
    # 已带 CSP 的响应（如浏览器直访拒绝页）不会被覆盖。
    "common.middleware.SecurityHeadersMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "common.middleware.RequestIDMiddleware",
    "common.middleware.BrowserAPIGuardMiddleware",
    "common.middleware.EnvelopeErrorMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# --- Database ---------------------------------------------------------------
# Default is SQLite so the project runs on a machine without MariaDB.
# Set DB_ENGINE=mysql in .env to use MariaDB/MySQL (production target).
if env("DB_ENGINE", "sqlite") == "mysql":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.mysql",
            "NAME": env("DB_NAME", "shop"),
            "USER": env("DB_USER", "shop"),
            "PASSWORD": env("DB_PASSWORD", ""),
            "HOST": env("DB_HOST", "127.0.0.1"),
            "PORT": env("DB_PORT", "3306"),
            "OPTIONS": {
                "charset": "utf8mb4",
                "init_command": "SET sql_mode='STRICT_TRANS_TABLES'",
            },
            "CONN_MAX_AGE": 60,
            # 数据库重启/网络抖动后复用陈旧连接会直接 500：让 Django 在复用前做存活检查。
            # 生产演练（I10-T04）实测：无此项时 MariaDB 重启后 ready 持续 503，只能重启 gunicorn 恢复。
            "CONN_HEALTH_CHECKS": True,
            # 测试库显式指定字符集：Django 建 test_<NAME> 时默认继承**服务端**默认字符集，
            # 而 MariaDB 在某些发行版/--no-defaults 启动下默认是 latin1，
            # 中文夹具会直接 1366 Incorrect string value（I10-T03 双库对比时实测踩到）。
            "TEST": {
                "CHARSET": "utf8mb4",
                "COLLATION": "utf8mb4_unicode_ci",
            },
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }

# --- Cache ------------------------------------------------------------------
# Set CACHE_URL=redis://127.0.0.1:6379/1 to use Redis.
if env("CACHE_URL"):
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": env("CACHE_URL"),
            "TIMEOUT": 60,
        }
    }
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "shop-local-cache",
        }
    }

AUTH_USER_MODEL = "accounts.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
     "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "zh-hans"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
# 后台换皮的静态资源（backend/static/shop-admin/…）。collectstatic 会一并收集，
# 生产环境不需要额外的 Nginx 配置。
STATICFILES_DIRS = [BASE_DIR / "static"]
MEDIA_URL = "media/"
# 生产把上传目录放在运行态代码之外（/var/data/galaxy），用 MEDIA_ROOT 覆盖。
MEDIA_ROOT = Path(env("MEDIA_ROOT", str(BASE_DIR / "media")))

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "common.authentication.DatabaseBackedJWTAuthentication",
    ],
    # 默认拒绝：新增接口漏写 permission_classes 时按登录用户处理；
    # 公开端点必须在视图上显式声明 AllowAny（见 test_route_permissions.py）。
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_RENDERER_CLASSES": [
        "common.renderers.EnvelopeJSONRenderer",
    ],
    "DEFAULT_PAGINATION_CLASS": "common.pagination.StandardPagination",
    "PAGE_SIZE": 20,
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "EXCEPTION_HANDLER": "common.exceptions.api_exception_handler",
    # 限流的 IP 识别必须只看「Nginx 追加的那一跳」。不设此项时 DRF 会把整个
    # X-Forwarded-For 串当标识，而 Nginx 用的是 $proxy_add_x_forwarded_for
    # （客户端自带值 + 真实 IP），于是客户端改一个伪造前缀就换一个桶，
    # auth_ip 30/min 形同不存在。生产拓扑固定为「客户端 → Nginx → Gunicorn」，
    # 所以是 1；若前面再加 CDN/LB 必须同步改成实际层数。
    "NUM_PROXIES": 1,
    "DEFAULT_THROTTLE_CLASSES": [
        "common.throttling.ResilientScopedRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "auth_ip": "30/min",
        "auth_account": "5/min",
        "register_ip": "20/hour",
    },
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Shop API",
    "DESCRIPTION": "在线电商网站 API（模拟支付，不发生资金交易）",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=15),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "UPDATE_LAST_LOGIN": True,
    "AUTH_HEADER_TYPES": ("Bearer",),
    "USER_ID_FIELD": "id",
    "USER_ID_CLAIM": "user_id",
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {
        "request_id": {"()": "common.logging.RequestIDLogFilter"},
    },
    "formatters": {
        "json": {"()": "common.logging.JsonFormatter"},
        "plain": {"format": "%(asctime)s %(levelname)s [%(request_id)s] %(name)s %(message)s"},
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "plain",
            "filters": ["request_id"],
        },
    },
    "root": {"handlers": ["console"], "level": env("DJANGO_LOG_LEVEL", "INFO")},
    "loggers": {
        "django.request": {"level": "WARNING", "propagate": True},
    },
}
