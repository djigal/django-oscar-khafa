import os
import environ
import oscar

env = environ.Env()

# Path helper
location = lambda x: os.path.join(
    os.path.dirname(os.path.realpath(__file__)), x)

# Off unless asked for (the dev compose file sets DEBUG=True)
DEBUG = env.bool('DEBUG', default=False)

ALLOWED_HOSTS = env.list('ALLOWED_HOSTS', default=['localhost', '127.0.0.1'])

EMAIL_SUBJECT_PREFIX = os.environ.get('EMAIL_SUBJECT_PREFIX', '[Oscar sandbox] ')   
EMAIL_HOST = env('EMAIL_HOST', default='')
EMAIL_PORT = env.int('EMAIL_PORT', default=587)
EMAIL_HOST_USER = env('EMAIL_HOST_USER', default='')
EMAIL_HOST_PASSWORD = env('EMAIL_HOST_PASSWORD', default='')
EMAIL_USE_TLS = env.bool('EMAIL_USE_TLS', default=True)
DEFAULT_FROM_EMAIL = env('DEFAULT_FROM_EMAIL', default='webmaster@localhost')
# Told by email of what needs a person (e.g. a Stripe payment whose order
# could not be placed): ADMINS=ops@example.com,boss@example.com
ADMINS = [(email, email) for email in env.list('ADMINS', default=[])]
SERVER_EMAIL = env('SERVER_EMAIL', default=DEFAULT_FROM_EMAIL)
# Print e-mails to the console unless an SMTP host is configured
EMAIL_BACKEND = env(
    'EMAIL_BACKEND',
    default='django.core.mail.backends.smtp.EmailBackend' if EMAIL_HOST
    else 'django.core.mail.backends.console.EmailBackend')

# Use a Sqlite database by default
DATABASES = {
    'default': {
        'ENGINE': os.environ.get('DATABASE_ENGINE', 'django.db.backends.sqlite3'),
        'NAME': os.environ.get('DATABASE_NAME', location('db.sqlite')),
        'USER': os.environ.get('DATABASE_USER', None),
        'PASSWORD': os.environ.get('DATABASE_PASSWORD', None),
        'HOST': os.environ.get('DATABASE_HOST', None),
        'PORT': os.environ.get('DATABASE_PORT', None),
        'ATOMIC_REQUESTS': True
    }
}

CACHES = {
    'default': env.cache(default='locmemcache://'),
}


# Local time zone for this installation. Choices can be found here:
# http://en.wikipedia.org/wiki/List_of_tz_zones_by_name
# although not all choices may be available on all operating systems.
# On Unix systems, a value of None will cause Django to use the same
# timezone as the operating system.
USE_TZ = True
TIME_ZONE = os.environ.get('TIME_ZONE', 'Europe/London')    

TEST_RUNNER = 'django.test.runner.DiscoverRunner'

# Language code for this installation. All choices can be found here:
# http://www.i18nguy.com/unicode/language-identifiers.html
LANGUAGE_CODE = os.environ.get('LANGUAGE_CODE', 'en-gb')

# Includes all languages that have >50% coverage in Transifex
# Taken from Django's default setting for LANGUAGES
gettext_noop = lambda s: s
LANGUAGES = (
    ('ar', gettext_noop('Arabic')),
    ('ca', gettext_noop('Catalan')),
    ('cs', gettext_noop('Czech')),
    ('da', gettext_noop('Danish')),
    ('de', gettext_noop('German')),
    ('en-gb', gettext_noop('British English')),
    ('el', gettext_noop('Greek')),
    ('es', gettext_noop('Spanish')),
    ('fi', gettext_noop('Finnish')),
    ('fr', gettext_noop('French')),
    ('it', gettext_noop('Italian')),
    ('ko', gettext_noop('Korean')),
    ('nl', gettext_noop('Dutch')),
    ('pl', gettext_noop('Polish')),
    ('pt', gettext_noop('Portuguese')),
    ('pt-br', gettext_noop('Brazilian Portuguese')),
    ('ro', gettext_noop('Romanian')),
    ('ru', gettext_noop('Russian')),
    ('sk', gettext_noop('Slovak')),
    ('uk', gettext_noop('Ukrainian')),
    ('zh-cn', gettext_noop('Simplified Chinese')),
)

SITE_ID = 1

# If you set this to False, Django will make some optimizations so as not
# to load the internationalization machinery.
USE_I18N = True

