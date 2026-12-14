"""The 3-D model of a figure panel, from the server's cache (devlog 20261214_P01).

The figure page links a panel that has one to `d/<sha256>/recon/<key>`: a viewer
like i2m's own (`?model=<key>`), served here so it works without i2m — a model the
server had made exists only here. The viewer reads `…/<key>.json`, the model put
back in i2m's shape (`library.recon.model_json`).
"""
import json

from django.contrib.auth.decorators import login_required
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.clickjacking import xframe_options_sameorigin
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


@xframe_options_sameorigin      # the figures tab shows it over the page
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


@login_required
@require_GET
def picture(request, sha256: str, key: str, which: str):
    if which not in ('mask', 'parts'):
        raise Http404('no such picture')
    model = _model(request, sha256, key)
    response = FileResponse(open(recon.picture_path(model, which), 'rb'),   # noqa: SIM115 — FileResponse closes it
                            content_type='image/webp')
    response['Cache-Control'] = 'private, max-age=86400'
    return response


@login_required
@require_GET
def model_ply(request, sha256: str, key: str):
    model = _model(request, sha256, key)
    colours = 'photo' if request.GET.get('colours') == 'photo' else 'parts'
    response = HttpResponse(recon.ply(model, colours), content_type='application/octet-stream')
    response['Content-Disposition'] = f'attachment; filename="{key}-{colours}.ply"'
    return response


def links(model: ReconModel, absolute=lambda path: path) -> dict:
    """Where to get a model: the viewer, its data (i2m's JSON), a PLY mesh, the two
    segmentation pictures. `absolute` makes them full URLs (the MCP tools)."""
    sha, key = model.document.sha256, model.key
    return {'viewer_url': absolute(reverse('web-recon', args=[sha, key])),
            'model_json_url': absolute(reverse('web-recon-json', args=[sha, key])),
            'ply_url': absolute(reverse('web-recon-ply', args=[sha, key])),
            'mask_url': absolute(reverse('web-recon-picture', args=[sha, key, 'mask'])),
            'parts_url': absolute(reverse('web-recon-picture', args=[sha, key, 'parts']))}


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
                sha = fig.document.sha256
                p['recon'] = reverse('web-recon', args=[sha, m.key])
                p['relief'] = m.relief_e
                p['seg_mask'] = reverse('web-recon-picture', args=[sha, m.key, 'mask'])
                p['seg_parts'] = reverse('web-recon-picture', args=[sha, m.key, 'parts'])
                # The pictures' place in the panel box; not found yet → fitted into the box.
                x0, y0, x1, y1 = json.loads(m.seg_box) if m.seg_box else (0, 0, 1000, 1000)
                p['seg_style'] = (f'left:{x0 / 10:.2f}%;top:{y0 / 10:.2f}%;'
                                  f'width:{(x1 - x0) / 10:.2f}%;height:{(y1 - y0) / 10:.2f}%')
                p['seg_fitted'] = not m.seg_box
                v['models'] = v.get('models', 0) + 1
