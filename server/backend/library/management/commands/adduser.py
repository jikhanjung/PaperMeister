"""Register a user ID: `manage.py adduser <ID> [--name "Full Name"] [--admin]`.

IDs are the only credential (decision 12-08), so nobody gets a password here.
`--admin` makes a staff superuser who must then set a password for Django admin
(`manage.py changepassword <ID>`).
"""
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from library.documents import upload_source


class Command(BaseCommand):
    help = 'Register a user ID (sign-in by ID only).'

    def add_arguments(self, parser):
        parser.add_argument('user_id')
        parser.add_argument('--name', default='', help='full name, shown in lists')
        parser.add_argument('--admin', action='store_true', help='staff + superuser (needs a password after)')

    def handle(self, user_id, name, admin, **_):
        user_id = user_id.strip()
        if not user_id:
            raise CommandError('empty ID')
        User = get_user_model()
        if User.objects.filter(username=user_id).exists():
            raise CommandError(f'{user_id} is already registered')
        first, _, last = name.partition(' ')
        user = User(username=user_id, first_name=first, last_name=last,
                    is_staff=admin, is_superuser=admin)
        user.set_unusable_password()
        user.full_clean(exclude=['password'])
        user.save()
        upload_source(user)
        self.stdout.write(f'registered {user_id}' + (' (admin: set a password with changepassword)' if admin else ''))
