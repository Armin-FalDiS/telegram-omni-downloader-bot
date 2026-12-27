import asyncio
from dataclasses import dataclass, replace
from pathlib import Path

from yt_dlp import YoutubeDL

from links import is_public

FALLBACK_VIDEO_SELECTOR = "bestvideo*+bestaudio/bestvideo*"
FALLBACK_VIDEO_SORT = ["res", "fps", "vcodec:h264"]
# Elsewhere, several videos means a channel or playlist rather than a post.
MULTI_VIDEO_EXTRACTORS = {"Instagram", "InstagramStory", "Twitter", "Reddit", "Bluesky", "Tumblr", "Facebook"}
MAX_VIDEOS_PER_POST = 20
CODEC_RANK = {"av01": 1, "vp9": 2, "vp09": 2, "avc1": 3}


class AudioOnly(Exception):
    pass


@dataclass(frozen=True)
class VideoOption:
    quality: int
    fps: int
    selector: str
    size: int | None

    @property
    def label(self) -> str:
        return f"{self.quality}p{self.fps}" if self.fps > 30 else f"{self.quality}p"


@dataclass(frozen=True)
class MediaFile:
    path: Path
    title: str
    artist: str | None
    duration: int | None
    width: int | None
    height: int | None


class Downloader:
    def __init__(self, cookies_file: str):
        self._params = {
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "noplaylist": True,
            "playlistend": MAX_VIDEOS_PER_POST,
            "match_filter": _skip_photos,
            "cookiefile": cookies_file,
        }

    async def video_options(self, url: str) -> list[VideoOption]:
        """Quality options for a single video; empty when the post holds several."""
        videos = _videos(await asyncio.to_thread(self._extract, url))
        if len(videos) > 1:
            return []
        info = videos[0]
        formats = info.get("formats") or []
        if formats and all(fmt.get("vcodec") == "none" for fmt in formats):
            raise AudioOnly
        return _best_option_per_quality(info.get("formats") or [], info.get("duration"))

    async def videos(self, url: str, option: VideoOption | None, directory: Path) -> list[MediaFile]:
        params = {
            "format": option.selector if option else FALLBACK_VIDEO_SELECTOR,
            "format_sort": FALLBACK_VIDEO_SORT,
            "merge_output_format": "mp4",
            "postprocessors": [{"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"}],
        }
        return await asyncio.to_thread(self._download, url, directory, params)

    async def audio(self, url: str, directory: Path) -> MediaFile:
        params = {
            "format": "bestaudio/best",
            "writethumbnail": True,
            "postprocessors": [
                {"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"},
                {"key": "FFmpegMetadata"},
                {"key": "FFmpegThumbnailsConvertor", "format": "jpg"},
                {"key": "EmbedThumbnail"},
            ],
        }
        [media] = await asyncio.to_thread(self._download, url, directory, params)
        return replace(media, path=media.path.rename(media.path.with_suffix(".m4a")))

    def _extract(self, url: str) -> dict:
        return self._run(url, self._params, download=False)

    def _run(self, url: str, params: dict, download: bool) -> dict:
        if not is_public(url):
            raise ValueError("Not a public address")
        with YoutubeDL(params) as ydl:
            return ydl.extract_info(url, download=download)

    def _download(self, url: str, directory: Path, params: dict) -> list[MediaFile]:
        params = {**self._params, **params, "outtmpl": str(directory / "%(id)s.%(ext)s")}
        info = self._run(url, params, download=True)
        return [_media_file(video) for video in _videos(info)]


def _skip_photos(info: dict, *, incomplete: bool = False) -> str | None:
    """yt-dlp aborts the whole post on an entry without formats, e.g. a photo in an Instagram carousel."""
    return "not a video" if "formats" in info and not info["formats"] else None


def _videos(info: dict | None) -> list[dict]:
    if info is None:
        raise ValueError("No video at this link")
    if "entries" not in info:
        return [info]
    videos = [entry for entry in info["entries"] if entry]
    if not videos:
        raise ValueError("No videos in this post")
    if len(videos) > 1 and info.get("extractor_key") not in MULTI_VIDEO_EXTRACTORS:
        raise ValueError("Playlists are not supported")
    return videos


def _media_file(info: dict) -> MediaFile:
    return MediaFile(
        path=Path(info["requested_downloads"][0]["filepath"]),
        title=info.get("track") or info.get("title") or "",
        artist=", ".join(info.get("artists") or []) or info.get("uploader"),
        duration=int(info["duration"]) if info.get("duration") else None,
        width=info.get("width"),
        height=info.get("height"),
    )


def _best_option_per_quality(formats: list[dict], duration: float | None) -> list[VideoOption]:
    audio_size = _audio_size(formats, duration)
    best: dict[int, dict] = {}
    for fmt in formats:
        if fmt.get("vcodec") == "none" or not fmt.get("height"):
            continue
        quality = _quality(fmt)
        if quality not in best or _rank(fmt) > _rank(best[quality]):
            best[quality] = fmt
    return [_option(quality, best[quality], duration, audio_size) for quality in sorted(best)]


def _quality(fmt: dict) -> int:
    return min(fmt["height"], fmt.get("width") or fmt["height"])


def _rank(fmt: dict) -> tuple:
    codec = (fmt.get("vcodec") or "").split(".")[0]
    codec_rank = CODEC_RANK.get(codec, 0)
    is_direct = not (fmt.get("protocol") or "").startswith("m3u8")
    return fmt.get("fps") or 0, codec_rank, is_direct, fmt.get("tbr") or 0


def _option(quality: int, fmt: dict, duration: float | None, audio_size: int | None) -> VideoOption:
    format_id = fmt["format_id"]
    has_audio = fmt.get("acodec") not in (None, "none")
    # The bare format is for silent videos, which have no audio to merge.
    selector = format_id if has_audio else f"{format_id}+bestaudio[ext=m4a]/{format_id}+bestaudio/{format_id}"
    size = _size(fmt, duration)
    if size is not None and not has_audio:
        size += audio_size or 0
    return VideoOption(quality, round(fmt.get("fps") or 0), selector, size)


def _audio_size(formats: list[dict], duration: float | None) -> int | None:
    audio = [fmt for fmt in formats if fmt.get("vcodec") == "none" and fmt.get("acodec") not in (None, "none")]
    preferred = [fmt for fmt in audio if fmt.get("ext") == "m4a"] or audio
    return max((size for fmt in preferred if (size := _size(fmt, duration))), default=None)


def _size(fmt: dict, duration: float | None) -> int | None:
    size = fmt.get("filesize") or fmt.get("filesize_approx")
    if size:
        return int(size)
    if fmt.get("tbr") and duration:
        return int(fmt["tbr"] * 1000 / 8 * duration)
    return None
