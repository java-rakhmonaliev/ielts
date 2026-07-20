import environ
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

env = environ.Env()


class Command(BaseCommand):
    help = "Creates the admin superuser from DJANGO_SUPERUSER_* in .env, if it doesn't exist yet."

    def handle(self, *args, **options):
        User = get_user_model()
        username = env("DJANGO_SUPERUSER_USERNAME", default="admin")
        email = env("DJANGO_SUPERUSER_EMAIL", default="")
        password = env("DJANGO_SUPERUSER_PASSWORD", default=None)

        if not password:
            self.stderr.write("DJANGO_SUPERUSER_PASSWORD is not set in .env — nothing to do.")
            return

        if User.objects.filter(username=username).exists():
            self.stdout.write(f"User '{username}' already exists — skipping.")
            return

        User.objects.create_superuser(username=username, email=email, password=password)
        self.stdout.write(self.style.SUCCESS(f"Created superuser '{username}'."))
