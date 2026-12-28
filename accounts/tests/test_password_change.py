from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class PasswordChangeByEmailTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            email="ana@example.com",
            first_name="Ana",
            last_name="Pérez",
            password="clave-anterior-segura",
        )

    def test_active_user_receives_link_at_registered_email(self):
        self.client.force_login(self.user)

        response = self.client.post(reverse("password_change_request"), follow=True)

        self.assertRedirects(response, reverse("home"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.user.email])
        self.assertIn("/cuenta/cambiar-contrasena/", mail.outbox[0].body)

    def test_link_allows_password_change_only_once(self):
        self.client.force_login(self.user)
        self.client.post(reverse("password_change_request"))
        reset_path = mail.outbox[0].body.split("http://testserver", 1)[1].splitlines()[0]

        response = self.client.post(
            reset_path,
            {"new_password1": "nueva-clave-segura-123", "new_password2": "nueva-clave-segura-123"},
            follow=True,
        )

        self.assertRedirects(response, reverse("login"))
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("nueva-clave-segura-123"))
        self.assertContains(self.client.get(reset_path), "Enlace no válido")

    def test_request_requires_authenticated_user(self):
        response = self.client.post(reverse("password_change_request"))
        self.assertRedirects(response, f"{reverse('login')}?next={reverse('password_change_request')}")
    def test_recovery_from_login_sends_link_to_registered_email(self):
        response = self.client.post(
            reverse("password_recovery_request"),
            {"email": self.user.email},
            follow=True,
        )

        self.assertRedirects(response, reverse("login"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.user.email])
        self.assertContains(
            response,
            "Enviamos un enlace de recuperación al correo ingresado.",
        )

    def test_recovery_does_not_reveal_unknown_email(self):
        response = self.client.post(
            reverse("password_recovery_request"),
            {"email": "inexistente@example.com"},
            follow=True,
        )

        self.assertRedirects(response, reverse("login"))
        self.assertEqual(len(mail.outbox), 0)
        self.assertContains(
            response,
            "Enviamos un enlace de recuperación al correo ingresado.",
        )