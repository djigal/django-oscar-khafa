"""
Security regression tests for the app's Stripe checkout: an order is placed
only for what Stripe charged.

(The website checkout of Oscar places orders without online payment on
purpose: they are paid otherwise, see CLAUDE.md.)

Each test states the safe behaviour. A failure means the issue from the
security audit is present; once fixed, the test guards against regressions.
Audit fingerprints are given in each docstring.
"""

from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from oscar.core.loading import get_model
from oscar.test.factories import CountryFactory, create_product
from rest_framework.authtoken.models import Token

from apps.stripe_checkout import tests as checkout_tests  # module import: its TestCases are not collected twice
from apps.stripe_checkout.models import StripeCheckout

CUSTOMER = checkout_tests.CUSTOMER
SESSION = checkout_tests.SESSION
WEBHOOK_SECRET = checkout_tests.WEBHOOK_SECRET
paid_session = checkout_tests.paid_session
stripe_session = checkout_tests.stripe_session

User = get_user_model()
Order = get_model("order", "Order")


@override_settings(
    STRIPE_SECRET_KEY="sk_test_123",
    STRIPE_WEBHOOK_SECRET=WEBHOOK_SECRET,
    KHAFA_SHIPPING_CHARGE="10.00",
)
class BasketChangedDuringCheckoutTest(TestCase):
    """stripe_checkout/create_checkout/basket-priced-before-lock"""

    webhook = checkout_tests.StripeCheckoutTest.webhook  # signs the event with WEBHOOK_SECRET

    def setUp(self):
        CountryFactory(iso_3166_1_a2="FR", printable_name="France")
        self.shirt = create_product(title="Linen Shirt", price=Decimal("12.00"), num_in_stock=3)
        self.user = User.objects.create_user("jdoe", "jdoe@example.com", "s3cret-pass")
        self.auth = {"HTTP_AUTHORIZATION": f"Token {Token.objects.create(user=self.user).key}"}
        patcher = mock.patch(CUSTOMER + ".create", return_value={"id": "cus_test_1"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_order_never_holds_more_than_what_stripe_charged(self):
        self.client.post(
            reverse("api-cart-lines"), {"product": self.shirt.pk, "quantity": 2},
            content_type="application/json", **self.auth,
        )
        line_id = self.client.get(reverse("api-cart"), **self.auth).json()["lines"][0]["id"]

        patch_status = []

        def cart_changed_during_stripe_call(**kwargs):
            # a second request from the same customer while Stripe answers
            response = Client().patch(
                reverse("api-cart-line", args=[line_id]), {"quantity": 3},
                content_type="application/json", **self.auth,
            )
            patch_status.append(response.status_code)
            return stripe_session()  # 2 shirts + delivery = 34.00

        with mock.patch(SESSION + ".create", side_effect=cart_changed_during_stripe_call):
            self.client.post(
                reverse("api-checkout"),
                {"shipping_address": {
                    "first_name": "Jane", "last_name": "Doe", "line1": "1 rue de la Paix",
                    "line4": "Paris", "postcode": "75002",
                    "country": "http://testserver" + reverse("country-detail", args=["FR"]),
                    "phone_number": "+33612345678",
                }},
                content_type="application/json", **self.auth,
            )

        checkout = StripeCheckout.objects.get()
        self.webhook("checkout.session.completed", paid_session(amount_total=3400))

        checkout.refresh_from_db()
        for order in Order.objects.all():
            self.assertLessEqual(
                order.total_incl_tax, checkout.amount_paid,
                f"order {order.number} totals {order.total_incl_tax}, "
                f"Stripe charged {checkout.amount_paid} "
                f"(cart PATCH during checkout answered {patch_status})",
            )
