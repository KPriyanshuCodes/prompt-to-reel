"""Video provider registries (M7, WS-A): clip sources + renderers."""
from providers.registry import register_provider


def _local_stock(**kwargs):
    from .local_stock import LocalStock

    return LocalStock()


def _pexels_api(**kwargs):
    from .pexels_api import PexelsAPI

    return PexelsAPI()


def _animated_renderer(style: str | None = None, **kwargs):
    from .animated_renderer import AnimatedRenderer

    return AnimatedRenderer(style=style)


def _stock_renderer(video_source: str = "local_stock", **kwargs):
    from .stock_renderer import StockRenderer

    return StockRenderer(video_source=video_source)


register_provider("video", "local_stock", _local_stock)
register_provider("video", "pexels_api", _pexels_api)
register_provider("video_renderer", "animated", _animated_renderer)
register_provider("video_renderer", "stock", _stock_renderer)