# If you set this to False, Django will not format dates, numbers and
# calendars according to the current locale
USE_L10N = True

# Absolute path to the directory that holds media.
# Example: "/home/media/media.lawrence.com/"
MEDIA_ROOT = location("public/media")

# URL that handles the media served from MEDIA_ROOT. Make sure to use a
# trailing slash if there is a path component (optional in other cases).
# Examples: "http://media.lawrence.com", "http://example.com/media/"
MEDIA_URL = '/media/'

STATIC_URL = '/static/'
STATIC_ROOT = location('public/static')
STATICFILES_DIRS = (
    location('static/'),
)
STATICFILES_FINDERS = (
    'django.contrib.staticfiles.finders.FileSystemFinder',
    'django.contrib.staticfiles.finders.AppDirectoriesFinder',
)

STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": 'whitenoise.storage.CompressedManifestStaticFilesStorage',
    },
}

# Default primary key field type
# https://docs.djangoproject.com/en/dev/ref/settings/#default-auto-field
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Make this unique, and don't share it with anybody.
# Never a known key outside debug: without SECRET_KEY the server does not start
SECRET_KEY = env.str('SECRET_KEY', default='')
if not SECRET_KEY:
    if not DEBUG:
        from django.core.exceptions import ImproperlyConfigured
        raise ImproperlyConfigured('SECRET_KEY must be set when DEBUG is off')
    SECRET_KEY = 'insecure-development-key-only'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [
            location('templates'),
        ],
        'OPTIONS': {
            'loaders': [
                'django.template.loaders.filesystem.Loader',
                'django.template.loaders.app_directories.Loader',
            ],
            'context_processors': [
                'django.contrib.auth.context_processors.auth',
                'django.template.context_processors.request',
                'django.template.context_processors.debug',
                'django.template.context_processors.i18n',
                'django.template.context_processors.media',
                'django.template.context_processors.static',
                'django.contrib.messages.context_processors.messages',

                # Oscar specific
                'oscar.apps.search.context_processors.search_form',
                'oscar.apps.communication.notifications.context_processors.notifications',
                'oscar.apps.checkout.context_processors.checkout',
                'oscar.core.context_processors.metadata',
                'apps.themes.theme',
            ],
            'debug': DEBUG,
        }
    }
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',

    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.contrib.flatpages.middleware.FlatpageFallbackMiddleware',

    # Allow languages to be selected
    'django.middleware.locale.LocaleMiddleware',
    'django.middleware.http.ConditionalGetMiddleware',
    'django.middleware.common.CommonMiddleware',

    # Ensure a valid basket is added to the request instance for every request
    'oscar.apps.basket.middleware.BasketMiddleware',
]

ROOT_URLCONF = 'urls'


# A sample logging configuration. The only tangible logging
# performed by this configuration is to send an email to
# the site admins on every HTTP 500 error.
# See http://docs.djangoproject.com/en/dev/topics/logging for
# more details on how to customize your logging configuration.
LOGGING = {
    'version': 1,
    'disable_existing_loggers': True,
    'formatters': {
        'verbose': {
            'format': '%(levelname)s %(asctime)s %(module)s %(message)s',
        },
        'simple': {
            'format': '[%(asctime)s] %(message)s'
        },
    },
    'root': {
        'level': 'DEBUG',
        'handlers': ['console'],
    },
    'handlers': {
        'null': {
            'level': 'DEBUG',
            'class': 'logging.NullHandler',
        },
        'console': {
            'level': 'DEBUG',
            'class': 'logging.StreamHandler',
            'formatter': 'simple'
        },
    },
    'loggers': {
        'oscar': {
            'level': 'DEBUG',
            'propagate': True,
        },
        'oscar.catalogue.import': {
            'handlers': ['console'],
            'level': 'INFO',
            'propagate': False,
        },
        'oscar.alerts': {
            'handlers': ['null'],
            'level': 'INFO',
            'propagate': False,
        },

        # Django loggers
        'django': {
            'handlers': ['null'],
            'propagate': True,
            'level': 'INFO',
        },
        'django.request': {
            'handlers': ['console'],
            'level': 'ERROR',
            'propagate': True,
        },
        'django.db.backends': {
            'level': 'WARNING',
            'propagate': True,
        },
        'django.security.DisallowedHost': {
            'handlers': ['null'],
            'propagate': False,
        },

        # Third party
        'raven': {
            'level': 'DEBUG',
            'handlers': ['console'],
            'propagate': False,
        },
        'sorl.thumbnail': {
            'handlers': ['console'],
            'propagate': True,
            'level': 'INFO',
        },
    }
}


INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.sites',
    'django.contrib.flatpages',

    'oscar.config.Shop',
    'oscar.apps.analytics.apps.AnalyticsConfig',
    'oscar.apps.checkout.apps.CheckoutConfig',
    'oscar.apps.address.apps.AddressConfig',
    # forked: flat delivery charge (apps/shipping/repository.py)
    'apps.shipping.apps.ShippingConfig',
    'oscar.apps.catalogue.apps.CatalogueConfig',
    'oscar.apps.catalogue.reviews.apps.CatalogueReviewsConfig',
    'oscar.apps.communication.apps.CommunicationConfig',
    'oscar.apps.partner.apps.PartnerConfig',
    'oscar.apps.basket.apps.BasketConfig',
    'oscar.apps.payment.apps.PaymentConfig',
    'oscar.apps.offer.apps.OfferConfig',
    # forked: atomic status changes, lines follow their order (apps/order/models.py)
    'apps.order.apps.OrderConfig',
    'oscar.apps.customer.apps.CustomerConfig',
    'oscar.apps.search.apps.SearchConfig',
    'oscar.apps.voucher.apps.VoucherConfig',
    'oscar.apps.wishlists.apps.WishlistsConfig',
    'apps.dashboard.apps.DashboardConfig',
    'oscar.apps.dashboard.reports.apps.ReportsDashboardConfig',
    'oscar.apps.dashboard.users.apps.UsersDashboardConfig',
    'oscar.apps.dashboard.orders.apps.OrdersDashboardConfig',
    'oscar.apps.dashboard.catalogue.apps.CatalogueDashboardConfig',
    'oscar.apps.dashboard.offers.apps.OffersDashboardConfig',
    'oscar.apps.dashboard.partners.apps.PartnersDashboardConfig',
    'oscar.apps.dashboard.pages.apps.PagesDashboardConfig',
    'oscar.apps.dashboard.ranges.apps.RangesDashboardConfig',
    'oscar.apps.dashboard.reviews.apps.ReviewsDashboardConfig',
    'oscar.apps.dashboard.vouchers.apps.VouchersDashboardConfig',
    'oscar.apps.dashboard.communications.apps.CommunicationsDashboardConfig',
    'oscar.apps.dashboard.shipping.apps.ShippingDashboardConfig',

    # 3rd-party apps that Oscar depends on
    'widget_tweaks',
    'haystack',
    'treebeard',
    'sorl.thumbnail',
    'easy_thumbnails',
    'django_tables2',

    # Django apps that the sandbox depends on
    'django.contrib.sitemaps',

    # REST API for the Flutter mobile app
    'rest_framework',
    'rest_framework.authtoken',
    'oscarapi',
    # Stripe Checkout payment of the app basket (apps/stripe_checkout/)
    'apps.stripe_checkout',
    'apps.deploy',
]

# Add Oscar's custom auth backend so users can sign in using their email
# address.
AUTHENTICATION_BACKENDS = (
    'oscar.apps.customer.auth_backends.EmailBackend',
    'django.contrib.auth.backends.ModelBackend',
)

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
        'OPTIONS': {
            'min_length': 9,
        }
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
]

LOGIN_REDIRECT_URL = '/'
APPEND_SLASH = True

# ====================
# Messages contrib app
# ====================

from django.contrib.messages import constants as messages
MESSAGE_TAGS = {
    messages.ERROR: 'danger'
}

# Woosh settings
HAYSTACK_CONNECTIONS = {
    'default': {
        # Whoosh, with deletions that wait for the index lock held by another
        # worker instead of failing (apps/whoosh_backend.py)
        'ENGINE': 'apps.whoosh_backend.LockWaitingWhooshEngine',
        'PATH': location('whoosh_index'),
        'INCLUDE_SPELLING': True,
    },
}

# Here's a sample Haystack config for Solr 6.x (which is recommended)
# HAYSTACK_CONNECTIONS = {
#     'default': {
#         'ENGINE': 'haystack.backends.solr_backend.SolrEngine',
#         'URL': 'http://127.0.0.1:8983/solr/sandbox',
#         'ADMIN_URL': 'http://127.0.0.1:8983/solr/admin/cores',
#         'INCLUDE_SPELLING': True,
#     }
# }

# =============
# Debug Toolbar
# =============

INTERNAL_IPS = ['127.0.0.1', '::1']

