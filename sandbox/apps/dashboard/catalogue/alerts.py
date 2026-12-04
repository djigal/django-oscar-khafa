"""Oscar's "back in stock" alerts, which an import can put off until its
commit.

With ``OSCAR_EAGER_ALERTS``, Oscar emails the customers waiting for a product
as soon as one of its stock records is saved, and closes their alerts. During
an import preview (always rolled back), the emails would go out for real while
the closing of the alerts is rolled back: the customers would get them again
at the confirmation. ``install()`` replaces Oscar's receiver with one that,
inside ``defer_alerts()``, only notes the products, per thread (gunicorn runs
threaded workers); ``send_alerts()`` then sends them after the commit.
"""

import threading
from contextlib import contextmanager

from django.conf import settings
from django.db.models.signals import post_save

from oscar.core.loading import get_class, get_model

_state = threading.local()


@contextmanager
def defer_alerts():
    """Note the products whose stock this thread saves instead of sending
    their alerts; yields the set of product ids to give to ``send_alerts()``
    (or to drop)."""
    previous = getattr(_state, "products", None)
    products = _state.products = set()
    try:
        yield products
    finally:
        _state.products = previous


def oscar_receiver():
    return get_class("customer.alerts.receivers", "send_product_alerts")


def stockrecord_saved(sender, instance, created, **kwargs):
    products = getattr(_state, "products", None)
    if products is None:
        oscar_receiver()(sender, instance, created, **kwargs)
    elif not kwargs.get("raw", False):
        products.add(instance.product_id)


def send_alerts(product_ids):
    if not settings.OSCAR_EAGER_ALERTS:
        return
    AlertsDispatcher = get_class("customer.alerts.utils", "AlertsDispatcher")
    Product = get_model("catalogue", "Product")
    for product in Product.objects.filter(pk__in=product_ids):
        AlertsDispatcher().send_product_alert_email_for_user(product)


def install():
    """Put ``stockrecord_saved`` in place of Oscar's receiver (connected by
    the customer app, which comes first in INSTALLED_APPS)."""
    if not settings.OSCAR_EAGER_ALERTS:
        return
    StockRecord = get_model("partner", "StockRecord")
    post_save.disconnect(oscar_receiver(), sender=StockRecord)
    post_save.connect(
        stockrecord_saved,
        sender=StockRecord,
        dispatch_uid="khafa-deferrable-product-alerts",
    )
