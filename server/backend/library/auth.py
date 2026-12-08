"""Sign-in by user ID alone (decision 12-08: a few people, internal network only).

The API carries `X-PM-User: <ID>` on every request; the web opens a session from
a form that asks only for the ID. An ID nobody registered is refused with 401 —
a typo must not create a user — and so is an inactive one. Registering is for
the admin (Django admin, or `manage.py adduser <ID>`).

A custom header is one a browser on another site cannot be made to send, so the
API needs no CSRF check for it; session requests keep Django's CSRF.
When passwords or tokens are wanted, another authentication class goes here and
the paths stay as they are.
"""
from django.contrib.auth import get_user_model
from rest_framework import authentication, exceptions

HEADER = 'HTTP_X_PM_USER'


def find_user(user_id: str):
    """The active user with this ID, or None."""
    user_id = (user_id or '').strip()
    if not user_id:
        return None
    User = get_user_model()
    return User.objects.filter(username=user_id, is_active=True).first()


class UserIdAuthentication(authentication.BaseAuthentication):
    def authenticate(self, request):
        raw = request.META.get(HEADER)
        if raw is None:
            return None          # no header: let the session try
        user = find_user(raw)
        if user is None:
            raise exceptions.AuthenticationFailed('unknown user ID')
        return user, None

    def authenticate_header(self, request):
        # Makes DRF answer 401 (not 403) when no credentials came.
        return 'PM-User'
