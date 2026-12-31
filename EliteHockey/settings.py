"""
Django settings for EliteHockey project.

Secrets and per-machine values come from .env (never commit that file).

https://docs.djangoproject.com/en/6.1/ref/settings/
https://docs.djangoproject.com/en/6.1/howto/deployment/checklist/
"""

import os
from pathlib import Path
from dotenv import load_dotenv

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / '.env')


def env_list(name):
    return [v.strip() for v in os.environ.get(name, '').split(',') if v.strip()]


# ---------- Core security ----------
# No default on purpose: the site must not start with a missing or public key
SECRET_KEY = os.environ['DJANGO_SECRET_KEY']

# Off unless .env says otherwise. Debug pages show your code and settings to visitors.
DEBUG = os.environ.get('DJANGO_DEBUG', 'False').strip().lower() == 'true'

# e.g. DJANGO_ALLOWED_HOSTS=shop.example.com,www.shop.example.com
ALLOWED_HOSTS = ['127.0.0.1', 'localhost', 'elitehockey.onrender.com'] + env_list('DJANGO_ALLOWED_HOSTS')
# e.g. DJANGO_CSRF_TRUSTED_ORIGINS=https://shop.example.com
CSRF_TRUSTED_ORIGINS = env_list('DJANGO_CSRF_TRUSTED_ORIGINS')

# Railway sets RAILWAY_PUBLIC_DOMAIN once the service has a public domain
RAILWAY_HOST = os.environ.get('RAILWAY_PUBLIC_DOMAIN')
if RAILWAY_HOST:
    # The second host is the one Railway's health check uses
    ALLOWED_HOSTS += [RAILWAY_HOST, 'healthcheck.railway.app']
    CSRF_TRUSTED_ORIGINS.append(f'https://{RAILWAY_HOST}')

if DEBUG:
    NGROK_DOMAINS = ['ngrok-free.dev', 'ngrok-free.app', 'ngrok.app']
    ALLOWED_HOSTS += [f'.{d}' for d in NGROK_DOMAINS]
    CSRF_TRUSTED_ORIGINS += [f'https://*.{d}' for d in NGROK_DOMAINS]

# ngrok and most hosts end HTTPS in front of Django and say so in this header.
# Only keep it if a proxy you trust sets (and overwrites) the header.
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

if not DEBUG:
    SECURE_SSL_REDIRECT = True
    # The health check arrives over plain HTTP and needs a 200, not a redirect
    SECURE_REDIRECT_EXEMPT = [r'^health/$']
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    # One hour to start with. Raise it (e.g. 31536000) once HTTPS is proven to work.
    SECURE_HSTS_SECONDS = 3600


# ---------- Applications ----------
INSTALLED_APPS = [
    'App',
    'dashboard',
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.sites',
    'allauth',
    'allauth.account',
    'allauth.socialaccount',
    'allauth.socialaccount.providers.google',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    # Serves your CSS, JS and icons in production (pip install whitenoise)
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'allauth.account.middleware.AccountMiddleware',
]

# A new database only has Site 1. Set DJANGO_SITE_ID=3 in your local .env
# if your local database uses Site 3.
SITE_ID = int(os.environ.get('DJANGO_SITE_ID', '1'))

ROOT_URLCONF = 'EliteHockey.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'EliteHockey.wsgi.application'


# ---------- Database ----------
# DATABASE_URL (most hosts) comes first, then DB_NAME and friends.
# Without either you get SQLite, which is for development only.
# PostgreSQL needs: pip install "psycopg[binary]" dj-database-url
if os.environ.get('DATABASE_URL'):
    import dj_database_url

    DATABASES = {
        'default': dj_database_url.config(conn_max_age=60, conn_health_checks=True)
    }
elif os.environ.get('DB_NAME'):
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': os.environ['DB_NAME'],
            'USER': os.environ.get('DB_USER', ''),
            'PASSWORD': os.environ.get('DB_PASSWORD', ''),
            'HOST': os.environ.get('DB_HOST', 'localhost'),
            'PORT': os.environ.get('DB_PORT', '5432'),
            'CONN_MAX_AGE': 60,
            'CONN_HEALTH_CHECKS': True,
        }
    }
else:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / 'db.sqlite3',
        }
    }


# ---------- Cache (M-Pesa token and prompt cooldown) ----------
# The default in-memory cache is separate for every server process, so production
# needs a shared one: set REDIS_URL=redis://127.0.0.1:6379/1 (pip install redis)
if os.environ.get('REDIS_URL'):
    CACHES = {
        'default': {
            'BACKEND': 'django.core.cache.backends.redis.RedisCache',
            'LOCATION': os.environ['REDIS_URL'],
        }
    }


# ---------- Sign in ----------
AUTH_USER_MODEL = 'App.User'

AUTHENTICATION_BACKENDS = [
    'django.contrib.auth.backends.ModelBackend',
    'allauth.account.auth_backends.AuthenticationBackend',
]

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LOGIN_URL = 'signin'
LOGIN_REDIRECT_URL = '/'
LOGOUT_REDIRECT_URL = '/'

# ---------- allauth ----------
ACCOUNT_LOGIN_METHODS = {'username', 'email'}
ACCOUNT_SIGNUP_FIELDS = ['email*', 'username*', 'password1*', 'password2*']
# Set to 'mandatory' once real email sending works (see Email below)
ACCOUNT_EMAIL_VERIFICATION = os.environ.get('ACCOUNT_EMAIL_VERIFICATION', 'none')

