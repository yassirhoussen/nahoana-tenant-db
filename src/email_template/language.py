"""
Which language(s) a tenant's customer emails are written in (Phase 5, owner answer 5.Q3).

French and English are the two supported languages. The tenant's `settings.locale.locales` lists
them, first one primary: ["fr-CA", "en-CA"] gives a bilingual email, French first; ["en-CA"] gives
English only. Every wording in a template is written once per language and picked here:

    lang = Language.current()
    lang.t("Articles", "Items")                  # "Articles / Items", "Articles" or "Items"
    lang.block("Merci !", "Thank you!")          # "Merci !" + "Thank you!" on a second line (html: italic)
"""
SUPPORTED = ("fr", "en")


class Language:
    def __init__(self, codes):
        ordered = []
        for code in codes or []:
            primary = str(code).split("-")[0].lower()
            if primary in SUPPORTED and primary not in ordered:
                ordered.append(primary)
        self.codes = ordered or ["en"]

    @classmethod
    def current(cls):
        from src.config.tenant_settings import current_settings
        from src.exceptions import TenantContextError
        try:
            return cls(current_settings().locale.locales)
        except TenantContextError:
            return cls(["fr", "en"])  # no tenant (a template rendered on its own): the original bilingual layout

    @property
    def html_lang(self):
        return self.codes[0]

    def t(self, fr, en, sep=" / "):
        """The wording in each of the tenant's languages, primary first, joined by `sep`."""
        words = {"fr": fr, "en": en}
        return sep.join(words[c] for c in self.codes)

    def block(self, fr, en, html=False):
        """A sentence in each language on its own line; in html the second one is italic."""
        words = {"fr": fr, "en": en}
        parts = [words[c] for c in self.codes]
        if not html:
            return "\n".join(parts)
        return "<br>\n".join([parts[0]] + [f"<em>{p}</em>" for p in parts[1:]])