# ==============
# Oscar settings
# ==============

from oscar.defaults import *

# Real time indexing that an import can put off until its commit
# (apps/search_signals.py); after oscar.defaults, which sets its own
HAYSTACK_SIGNAL_PROCESSOR = 'apps.search_signals.DeferrableSignalProcessor'

# Meta
# ====

OSCAR_SHOP_TAGLINE = os.environ.get('OSCAR_SHOP_TAGLINE', 'Sandbox')
OSCAR_DEFAULT_CURRENCY = os.environ.get('OSCAR_DEFAULT_CURRENCY', 'GBP')
# Storefront theme, see apps/themes.py: default, sahel, ocean, nuit, minimal, nature
OSCAR_THEME = env('OSCAR_THEME', default='default')

OSCAR_RECENTLY_VIEWED_PRODUCTS = 20
OSCAR_ALLOW_ANON_CHECKOUT = True
# Scheme of the links in Oscar's emails (password reset, orders); the site is
# served over HTTPS
OSCAR_URL_SCHEMA = env('OSCAR_URL_SCHEMA', default='https')
# Reviews (site and mobile app) are published once approved in the dashboard
OSCAR_MODERATE_REVIEWS = True

# ========
# REST API
# ========

# The mobile app authenticates with "Authorization: Token <key>", obtained
# from /api/auth/token/ (see urls.py). Token only: the web app is served from
# this origin (/app/), so a customer signed in on the website would otherwise
# be authenticated by session and have the app's requests refused for CSRF.
# Guest baskets still use the session (not an authentication).
REST_FRAMEWORK = {
    # TokenAuthentication with an expiry (API_TOKEN_TTL_DAYS)
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'apps.api.authentication.ExpiringTokenAuthentication',
    ],
    # keeps the deletion of an expired token despite ATOMIC_REQUESTS
    'EXCEPTION_HANDLER': 'apps.api.authentication.exception_handler',
    # Password reset emails (POST /api/account/password-reset/), per client IP
    'DEFAULT_THROTTLE_RATES': {
        'password_reset': env('API_PASSWORD_RESET_RATE', default='5/hour'),
        # Sign in attempts and new accounts, per client IP
        'login': env('API_LOGIN_RATE', default='10/minute'),
        'register': env('API_REGISTER_RATE', default='5/hour'),
    },
    # Behind the host nginx (X-Forwarded-For): throttle the real client IP
    'NUM_PROXIES': env.int('API_NUM_PROXIES', default=1),
}

# Days without use after which an app token stops working (0: never)
API_TOKEN_TTL_DAYS = env.int('API_TOKEN_TTL_DAYS', default=0)

OSCARAPI_ENABLE_REGISTRATION = True
# GET /api/login/ returns the signed-in user, read by the app profile screen
OSCARAPI_EXPOSE_USER_DETAILS = env.bool('OSCARAPI_EXPOSE_USER_DETAILS', default=True)
OSCARAPI_USER_FIELDS = env.list('OSCARAPI_USER_FIELDS', default=('id', 'email', 'first_name', 'last_name', 'date_joined'))
# oscarapi 3.3 defaults + the order "id" and the line "title" for the app's
# order history (a line's product may no longer exist)
OSCARAPI_ORDER_FIELDS = (
    'id', 'number', 'basket', 'url', 'lines', 'owner', 'billing_address',
    'currency', 'total_incl_tax', 'total_excl_tax', 'shipping_incl_tax',
    'shipping_excl_tax', 'shipping_address', 'shipping_method', 'shipping_code',
    'status', 'email', 'date_placed', 'payment_url', 'offer_discounts',
    'voucher_discounts', 'surcharges',
)
OSCARAPI_ORDERLINE_FIELDS = (
    'attributes', 'url', 'product', 'title', 'stockrecord', 'quantity',
    'price_currency', 'price_excl_tax', 'price_incl_tax',
    'price_incl_tax_excl_discounts', 'price_excl_tax_excl_discounts', 'order',
)
# Product and category views tailored for the mobile app, see apps/api/
OSCARAPI_OVERRIDE_MODULES = ['apps.api']