# Skip allauth's extra "Continue" page when the Google button is a plain link
SOCIALACCOUNT_LOGIN_ON_GET = True
SOCIALACCOUNT_AUTO_SIGNUP = True

SOCIALACCOUNT_PROVIDERS = {
    'google': {
        'APP': {
            'client_id': os.environ.get('GOOGLE_CLIENT_ID', ''),
            'secret': os.environ.get('GOOGLE_CLIENT_SECRET', ''),
            'key': '',
        },
        'SCOPE': ['profile', 'email'],
        'AUTH_PARAMS': {'access_type': 'online'},
    }
}


# ---------- Language and time ----------
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'Africa/Nairobi'     # receipts and the admin show Kenyan time
USE_I18N = True
USE_TZ = True                    # the database still stores UTC


# ---------- Files ----------
# Static files: your own CSS, JS and icons. WhiteNoise serves them in production.
STATIC_URL = 'static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'      # filled by: python manage.py collectstatic

# Uploaded files (product images, avatars, brand logos, category images).
# MEDIA_ROOT is only used when no cloud bucket is configured (local development).
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

STORAGES = {
    # Uploads stay on the local disk unless a bucket is set below
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {
        'BACKEND': (
            'django.contrib.staticfiles.storage.StaticFilesStorage' if DEBUG
            else 'whitenoise.storage.CompressedStaticFilesStorage'
        ),
    },
}

# Cloud storage for uploads (Cloudflare R2, Amazon S3 or any S3-compatible service).
# Set AWS_STORAGE_BUCKET_NAME in .env and uploaded images are stored there instead of
# on the server's disk, so they survive redeploys and restarts.
# Needs: pip install django-storages boto3
if os.environ.get('AWS_STORAGE_BUCKET_NAME'):
    STORAGES['default'] = {'BACKEND': 'storages.backends.s3.S3Storage'}

    AWS_ACCESS_KEY_ID = os.environ['AWS_ACCESS_KEY_ID']
    AWS_SECRET_ACCESS_KEY = os.environ['AWS_SECRET_ACCESS_KEY']
    AWS_STORAGE_BUCKET_NAME = os.environ['AWS_STORAGE_BUCKET_NAME']
    # R2 only, e.g. https://<account-id>.r2.cloudflarestorage.com (leave empty for plain S3)
    AWS_S3_ENDPOINT_URL = os.environ.get('AWS_S3_ENDPOINT_URL') or None
    AWS_S3_REGION_NAME = os.environ.get('AWS_S3_REGION_NAME', 'auto')   # S3 example: eu-west-1
    AWS_S3_SIGNATURE_VERSION = 's3v4'
    # Public address browsers use to load the images, e.g. media.yourdomain.com
    # or <bucket>.<id>.r2.dev, with no https:// in front
    AWS_S3_CUSTOM_DOMAIN = os.environ.get('AWS_S3_CUSTOM_DOMAIN') or None

    AWS_QUERYSTRING_AUTH = False      # plain permanent URLs, no expiring signatures
    AWS_S3_FILE_OVERWRITE = False     # two uploads named shoe.jpg never replace each other
    AWS_DEFAULT_ACL = None            # R2 does not support ACLs
    AWS_S3_OBJECT_PARAMETERS = {'CacheControl': 'public, max-age=31536000'}


# ---------- Email ----------
# Prints to the console until EMAIL_HOST is set in .env
if os.environ.get('EMAIL_HOST'):
    MAILERS = {
        'default': {
            'BACKEND': 'django.core.mail.backends.smtp.EmailBackend',
            'OPTIONS': {
                'host': os.environ['EMAIL_HOST'],
                'port': int(os.environ.get('EMAIL_PORT', '587')),
                'username': os.environ.get('EMAIL_USER', ''),
                'password': os.environ.get('EMAIL_PASSWORD', ''),
                'use_tls': True,
            },
        },
    }
else:
    MAILERS = {
        'default': {'BACKEND': 'django.core.mail.backends.console.EmailBackend'},
    }
DEFAULT_FROM_EMAIL = os.environ.get('DEFAULT_FROM_EMAIL', 'webmaster@localhost')


# ---------- Logging ----------
# Payment problems ("paid twice", amount mismatch) must be visible
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {'plain': {'format': '{asctime} {levelname} {name}: {message}', 'style': '{'}},
    'handlers': {'console': {'class': 'logging.StreamHandler', 'formatter': 'plain'}},
    'root': {'handlers': ['console'], 'level': 'WARNING'},
    'loggers': {'App': {'level': 'INFO'}},
}


# ---------- M-Pesa (Daraja) ----------
MPESA = {
    'ENV': os.environ.get('MPESA_ENV', 'sandbox'),            # 'sandbox' or 'production'
    'CONSUMER_KEY': os.environ.get('MPESA_CONSUMER_KEY', ''),
    'CONSUMER_SECRET': os.environ.get('MPESA_CONSUMER_SECRET', ''),
    'SHORTCODE': os.environ.get('MPESA_SHORTCODE', ''),
    'PASSKEY': os.environ.get('MPESA_PASSKEY', ''),
    'CALLBACK_URL': os.environ.get('MPESA_CALLBACK_URL', ''),
    'CALLBACK_SECRET': os.environ.get('MPESA_CALLBACK_SECRET', ''),
    # Till numbers need both of these; Paybill can leave them empty
    'TRANSACTION_TYPE': os.environ.get('MPESA_TRANSACTION_TYPE', ''),
    'PARTYB': os.environ.get('MPESA_PARTYB', ''),
}