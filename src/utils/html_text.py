"""Escaping for values placed into email HTML."""

import html


def escape_html(value):
    """Text safe to put in HTML content or a quoted attribute. None -> ""."""
    if value is None:
        return ""
    return html.escape(str(value), quote=True)
