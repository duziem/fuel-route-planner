from collections.abc import Iterable

from rest_framework.exceptions import NotAcceptable
from rest_framework.negotiation import DefaultContentNegotiation
from rest_framework.renderers import BaseRenderer
from rest_framework.request import Request


class FallbackNegotiation(DefaultContentNegotiation):
    """Never refuse a request over its requested representation.

    An unknown ?format= is ignored, and an unsatisfiable Accept header gets the requested format
    or the view's first renderer. DRF would otherwise reply 404 or 406 on an endpoint that exists.
    """

    def select_renderer(
        self, request: Request, renderers: Iterable[BaseRenderer], format_suffix: str | None = None
    ) -> tuple[BaseRenderer, str]:
        renderers = list(renderers)
        try:
            return super().select_renderer(request, renderers, format_suffix)
        except NotAcceptable:
            requested = format_suffix or request.query_params.get(self.settings.URL_FORMAT_OVERRIDE)
            renderer = self.filter_renderers(renderers, requested)[0] if requested else renderers[0]
            return renderer, renderer.media_type

    def filter_renderers(
        self, renderers: Iterable[BaseRenderer], format: str
    ) -> list[BaseRenderer]:
        renderers = list(renderers)
        return [renderer for renderer in renderers if renderer.format == format] or renderers
