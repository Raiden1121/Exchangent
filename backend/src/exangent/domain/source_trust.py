"""URL classification for material portals and potential host institution pages."""

import re
import unicodedata
from typing import Literal
from urllib.parse import urlsplit

MATERIAL_HOSTS = (
    "drive.google.com",
    "docs.google.com",
    "drive.usercontent.google.com",
)
_NAME_STOPWORDS = {
    "and", "of", "the", "university", "universite", "universidad",
    "universita", "college", "institute", "institution", "school",
    "technology", "technologies", "national", "international",
}


def classify_candidate_link(url: str) -> Literal["material_portal", "potential_host_page", "unsupported"]:
    """Classify a PDF link without treating an arbitrary HTTPS page as official."""
    try:
        parsed = urlsplit(url.strip())
        host = (parsed.hostname or "").rstrip(".").lower()
        _ = parsed.port
    except (AttributeError, ValueError):
        return "unsupported"
    if parsed.scheme.lower() != "https" or not host or parsed.username or parsed.password:
        return "unsupported"
    if any(host == domain or host.endswith(f".{domain}") for domain in MATERIAL_HOSTS):
        return "material_portal"
    return "potential_host_page"


def is_usable_host_url(url: str | None) -> bool:
    """Return whether a URL can be read as a host institution web source."""
    return isinstance(url, str) and classify_candidate_link(url) == "potential_host_page"


def host_page_relevant(url: str, school_name: str, country: str = "") -> bool:
    """Conservatively require school or country words to appear in the domain."""
    if not is_usable_host_url(url):
        return False
    host = (urlsplit(url).hostname or "").lower()
    host_words = set(re.findall(r"[a-z0-9]+", host))
    for value in (school_name, country):
        normalized = unicodedata.normalize("NFKD", value).casefold()
        words = set(re.findall(r"[a-z0-9]+", normalized))
        meaningful = {word for word in words if len(word) >= 4 and word not in _NAME_STOPWORDS}
        if meaningful & host_words:
            return True
    return False
