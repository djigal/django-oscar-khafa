"""
Security regression tests for the oscarapi routes mounted under /api/.

Each test states the safe behaviour. A failure means the issue from the
security audit is present; once fixed, the test guards against regressions.
Audit fingerprints are given in each docstring.
"""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import resolve, reverse
from oscar.core.loading import get_model
from oscar.test.factories import CountryFactory, create_product
from rest_framework.authtoken.models import Token

User = get_user_model()
Basket = get_model("basket", "Basket")
Category = get_model("catalogue", "Category")
Order = get_model("order", "Order")


def token_auth(user):
    return {"HTTP_AUTHORIZATION": f"Token {Token.objects.create(user=user).key}"}


class CategoriesBulkTest(TestCase):
    """oscarapi/categories-bulk/missing-permission"""

    url = "/api/categories-bulk/"

    def test_anonymous_cannot_write_categories(self):
        response = Client().post(
            self.url,
            [{"data": {"name": "Injected", "slug": "injected", "code": "injected",
                       "description": '<b id="xss">x</b>'}}],
            content_type="application/json",
        )
        self.assertIn(response.status_code, (401, 403, 404, 405))
        self.assertFalse(Category.objects.filter(code="injected").exists())

    def test_anonymous_cannot_change_an_existing_category(self):
        Category.add_root(name="Shirts", slug="shirts", code="shirts")
        Client().post(
            self.url,
            [{"data": {"code": "shirts", "name": "Renamed", "is_public": False}}],
            content_type="application/json",
        )
        category = Category.objects.get(code="shirts")
        self.assertEqual(category.name, "Shirts")
        self.assertTrue(category.is_public)

    def test_anonymous_cannot_dump_hidden_categories(self):
        Category.add_root(name="Secret", slug="secret", code="secret", is_public=False)
        response = Client().get(self.url)
        self.assertNotIn(b"Secret", response.content)


class CheckoutFormatSuffixTest(TestCase):
    """oscarapi/checkout-format-suffix/unpaid-order-placement"""

    def setUp(self):
        CountryFactory(iso_3166_1_a2="FR", printable_name="France")
        self.shirt = create_product(title="Linen Shirt", price=Decimal("12.00"), num_in_stock=3)

    def test_suffixed_checkout_does_not_reach_the_unpaid_oscarapi_view(self):
        from oscarapi.views.checkout import CheckoutView

        for path in ("/api/checkout.json", "/api/checkout.json/", "/api/checkout.api"):
            try:
                view_class = getattr(resolve(path).func, "view_class", None)
            except Exception:  # Resolver404: route gone, which is fine
                continue
            self.assertIsNot(view_class, CheckoutView, path)

    def test_guest_cannot_place_an_unpaid_order(self):
        guest = Client()
        guest.post(
            reverse("api-cart-lines"), {"product": self.shirt.pk, "quantity": 1},
            content_type="application/json",
        )
        basket = Basket.objects.get()
        response = guest.post(
            "/api/checkout.json",
            {
                "basket": "http://testserver" + reverse("basket-detail", args=[basket.pk]),
                "guest_email": "guest@example.com",
                "shipping_address": {
                    "first_name": "Jane",
                    "last_name": "Doe",
                    "line1": "1 rue de la Paix",
                    "line4": "Paris",
                    "postcode": "75002",
                    "country": "http://testserver" + reverse("country-detail", args=["FR"]),
                    "phone_number": "+33612345678",
                },
            },
            content_type="application/json",
        )
        self.assertEqual(Order.objects.count(), 0, response.content)
        self.assertEqual(self.shirt.stockrecords.get().num_allocated or 0, 0)


class BasketOwnerTest(TestCase):
    """oscarapi/basket-detail/writable-owner-status"""

    def setUp(self):
        self.shirt = create_product(title="Linen Shirt", price=Decimal("12.00"), num_in_stock=10)
        self.alice = User.objects.create_user("alice", "alice@example.com", "s3cret-pass")
        self.bob = User.objects.create_user("bob", "bob@example.com", "s3cret-pass")
        self.alice_auth = token_auth(self.alice)
        self.bob_auth = token_auth(self.bob)

    def test_basket_cannot_be_handed_to_another_user(self):
        self.client.post(
            reverse("api-cart-lines"), {"product": self.shirt.pk, "quantity": 2},
            content_type="application/json", **self.alice_auth,
        )
        basket = Basket.open.get(owner=self.alice)

        Client().patch(
            reverse("basket-detail", args=[basket.pk]),
            {"owner": "http://testserver" + reverse("user-detail", args=[self.bob.pk])},
            content_type="application/json", **self.alice_auth,
        )

        basket.refresh_from_db()
        self.assertEqual(basket.owner, self.alice)
        bob_cart = Client().get(reverse("api-cart"), **self.bob_auth).json()
        self.assertEqual(bob_cart["lines"], [])

    def test_basket_status_cannot_be_set_by_the_client(self):
        self.client.post(
            reverse("api-cart-lines"), {"product": self.shirt.pk, "quantity": 1},
            content_type="application/json", **self.alice_auth,
        )
        basket = Basket.open.get(owner=self.alice)

        Client().patch(
            reverse("basket-detail", args=[basket.pk]),
            {"status": Basket.FROZEN},
            content_type="application/json", **self.alice_auth,
        )

        basket.refresh_from_db()
        self.assertEqual(basket.status, Basket.OPEN)


class ApiLoginCsrfTest(TestCase):
    """oscarapi/login/csrf-exempt-session-login"""

    def setUp(self):
        self.attacker = User.objects.create_user("attacker", "attacker@example.com", "s3cret-pass")
        self.victim = User.objects.create_user("victim", "victim@example.com", "s3cret-pass")

    def test_cross_site_form_cannot_sign_the_browser_into_another_account(self):
        browser = Client(enforce_csrf_checks=True)
        browser.force_login(self.victim)  # victim signed in on the website

        response = browser.post(
            "/api/login/",
            "username=attacker%40example.com&password=s3cret-pass",
            content_type="application/x-www-form-urlencoded",
            HTTP_ORIGIN="https://evil.example",
        )

        self.assertNotEqual(response.status_code, 200)
        self.assertEqual(int(browser.session["_auth_user_id"]), self.victim.pk)

    def test_cross_site_form_cannot_open_a_session(self):
        browser = Client(enforce_csrf_checks=True)
        response = browser.post(
            "/api/login/",
            "username=attacker%40example.com&password=s3cret-pass",
            content_type="application/x-www-form-urlencoded",
            HTTP_ORIGIN="https://evil.example",
        )
        self.assertNotEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", browser.session)

    def test_control_storefront_login_requires_a_csrf_token(self):
        # the protected door the API login should match
        response = Client(enforce_csrf_checks=True).post(
            reverse("customer:login"),
            {"login-username": "attacker@example.com", "login-password": "s3cret-pass",
             "login_submit": "1"},
        )
        self.assertEqual(response.status_code, 403)
