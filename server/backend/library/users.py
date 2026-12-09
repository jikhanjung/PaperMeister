"""Users, for admins: who is registered, add one, switch one off, fix a name, put them
in groups. People in a group see each other's documents and collections, less what
each keeps private (library.queries); someone in no group sees only their own.
Who is an admin is not changed here (decision 12-09: the lab head alone); the
server's `manage.py adduser --admin` is the only way.

An ID is the only credential (decision 12-08), so there are no passwords to manage.
Nobody is deleted — their lists and uploads stay; a user switched off can't sign in,
and their open sessions end at the next request (Django drops inactive users).
"""
from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from .documents import upload_source

ID_MAX = 150


@staff_member_required(login_url='sign-in')
@require_GET
def users(request):
    User = get_user_model()
    rows = (User.objects.order_by('-is_active', 'username')
            .annotate(items=Count('sources__items', distinct=True),
                      questions=Count('conversations__turns', distinct=True))
            .prefetch_related('groups'))
    groups = Group.objects.order_by('name').annotate(members=Count('user'))
    return render(request, 'library/users.html', {'section': 'users', 'rows': rows, 'groups': groups})


@staff_member_required(login_url='sign-in')
@require_POST
def group_add(request):
    name = (request.POST.get('name') or '').strip()[:150]
    if not name:
        messages.error(request, _('Write a group name.'))
    elif Group.objects.filter(name__iexact=name).exists():
        messages.error(request, _('There is already a group %(name)s.') % {'name': name})
    else:
        Group.objects.create(name=name)
        messages.success(request, _('Made the group %(name)s.') % {'name': name})
    return redirect('web-users')


@staff_member_required(login_url='sign-in')
@require_POST
def group_delete(request, pk: int):
    group = get_object_or_404(Group, pk=pk)
    messages.success(request, _('Deleted the group %(name)s; its members no longer share through it.') % {'name': group.name})
    group.delete()
    return redirect('web-users')


@staff_member_required(login_url='sign-in')
@require_POST
def add(request):
    User = get_user_model()
    user_id = (request.POST.get('user_id') or '').strip()
    name = (request.POST.get('name') or '').strip()
    if not user_id or len(user_id) > ID_MAX or any(c.isspace() for c in user_id):
        messages.error(request, _('An ID is one word, at most %(n)d characters.') % {'n': ID_MAX})
    elif User.objects.filter(username__iexact=user_id).exists():
        messages.error(request, _('%(id)s is already registered.') % {'id': user_id})
    else:
        first, _sep, last = name.partition(' ')
        user = User(username=user_id, first_name=first[:150], last_name=last[:150], is_staff=False, is_superuser=False)
        user.set_unusable_password()
        user.save()
        upload_source(user)
        messages.success(request, _('Registered %(id)s.') % {'id': user_id})
    return redirect('web-users')


@staff_member_required(login_url='sign-in')
@require_POST
def change(request, pk: int):
    user = get_object_or_404(get_user_model(), pk=pk)
    what, on = request.POST.get('what'), request.POST.get('on') == '1'
    if user == request.user and what == 'active':
        messages.error(request, _('You cannot change your own account here.'))
    elif what == 'active':
        user.is_active = on
        user.save(update_fields=['is_active'])
        messages.success(request, (_('%(id)s can sign in again.') if on else _('%(id)s can no longer sign in.')) % {'id': user.username})
    elif what == 'groups':
        wanted = [int(g) for g in request.POST.getlist('group') if g.isdigit()]
        user.groups.set(Group.objects.filter(pk__in=wanted))
        messages.success(request, _('Saved the groups of %(id)s.') % {'id': user.username})
    elif what == 'name':
        first, _sep, last = (request.POST.get('name') or '').strip().partition(' ')
        user.first_name, user.last_name = first[:150], last[:150]
        user.save(update_fields=['first_name', 'last_name'])
        messages.success(request, _('Saved.'))
    return redirect('web-users')

