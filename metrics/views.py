"""Server-rendered pages. Every view is read-only (GET) and public."""

from __future__ import annotations

from django.http import Http404
from django.shortcuts import render
from django.views.decorators.http import require_GET

from . import dashboards, selectors
from .models import BuildLog, State
from .sources.registry import CITATIONS


def _ctx(request, **extra):
    return {
        "has_data": selectors.has_data(),
        "last_build": selectors.last_build(),
        "nav": (
            request.resolver_match.url_name if request.resolver_match else ""
        ),
        **extra,
    }


def _render(request, template, **extra):
    context = _ctx(request, **extra)
    cards = context.get("cards") or {}
    context["chart_specs"] = {
        key: c["spec"] for key, c in cards.items() if c is not None
    }
    return render(request, template, context)


@require_GET
def overview(request):
    data = dashboards.overview_page() if selectors.has_data() else {}
    return _render(request, "metrics/overview.html", **data)


@require_GET
def coverage(request):
    data = dashboards.coverage_page() if selectors.has_data() else {}
    return _render(request, "metrics/coverage.html", **data)


@require_GET
def spending(request):
    data = dashboards.spending_page() if selectors.has_data() else {}
    return _render(request, "metrics/spending.html", **data)


@require_GET
def premiums(request):
    state = request.GET.get("state", "").upper()
    valid = {s.abbr for s in selectors.states()}
    data = (
        dashboards.premiums_page(state if state in valid else None)
        if selectors.has_data()
        else {}
    )
    return _render(request, "metrics/premiums.html", **data)


@require_GET
def methods(request):
    return _render(
        request,
        "metrics/methods.html",
        citations=CITATIONS,
        published=dashboards.published_estimates(),
        builds=list(BuildLog.objects.order_by("step")),
    )


@require_GET
def state_detail(request, abbr):
    abbr = abbr.upper()
    if not State.objects.filter(abbr=abbr).exists():
        raise Http404("Unknown state")
    state = State.objects.get(abbr=abbr)
    data = dashboards.state_page(abbr) if selectors.has_data() else {}
    return _render(request, "metrics/state.html", state=state, **data)
