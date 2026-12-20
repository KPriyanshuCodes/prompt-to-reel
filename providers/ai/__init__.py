"""AI provider registry (M7, WS-A)."""
from providers.registry import register_provider

from .host_agent import HostAgentContentGenerator
from .template import TemplateContentGenerator


def _template(**kwargs):
    return TemplateContentGenerator()


def _host_agent(**kwargs):
    return HostAgentContentGenerator()


register_provider("ai", "template", _template)
register_provider("ai", "host_agent", _host_agent)

__all__ = ["TemplateContentGenerator", "HostAgentContentGenerator"]
