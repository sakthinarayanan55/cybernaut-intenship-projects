"""Custom template filters for Tamil localization of demo person and village names."""
from django import template

from core.i18n_names import localize_text

register = template.Library()


@register.filter(name="ta_text")
def ta_text(value):
    return localize_text(value)
