import base64
import ipaddress
import re
import socket
from enum import Enum
from urllib.parse import parse_qs, urlparse


class LinkKind(Enum):
    AUDIO = "audio"
    VIDEO = "video"


AUDIO_HOSTS = {"music.youtube.com"}
SHORTCODE_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
INSTAGRAM_HOSTS = {"instagram.com", "www.instagram.com", "m.instagram.com", "instagr.am", "www.instagr.am"}


def normalize(link: str) -> str:
    url = link if "://" in link else f"https://{link}"
    return _simplify_instagram(url) if is_instagram(url) else url


def classify(url: str) -> LinkKind | None:
    if urlparse(url).scheme.lower() not in ("http", "https"):
        return None
    return LinkKind.AUDIO if _host(url) in AUDIO_HOSTS else LinkKind.VIDEO


def is_public(url: str) -> bool:
    """False for links into the server's own network, which users must not reach through the bot."""
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(_host(url), None)}
    except (OSError, UnicodeError):
        return False
    return bool(addresses) and all(ipaddress.ip_address(address.split("%")[0]).is_global for address in addresses)


def is_instagram(url: str) -> bool:
    return _host(url) in INSTAGRAM_HOSTS


def _host(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


def _simplify_instagram(url: str) -> str:
    """Rewrite story links into ones yt-dlp can download.

    A single story opens as a regular post; Instagram often refuses the story list yt-dlp would fetch instead.
    """
    parts = urlparse(url)._replace(netloc="www.instagram.com")
    parts = parts._replace(path=_expand_highlight(parts.path))
    story = re.fullmatch(r"/stories/(?!highlights/)[^/]+/([0-9]+)/?", parts.path)
    media_id = story[1] if story else parse_qs(parts.query).get("story_media_id", [""])[0].split("_")[0]
    if re.fullmatch(r"[0-9]+", media_id):
        return f"https://www.instagram.com/p/{_shortcode(int(media_id))}/"
    return parts.geturl()


def _expand_highlight(path: str) -> str:
    """The app shares highlights as /s/<base64 of "highlight:ID">."""
    share = re.fullmatch(r"/s/([\w-]+)=*/?", path)
    if share is None:
        return path
    try:
        decoded = base64.urlsafe_b64decode(share[1] + "=" * (-len(share[1]) % 4))
    except ValueError:
        return path
    highlight = re.fullmatch(rb"highlight:([0-9]+)", decoded)
    return f"/stories/highlights/{highlight[1].decode()}/" if highlight else path


def _shortcode(media_id: int) -> str:
    """The ID used in post links: the media ID in base 64."""
    code = ""
    while media_id:
        media_id, digit = divmod(media_id, 64)
        code = SHORTCODE_ALPHABET[digit] + code
    return code
