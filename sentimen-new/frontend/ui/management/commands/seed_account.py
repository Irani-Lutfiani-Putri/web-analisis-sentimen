import getpass
import sys
import warnings

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Buat satu akun demo lokal tanpa mengubah akun yang sudah ada.'
    requires_migrations_checks = True

    def add_arguments(self, parser):
        parser.add_argument('--username', default='demo', help='Nama pengguna (bawaan: demo).')

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError('Seeder akun hanya untuk pengembangan lokal (DEBUG aktif).')
        User = get_user_model()
        candidate = User(username=User.normalize_username(options['username'].strip()))
        try:
            candidate.clean_fields(exclude={'password'})
        except ValidationError as exc:
            raise CommandError('; '.join(map(str, exc))) from exc
        if User.objects.filter(username=candidate.username).exists():
            self.stdout.write(f'Akun {candidate.username} sudah ada; tidak diubah.')
            return
        try:
            with warnings.catch_warnings():
                warnings.simplefilter('error', getpass.GetPassWarning)
                password = getpass.getpass('Kata sandi: ', stream=sys.stderr)
                confirmation = getpass.getpass('Ulangi kata sandi: ', stream=sys.stderr)
        except (getpass.GetPassWarning, EOFError, KeyboardInterrupt) as exc:
            raise CommandError('Jalankan seeder dari terminal interaktif.') from exc
        if password != confirmation:
            raise CommandError('Konfirmasi kata sandi tidak cocok.')
        try:
            validate_password(password, candidate)
        except ValidationError as exc:
            raise CommandError('; '.join(map(str, exc))) from exc
        candidate.set_password(password)
        _, created = User.objects.get_or_create(username=candidate.username, defaults={'password': candidate.password})
        if created:
            self.stdout.write(f'Akun {candidate.username} berhasil dibuat.')
        else:
            self.stdout.write(f'Akun {candidate.username} sudah ada; tidak diubah.')
