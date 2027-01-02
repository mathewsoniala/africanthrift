from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

User = get_user_model()
PASSWORD = "Str0ng!Passw0rd#42"


class AuthTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(
            username="player", email="player@example.com", password=PASSWORD
        )

    def signup_data(self, **changes):
        data = {
            "first_name": "Test",
            "last_name": "User",
            "username": "newplayer",
            "email": "new@example.com",
            "password1": PASSWORD,
            "password2": PASSWORD,
            "terms": "on",
        }
        data.update(changes)
        return data

    def test_public_pages_load(self):
        for name in ("home", "signup", "signin"):
            with self.subTest(page=name):
                response = self.client.get(reverse(name), secure=True)
                self.assertEqual(response.status_code, 200)

    def test_valid_signup_creates_user(self):
        response = self.client.post(reverse("signup"), self.signup_data(), secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(User.objects.filter(username="newplayer").exists())

    def test_bad_signups_are_rejected_without_crashing(self):
        cases = {
            "mismatched passwords": {"password2": "different"},
            "duplicate username": {"username": "player"},
            "terms not accepted": {"terms": ""},
        }
        for label, changes in cases.items():
            with self.subTest(label):
                before = User.objects.count()
                response = self.client.post(
                    reverse("signup"), self.signup_data(**changes), secure=True
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(User.objects.count(), before)

    def test_repeated_login_and_logout(self):
        for attempt in range(20):
            with self.subTest(attempt=attempt):
                self.assertTrue(
                    self.client.login(username="player", password=PASSWORD)
                )
                response = self.client.get(reverse("home"), secure=True)
                self.assertEqual(response.status_code, 200)
                response = self.client.post(reverse("signout"), secure=True)
                self.assertEqual(response.status_code, 302)
                self.assertNotIn("_auth_user_id", self.client.session)

    def sign_in(self, **changes):
        data = {"username": "player", "password": PASSWORD}
        data.update(changes)
        return self.client.post(reverse("signin"), data, secure=True)

    def test_signin_form_logs_in(self):
        response = self.sign_in()
        self.assertRedirects(response, reverse("home"), fetch_redirect_response=False)
        self.assertIn("_auth_user_id", self.client.session)

    def test_wrong_password_is_rejected(self):
        response = self.sign_in(password="wrong")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_external_next_url_is_ignored(self):
        response = self.sign_in(next="https://evil.example/")
        self.assertRedirects(response, reverse("home"), fetch_redirect_response=False)

    def test_signout_requires_post(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("signout"), secure=True)
        self.assertEqual(response.status_code, 405)
        self.assertIn("_auth_user_id", self.client.session)

    def test_repeated_failures_lock_sign_in(self):
        for _ in range(10):
            self.assertEqual(self.sign_in(password="wrong").status_code, 200)
        response = self.sign_in()  # correct password, but locked
        self.assertEqual(response.status_code, 429)
        self.assertNotIn("_auth_user_id", self.client.session)