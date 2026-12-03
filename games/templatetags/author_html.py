"""``{{ task.text|author_html }}``: see games.site.author_html."""
from django import template

from games.site.author_html import prepare_author_html

register = template.Library()


@register.filter(name='author_html')
def author_html(value):
    return prepare_author_html(value)
