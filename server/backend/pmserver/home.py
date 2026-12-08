"""The front page at the server's root (/PaperMeister/ on paleoserver).

Until S1 brings documents and sign-in, it says what this is and whether it is
healthy — the lab portal's card lands here. No sign-in needed; it shows only
what /healthz already shows.
"""
from django.shortcuts import render
from django.views.decorators.http import require_GET

from .health import report


@require_GET
def home(request):
    body, status = report()
    return render(request, 'pmserver/home.html', {'health': body}, status=status)
