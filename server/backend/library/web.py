"""The web sign-in: a form that asks only for the user ID."""
from django import forms
from django.contrib.auth import login, logout
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_POST

from .auth import find_user


class SignInForm(forms.Form):
    user_id = forms.CharField(label='ID', max_length=150, strip=True)

    def clean_user_id(self):
        user = find_user(self.cleaned_data['user_id'])
        if user is None:
            raise forms.ValidationError(_('Unknown ID.'))
        self.user = user
        return self.cleaned_data['user_id']


@require_http_methods(['GET', 'POST'])
def sign_in(request):
    next_url = request.POST.get('next') or request.GET.get('next') or ''
    if not url_has_allowed_host_and_scheme(next_url, {request.get_host()}, request.is_secure()):
        next_url = ''
    form = SignInForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        # The ID is the only credential, so the backend is named outright.
        login(request, form.user, backend='django.contrib.auth.backends.ModelBackend')
        return redirect(next_url or reverse('home'))
    return render(request, 'library/sign_in.html', {'form': form, 'next': next_url},
                  status=401 if form.errors else 200)


@require_POST
def sign_out(request):
    logout(request)
    return redirect('home')
