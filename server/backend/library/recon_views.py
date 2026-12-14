"""The 3-D model of a figure panel, from the server's cache (devlog 20261214_P01).

The figure page links a panel that has one to `d/<sha256>/recon/<key>`: a viewer
like i2m's own (`?model=<key>`), served here so it works without i2m — a model the
server had made exists only here. The viewer reads `…/<key>.json`, the model put
back in i2m's shape (`library.recon.model_json`).
"""
import json

from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_GET

from . import recon
from .models import ReconModel
from .pages import _visible


def _model(request, sha256: str, key: str) -> ReconModel:
    doc = _visible(request, sha256)
    model = (ReconModel.objects.filter(document=doc, key=key, accepted=True).exclude(key='')
             .select_related('document', 'figure').first())
    if model is None or not recon.has_files(model):
        raise Http404('no such model')
    return model


@login_required
@require_GET
def viewer(request, sha256: str, key: str):
    model = _model(request, sha256, key)
    fig = model.figure
    return render(request, 'library/recon.html', {
        'model': model, 'doc': model.document,
        'json_url': reverse('web-recon-json', args=[sha256, key]),
        'figure_url': (reverse('web-document', args=[sha256]) + f'?tab=figs&fig={fig.pk}') if fig else '',
        'figure_name': fig.name if fig else '',
    })


@login_required
@require_GET
def model_json(request, sha256: str, key: str):
    response = JsonResponse(recon.model_json(_model(request, sha256, key)))
    response['Cache-Control'] = 'private, max-age=86400'
    return response


def panel_links(figures, views: list[dict]) -> None:
    """Put each panel's 3-D model link (`recon`) on the figure views in place."""
    by_id = {f.pk: f for f in figures}
    models = recon.models_by_panel(list(by_id.values()))
    if not models:
        return
    for v in views:
        fig = by_id.get(v['id'])
        if fig is None:
            continue
        for p in v['panels']:
            m = recon.model_for_panel(models, fig, p['label'], json.dumps(p['bbox_figure_1000']))
            if m is not None:
                p['recon'] = reverse('web-recon', args=[fig.document.sha256, m.key])
                p['relief'] = m.relief_e
