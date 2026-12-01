from io import StringIO
from unittest.mock import patch

from django.contrib.auth import authenticate, get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings


@override_settings(DEBUG=True)
class SeedAccountTests(TestCase):
    def test_creates_login_account_and_does_not_overwrite_it(self):
        password = 'Synthetic-Seed!2026'
        output = StringIO()
        with patch('getpass.getpass', side_effect=[password, password]) as prompt:
            call_command('seed_account', stdout=output)
            call_command('seed_account', stdout=output)
        self.assertEqual(prompt.call_count, 2)
        self.assertEqual(get_user_model().objects.filter(username='demo').count(), 1)
        user = authenticate(username='demo', password=password)
        assert user is not None
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertNotIn(password, output.getvalue())
