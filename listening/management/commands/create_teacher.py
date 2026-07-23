"""Create (or reset) a teacher login for the Exam Studio.

Django's own createsuperuser is interactive, which doesn't work through
`docker exec` on the server. This does the same job in one non-interactive
command, and can also reset a forgotten password without touching anything else
on the account.

    python manage.py create_teacher aziza
    python manage.py create_teacher aziza --password 'chosen-password'
    python manage.py create_teacher aziza --reset-password

Without --password a strong one is generated and printed once.
"""

import secrets
import string

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

# Ambiguous characters left out so the password can be read off a screen and
# typed without confusing 0/O or 1/l/I.
_ALPHABET = (
    "".join(c for c in string.ascii_letters if c not in "lIO")
    + "".join(c for c in string.digits if c not in "01")
    + "!@#$%^&*-_=+"
)


def generate_password(length=16):
    return "".join(secrets.choice(_ALPHABET) for _ in range(length))


class Command(BaseCommand):
    help = "Create a teacher login (or reset its password)."

    def add_arguments(self, parser):
        parser.add_argument("username")
        parser.add_argument("--email", default="")
        parser.add_argument(
            "--password",
            default=None,
            help="Set this password. Omit to generate a strong one and print it.",
        )
        parser.add_argument(
            "--reset-password",
            action="store_true",
            help="The account already exists — just set a new password.",
        )

    def handle(self, *args, **options):
        User = get_user_model()
        username = options["username"].strip()
        if not username:
            raise CommandError("Username cannot be blank.")

        password = options["password"] or generate_password()
        generated = options["password"] is None

        user = User.objects.filter(username=username).first()
        if user and not options["reset_password"]:
            raise CommandError(
                f"User '{username}' already exists. "
                f"Use --reset-password to give it a new password."
            )

        if user:
            user.set_password(password)
            user.save(update_fields=["password"])
            action = "Password reset for"
        else:
            user = User.objects.create_superuser(
                username=username, email=options["email"], password=password
            )
            action = "Created teacher login"

        self.stdout.write(self.style.SUCCESS(f"{action} '{username}'."))
        if generated:
            self.stdout.write("")
            self.stdout.write(f"  username: {username}")
            self.stdout.write(f"  password: {password}")
            self.stdout.write("")
            self.stdout.write(
                self.style.WARNING(
                    "Shown once — it is stored hashed and cannot be read back. "
                    "Change it after the first sign-in via 'Change password' in the admin header."
                )
            )
