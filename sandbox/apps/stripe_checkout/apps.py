import stripe
from django.apps import AppConfig
from django.conf import settings
from django.utils.translation import gettext_lazy as _


def configure_stripe_http_client():
    """Every call to Stripe (stripe.Customer, stripe.checkout.Session, ...)
    goes through stripe.default_http_client: give it the timeouts of the
    settings instead of the library's 80 s."""
    stripe.default_http_client = stripe.new_default_http_client(
        timeout=(settings.STRIPE_CONNECT_TIMEOUT, settings.STRIPE_READ_TIMEOUT),
        verify_ssl_certs=stripe.verify_ssl_certs,
        proxy=stripe.proxy,
    )


class StripeCheckoutConfig(AppConfig):
    name = "apps.stripe_checkout"
    label = "stripe_checkout"
    verbose_name = _("Stripe Checkout")
    default_auto_field = "django.db.models.AutoField"

    def ready(self):
        configure_stripe_http_client()
