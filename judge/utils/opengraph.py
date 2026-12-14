from django.core.cache import cache
from django.template.defaultfilters import truncatewords

from judge.jinja2.markdown import markdown
from judge.jinja2.reference import reference


def generate_opengraph(cache_key, data):
    metadata = cache.get(cache_key)
    if metadata is None:
        description = None
        tree = reference(markdown(data)).tree
        for p in tree.iterfind(".//p"):
            text = p.text_content().strip()
            if text:
                description = text
                break
        if description:
            for remove in (r"\[", r"\]", r"\(", r"\)"):
                description = description.replace(remove, "")
        # An inline figure (```svg) is a data: URI, never a usable og:image.
        image = next(
            (
                src
                for src in (img.get("src") for img in tree.xpath(".//img"))
                if src and not src.lower().startswith("data:")
            ),
            None,
        )
        metadata = truncatewords(description, 60), image
        cache.set(cache_key, metadata, 86400)
    return metadata