# Payment (Stripe Checkout, apps/stripe_checkout/) and delivery
# =============================================================
# Test keys (sk_test_...) in development; never commit them. The webhook
# secret (whsec_...) comes from the endpoint registered in the Stripe
# dashboard for /api/checkout/stripe/webhook/ (or from `stripe listen`).
STRIPE_SECRET_KEY = env('STRIPE_SECRET_KEY', default='')
STRIPE_WEBHOOK_SECRET = env('STRIPE_WEBHOOK_SECRET', default='')
# Stripe sessions expire after this many minutes (30 to 1440), the basket
# stays frozen meanwhile
STRIPE_CHECKOUT_EXPIRY_MINUTES = env.int('STRIPE_CHECKOUT_EXPIRY_MINUTES', default=30)
# Seconds a call to Stripe waits to connect, then for the answer
# (apps/stripe_checkout/apps.py). The library waits 80 s by default and tries
# up to 3 times: a slow Stripe held a request for minutes, after nginx had
# already answered 504 (proxy_read_timeout 60 s). 3 tries x (3 + 15) s plus the
# retry delays (0.5 then 1 s) stay under those 60 s.
STRIPE_CONNECT_TIMEOUT = env.float('STRIPE_CONNECT_TIMEOUT', default=3)
STRIPE_READ_TIMEOUT = env.float('STRIPE_READ_TIMEOUT', default=15)
# Delivery charge of every order, tax included (apps/shipping/methods.py)
KHAFA_SHIPPING_CHARGE = env('KHAFA_SHIPPING_CHARGE', default='10.00')


# Order processing
# ================

# Sample order/line status settings. This is quite simplistic. It's like you'll
# want to override the set_status method on the order object to do more
# sophisticated things.
OSCAR_INITIAL_ORDER_STATUS = 'Pending'
OSCAR_INITIAL_LINE_STATUS = 'Pending'

# This dict defines the new order statuses than an order can move to:
# Pending -> Being processed -> Shipped -> Received, Cancelled until shipped
# (cancelling a shipped order would neither refund the payment nor bring the
# goods back).
# 'Complete' is the former last status: no longer offered, kept so that the
# orders already in it stay valid (the app shows it as delivered, like Received).
OSCAR_ORDER_STATUS_PIPELINE = {
    'Pending': ('Being processed', 'Cancelled',),
    'Being processed': ('Shipped', 'Cancelled',),
    'Shipped': ('Received',),
    'Received': (),
    'Cancelled': (),
    'Complete': (),
}

# This dict defines the line statuses that will be set when an order's status
# is changed
OSCAR_ORDER_STATUS_CASCADE = {
    'Being processed': 'Being processed',
    'Shipped': 'Shipped',
    'Received': 'Received',
    'Cancelled': 'Cancelled',
}

# Statuses a line can move to. Without it the cascade above changes no line.
# A line may skip steps so that the lines of older orders, left 'Pending' while
# this pipeline did not exist, follow their order. On top of it, a line only
# ever moves to the status its order cascades to (Line.available_statuses in
# apps/order/models.py): never ahead of its order, also from the dashboard.
OSCAR_LINE_STATUS_PIPELINE = {
    'Pending': ('Being processed', 'Shipped', 'Received', 'Cancelled',),
    'Being processed': ('Shipped', 'Received', 'Cancelled',),
    'Shipped': ('Received',),
    'Received': (),
    'Cancelled': (),
}

# Sorl
# ====

THUMBNAIL_DEBUG = DEBUG
THUMBNAIL_KEY_PREFIX = os.environ.get('THUMBNAIL_KEY_PREFIX', 'oscar-sandbox')
THUMBNAIL_KVSTORE = env(
    'THUMBNAIL_KVSTORE',
    default='sorl.thumbnail.kvstores.cached_db_kvstore.KVStore')
THUMBNAIL_REDIS_URL = env('THUMBNAIL_REDIS_URL', default=None)

# easy-thumbnail. See https://github.com/SmileyChris/easy-thumbnails/issues/641#issuecomment-2291098096
THUMBNAIL_DEFAULT_STORAGE_ALIAS = "default"

# Django 1.6 has switched to JSON serializing for security reasons, but it does not
# serialize Models. We should resolve this by extending the
# django/core/serializers/json.Serializer to have the `dumps` function. Also
# in tests/config.py
SESSION_SERIALIZER = 'django.contrib.sessions.serializers.JSONSerializer'

# Security
SECURE_SSL_REDIRECT = env.bool('SECURE_SSL_REDIRECT', default=False)
SECURE_HSTS_SECONDS = env.int('SECURE_HSTS_SECONDS', default=0)
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_BROWSER_XSS_FILTER = True

# Try and import local settings which can be used to override any of the above.
try:
    from settings_local import *
except ImportError:
    pass
