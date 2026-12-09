"""A password in front of the admin pages.

Sign-in is by ID alone (decision 12-08), so anyone who types an admin's ID has their
session. The admin pages — processing status, users, Django admin — also want the
admin's password, asked once and good for UNLOCK_SECONDS since the last admin page.
Repeated wrong passwords lock the gate for a while. An admin with no password set
can't open them: `manage.py changepassword <ID>` on the server.
"""
import time

from django import forms
from django.conf import settings
from django.core.cache import cache
from django.shortcuts import redirect, render
from django.urls import get_script_prefix, reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods

GATED = ('/status', '/users', '/admin/')
SESSION_KEY = 'pm_admin_until'
UNLOCK_SECONDS = 60 * 60
MAX_FAILURES = 5
LOCKOUT_SECONDS = 15 * 60


def gated(path: str) -> bool:
    return any(path == p.rstrip('/') or path.startswith(p.rstrip('/') + '/') for p in GATED)


def unlocked(request) -> bool:
    return request.session.get(SESSION_KEY, 0) > time.time()


class AdminGateMiddleware:
    """An admin on a gated page without an unlocked session goes to the password page.
    Anyone else passes through: the views themselves refuse non-admins."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, 'user', None)
        if gated(request.path_info) and user is not None and user.is_authenticated and user.is_staff:
            if not unlocked(request):
                return redirect(reverse('admin-unlock') + '?next=' + request.get_full_path())
            request.session[SESSION_KEY] = time.time() + UNLOCK_SECONDS     # good for another hour
        return self.get_response(request)


class UnlockForm(forms.Form):
    password = forms.CharField(widget=forms.PasswordInput, strip=False)


def _failures_key(user) -> str:
    return f'pm-admin-failures-{user.pk}'


@require_http_methods(['GET', 'POST'])
def unlock(request):
    user = request.user
    if not (user.is_authenticated and user.is_staff):
        return redirect(reverse('sign-in') + '?next=' + request.get_full_path())
    next_url = request.POST.get('next') or request.GET.get('next') or ''
    # `next` is a full path, with the site's sub-path (/PaperMeister) in front.
    if not url_has_allowed_host_and_scheme(next_url, {request.get_host()}, request.is_secure()) or not gated(
            next_url.split('?')[0].removeprefix((settings.FORCE_SCRIPT_NAME or get_script_prefix()).rstrip('/'))):
        next_url = reverse('web-status')
    form = UnlockForm(request.POST or None)
    error, status = '', 200
    failures = cache.get(_failures_key(user), 0)
    if not user.has_usable_password():
        error, status = _('This admin has no password yet. Set one on the server: manage.py changepassword %(id)s') % {
            'id': user.username}, 403
    elif failures >= MAX_FAILURES:
        error, status = _('Too many wrong passwords. Try again in 15 minutes.'), 429
    elif request.method == 'POST' and form.is_valid():
        if user.check_password(form.cleaned_data['password']):
            cache.delete(_failures_key(user))
            request.session.cycle_key()
            request.session[SESSION_KEY] = time.time() + UNLOCK_SECONDS
            return redirect(next_url)
        cache.set(_failures_key(user), failures + 1, LOCKOUT_SECONDS)
        error, status = _('Wrong password.'), 401
    return render(request, 'pmserver/unlock.html', {'form': form, 'next': next_url, 'error': error}, status=status)


@require_http_methods(['POST'])
def lock(request):
    request.session.pop(SESSION_KEY, None)
    return redirect('web-library')
