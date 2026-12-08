"""Full-resolution cover lookup.

The thumbnail Windows hands us is often only a few hundred pixels wide, which looks soft on a
desktop. We look the album up on Apple's public iTunes Search API and download the same artwork
at up to 3000x3000. To avoid ever showing the wrong album, a candidate is only accepted when it
also *looks* like the thumbnail the player gave us (or, with no thumbnail, when names match well).
"""
from __future__ import annotations

import difflib
import hashlib
import io
import json
import logging
import re
import unicodedata
import urllib.parse
import urllib.request

from PIL import Image, ImageChops, ImageStat

from .config import ART_CACHE_DIR
from .media import Track

log = logging.getLogger(__name__)

SEARCH_URL = "https://itunes.apple.com/search"
FULL_SIZE = 3000
TIMEOUT = 8
HEADERS = {"User-Agent": "CoverWall/1.0"}
IMAGE_MATCH_MAX_DIFF = 30.0   # mean abs RGB difference (0-255) on a 24x24 downscale

_misses: set[str] = set()


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").casefold()
    s = re.sub(r"[\(\[].*?[\)\]]", " ", s)          # drop "(Deluxe Edition)", "[Remastered]" ...
    s = re.sub(r"\s+-\s+(single|ep)$", " ", s)
    s = re.sub(r"[^\w]+", " ", s)
    return " ".join(s.split())


def _sim(a: str, b: str) -> float:
    a, b = _norm(a), _norm(b)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if a in b or b in a:
        return 0.9
    return difflib.SequenceMatcher(None, a, b).ratio()


def _get(url: str, params: dict | None = None) -> bytes:
    if params:
        url = url + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return r.read()


def _image_diff(a: Image.Image, b: Image.Image) -> float:
    a = a.convert("RGB").resize((24, 24), Image.Resampling.BOX)
    b = b.convert("RGB").resize((24, 24), Image.Resampling.BOX)
    return sum(ImageStat.Stat(ImageChops.difference(a, b)).mean) / 3.0


def _resize_url(url: str, size: int) -> str:
    return re.sub(r"/\d+x\d+bb\.(jpg|png|webp)$", f"/{size}x{size}bb.jpg", url)


def _candidates(track: Track, country: str) -> list[dict]:
    queries = []
    if track.album:
        queries.append(({"term": f"{track.artist} {track.album}", "entity": "album"}, "album"))
    queries.append(({"term": f"{track.artist} {track.title}", "entity": "song"}, "song"))
    seen, out = set(), []
    for params, kind in queries:
        params = {**params, "limit": 10, "media": "music"}
        if country:
            params["country"] = country
        try:
            results = json.loads(_get(SEARCH_URL, params)).get("results", [])
        except Exception as e:
            log.info("iTunes search failed (%s): %s", kind, e)
            continue
        for r in results:
            art = r.get("artworkUrl100")
            if not art or art in seen:
                continue
            seen.add(art)
            score = _sim(track.artist, r.get("artistName", ""))
            if track.album:
                score += _sim(track.album, r.get("collectionName", ""))
            else:
                score += _sim(track.title, r.get("trackName", ""))
            if kind == "song":
                score += 0.5 * _sim(track.title, r.get("trackName", ""))
            exact = _norm(track.artist) == _norm(r.get("artistName", ""))
            out.append({"url": art, "score": score, "exact_artist": exact})
    out.sort(key=lambda c: c["score"], reverse=True)
    return out


def _cache_path(track: Track):
    # keep edition names: "1989" and "1989 (Taylor's Version)" have different covers
    exact = lambda s: unicodedata.normalize("NFKC", s or "").casefold().strip()  # noqa: E731
    ident = f"{exact(track.artist)}|{exact(track.album) or exact(track.title)}"
    return ART_CACHE_DIR / (hashlib.sha1(ident.encode()).hexdigest() + ".jpg")


def prune_cache(keep: int = 300) -> None:
    try:
        files = sorted(ART_CACHE_DIR.glob("*.jpg"), key=lambda p: p.stat().st_mtime, reverse=True)
        for p in files[keep:]:
            p.unlink(missing_ok=True)
    except OSError:
        pass


def find_hires(track: Track, thumb: Image.Image | None, country: str) -> Image.Image | None:
    """Return a large cover for `track`, or None when nothing trustworthy was found."""
    path = _cache_path(track)
    if path.exists():
        try:
            img = Image.open(path)
            img.load()
            if thumb is None or _image_diff(img, thumb) <= IMAGE_MATCH_MAX_DIFF:
                path.touch()
                return img.convert("RGB")
        except Exception:
            pass
    if str(path) in _misses or not track.artist:
        return None

    best = None
    for cand in _candidates(track, country)[:6]:
        if thumb is None:
            if cand["exact_artist"] and cand["score"] >= 1.8:   # no picture to compare: names must agree
                best = cand["url"]
                break
            continue
        try:
            small = Image.open(io.BytesIO(_get(cand["url"])))
            diff = _image_diff(small, thumb)
        except Exception:
            continue
        log.debug("candidate %s score=%.2f diff=%.1f", cand["url"], cand["score"], diff)
        if diff <= IMAGE_MATCH_MAX_DIFF:
            best = cand["url"]
            break

    if not best:
        _misses.add(str(path))
        log.info("no hi-res match for %s / %s", track.artist, track.album or track.title)
        return None
    try:
        data = _get(_resize_url(best, FULL_SIZE))
        img = Image.open(io.BytesIO(data))
        img.load()
        ART_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        log.info("hi-res cover %sx%s for %s / %s", img.width, img.height, track.artist, track.album)
        return img.convert("RGB")
    except Exception as e:
        log.info("hi-res download failed: %s", e)
        return None
