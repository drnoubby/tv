#!/usr/bin/env python3
"""Build static TV site into _site/ with site metadata and optimized images."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from PIL import Image, ImageEnhance, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "_site"
MEDIA_DIR = OUT_DIR / "media"
LIVE_BASE_URL = os.environ.get("LIVE_BASE_URL", "https://drnoubby.github.io/tv/").rstrip("/") + "/"

SITE_TIMEOUT_SEC = 10.0
MAX_DOWNLOAD_BYTES = 10 * 1024 * 1024  # 10 MB
MAX_IMAGE_DIM = 1280
MAX_ICON_DIM = 128
USER_AGENT = "Mozilla/5.0 (compatible; TVLinksMetadataBot/1.0)"
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}


class MetadataParser(HTMLParser):
    """Extract title, description, og/twitter image, and icon links from HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.in_title = False
        self.title_chunks: list[str] = []
        self.meta: dict[str, str] = {}
        self.icons: list[tuple[int, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "").strip() for k, v in attrs if k}

        if t == "title":
            self.in_title = True
            return

        if t == "meta":
            content = attr_map.get("content", "")
            if not content:
                return
            prop = attr_map.get("property", "").lower()
            name = attr_map.get("name", "").lower()
            key = prop or name
            if key and key not in self.meta:
                self.meta[key] = content
            return

        if t == "link":
            rel = attr_map.get("rel", "").lower()
            href = attr_map.get("href", "")
            type_attr = attr_map.get("type", "").lower()
            if not href or "svg" in type_attr or href.lower().split("?")[0].endswith(".svg"):
                return
            rel_tokens = set(rel.split())
            if "apple-touch-icon" in rel_tokens or "apple-touch-icon-precomposed" in rel_tokens:
                self.icons.append((1, href))
            elif "icon" in rel_tokens:
                self.icons.append((2, href))

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "title":
            self.in_title = False

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title_chunks.append(data)

    @property
    def html_title(self) -> str:
        return " ".join("".join(self.title_chunks).split())


def clean_text(value: str, max_len: int) -> str:
    text = " ".join((value or "").split())
    if len(text) > max_len:
        text = text[: max_len - 1].rstrip() + "…"
    return text


def is_http_url(url: str) -> bool:
    return bool(re.match(r"^https?://.+", url.strip(), re.IGNORECASE))


def url_hash(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]


def fetch_bytes(url: str, deadline: float, max_bytes: int = MAX_DOWNLOAD_BYTES) -> tuple[bytes, str, str]:
    remaining = deadline - time.monotonic()
    if remaining <= 0.2:
        raise TimeoutError("Per-site timeout exceeded")

    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,image/webp,image/png,image/jpeg,*/*;q=0.8",
            "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.7",
        },
    )
    with urllib.request.urlopen(req, timeout=min(remaining, SITE_TIMEOUT_SEC)) as resp:
        final_url = resp.geturl()
        content_type = (resp.headers.get("Content-Type") or "").lower()
        chunks: list[bytes] = []
        total = 0
        while True:
            if time.monotonic() > deadline:
                raise TimeoutError("Per-site timeout exceeded while reading")
            chunk = resp.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                break
            chunks.append(chunk)
        return b"".join(chunks), content_type, final_url


def extract_dominant_color(img: Image.Image) -> str:
    rgb = img.convert("RGB")
    rgb.thumbnail((48, 48))
    quantized = rgb.quantize(colors=8, method=Image.Quantize.MEDIANCUT)
    palette = quantized.getpalette() or []
    counts = quantized.getcolors() or []
    counts.sort(reverse=True, key=lambda x: x[0])

    best_hex = ""
    fallback_hex = ""
    for _count, idx in counts:
        r = palette[idx * 3]
        g = palette[idx * 3 + 1]
        b = palette[idx * 3 + 2]
        hex_col = f"#{r:02x}{g:02x}{b:02x}"
        if not fallback_hex:
            fallback_hex = hex_col
        brightness = (0.299 * r + 0.587 * g + 0.114 * b)
        spread = max(r, g, b) - min(r, g, b)
        if 45 <= brightness <= 220 and spread >= 25:
            best_hex = hex_col
            break

    return best_hex or fallback_hex or "#3b82f6"


def open_allowed_image(raw: bytes, content_type: str) -> Image.Image | None:
    if "svg" in content_type:
        return None
    head = raw[:256].lstrip().lower()
    if head.startswith(b"<svg") or head.startswith(b"<?xml"):
        return None
    try:
        img = Image.open(io.BytesIO(raw))
        if img.format not in ALLOWED_FORMATS:
            return None
        img.load()
        return img
    except Exception:
        return None


def save_card_and_bg(img: Image.Image, key: str) -> tuple[str, str, str]:
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    color = extract_dominant_color(img)

    # Card image: max 1280px, JPEG (or PNG if transparency)
    card = img.copy()
    card.thumbnail((MAX_IMAGE_DIM, MAX_IMAGE_DIM), Image.Resampling.LANCZOS)
    has_alpha = card.mode in ("RGBA", "LA") or (card.mode == "P" and "transparency" in card.info)
    if has_alpha:
        card_rel = f"media/{key}.png"
        card.convert("RGBA").save(OUT_DIR / card_rel, format="PNG", optimize=True)
    else:
        card_rel = f"media/{key}.jpg"
        card.convert("RGB").save(OUT_DIR / card_rel, format="JPEG", quality=84, optimize=True)

    # Blurred & darkened background image (pre-computed so TV does zero blur)
    bg = img.convert("RGB")
    bg.thumbnail((640, 360), Image.Resampling.LANCZOS)
    bg = bg.filter(ImageFilter.GaussianBlur(radius=18))
    bg = ImageEnhance.Brightness(bg).enhance(0.42)
    bg_rel = f"media/{key}-bg.jpg"
    bg.save(OUT_DIR / bg_rel, format="JPEG", quality=75, optimize=True)

    return card_rel, bg_rel, color


def save_icon(img: Image.Image, key: str) -> tuple[str, str]:
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    color = extract_dominant_color(img)
    icon = img.copy()
    icon.thumbnail((MAX_ICON_DIM, MAX_ICON_DIM), Image.Resampling.LANCZOS)
    icon_rel = f"media/{key}-icon.png"
    icon.convert("RGBA").save(OUT_DIR / icon_rel, format="PNG", optimize=True)
    return icon_rel, color


def load_previous_donnees() -> dict[str, dict[str, Any]]:
    try:
        deadline = time.monotonic() + 8.0
        raw, _ct, _url = fetch_bytes(LIVE_BASE_URL + "donnees.json", deadline, max_bytes=2 * 1024 * 1024)
        parsed = json.loads(raw.decode("utf-8"))
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass
    return {}


def restore_previous_entry(prev: dict[str, Any]) -> dict[str, str]:
    entry = {
        "titre": str(prev.get("titre", "")),
        "description": str(prev.get("description", "")),
        "image": "",
        "fond": "",
        "icone": "",
        "couleur": str(prev.get("couleur", "")),
    }
    deadline = time.monotonic() + 8.0
    for field in ("image", "fond", "icone"):
        rel = prev.get(field)
        if not isinstance(rel, str) or not rel.startswith("media/"):
            continue
        safe_name = Path(rel).name
        if not safe_name or "/" in safe_name or "\\" in safe_name:
            continue
        try:
            raw, _ct, _url = fetch_bytes(LIVE_BASE_URL + "media/" + safe_name, deadline)
            MEDIA_DIR.mkdir(parents=True, exist_ok=True)
            (MEDIA_DIR / safe_name).write_bytes(raw)
            entry[field] = "media/" + safe_name
        except Exception:
            pass
    return entry


def process_site(url: str, previous_map: dict[str, dict[str, Any]]) -> dict[str, str]:
    deadline = time.monotonic() + SITE_TIMEOUT_SEC
    key = url_hash(url)

    try:
        raw_html, content_type, final_url = fetch_bytes(url, deadline, max_bytes=2 * 1024 * 1024)
        if "html" not in content_type and "xml" not in content_type and not raw_html.lstrip().startswith(b"<"):
            raise ValueError("Not an HTML page")

        # Decode HTML safely
        charset = "utf-8"
        m = re.search(r"charset=([a-zA-Z0-9_-]+)", content_type)
        if m:
            charset = m.group(1)
        try:
            html_text = raw_html.decode(charset, errors="replace")
        except LookupError:
            html_text = raw_html.decode("utf-8", errors="replace")

        parser = MetadataParser()
        parser.feed(html_text)

        titre = clean_text(
            parser.meta.get("og:title") or parser.meta.get("twitter:title") or parser.html_title,
            120,
        )
        description = clean_text(
            parser.meta.get("og:description")
            or parser.meta.get("twitter:description")
            or parser.meta.get("description")
            or "",
            260,
        )

        image_rel = ""
        bg_rel = ""
        icon_rel = ""
        couleur = ""

        # Share image: og:image (or og:image:secure_url), else twitter:image
        img_candidate = (
            parser.meta.get("og:image")
            or parser.meta.get("og:image:secure_url")
            or parser.meta.get("twitter:image")
            or parser.meta.get("twitter:image:src")
            or ""
        )
        if img_candidate:
            img_url = urllib.parse.urljoin(final_url, img_candidate)
            if is_http_url(img_url) and not img_url.lower().split("?")[0].endswith(".svg"):
                try:
                    raw_img, img_ct, _ = fetch_bytes(img_url, deadline)
                    pil_img = open_allowed_image(raw_img, img_ct)
                    if pil_img is not None:
                        image_rel, bg_rel, couleur = save_card_and_bg(pil_img, key)
                except Exception:
                    pass

        # Icon: apple-touch-icon -> icon -> /favicon.ico (only JPEG/PNG/WebP)
        parser.icons.sort(key=lambda x: x[0])
        icon_candidates = [urllib.parse.urljoin(final_url, href) for _, href in parser.icons]
        parsed_final = urllib.parse.urlparse(final_url)
        icon_candidates.append(f"{parsed_final.scheme}://{parsed_final.netloc}/favicon.ico")

        for icon_url in icon_candidates:
            if time.monotonic() >= deadline:
                break
            if not is_http_url(icon_url):
                continue
            try:
                raw_icon, icon_ct, _ = fetch_bytes(icon_url, deadline, max_bytes=2 * 1024 * 1024)
                pil_icon = open_allowed_image(raw_icon, icon_ct)
                if pil_icon is not None:
                    icon_rel, icon_color = save_icon(pil_icon, key)
                    if not couleur:
                        couleur = icon_color
                    break
            except Exception:
                continue

        return {
            "titre": titre,
            "description": description,
            "image": image_rel,
            "fond": bg_rel,
            "icone": icon_rel,
            "couleur": couleur,
        }
    except Exception as exc:
        print(f"[warn] Impossible de récupérer {url}: {exc}")
        if url in previous_map and isinstance(previous_map[url], dict):
            print(f"[info] Reprise des anciennes infos pour {url}")
            return restore_previous_entry(previous_map[url])
        return {
            "titre": "",
            "description": "",
            "image": "",
            "fond": "",
            "icone": "",
            "couleur": "",
        }


def build() -> None:
    if OUT_DIR.exists():
        shutil.rmtree(OUT_DIR)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)

    for static_name in ("index.html", "admin.html", "liens.json", ".nojekyll"):
        src = ROOT / static_name
        if src.exists():
            shutil.copy2(src, OUT_DIR / static_name)

    liens_path = ROOT / "liens.json"
    liens: list[dict[str, Any]] = []
    if liens_path.exists():
        try:
            loaded = json.loads(liens_path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                liens = loaded
        except Exception as exc:
            print(f"[warn] Erreur lecture liens.json: {exc}")

    previous_map = load_previous_donnees()
    donnees: dict[str, dict[str, str]] = {}

    for item in liens:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url", "")).strip()
        if not is_http_url(url) or url in donnees:
            continue
        print(f"[info] Traitement de {url} ...")
        donnees[url] = process_site(url, previous_map)

    (OUT_DIR / "donnees.json").write_text(
        json.dumps(donnees, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"[ok] Site généré dans {OUT_DIR} ({len(donnees)} site(s)).")


if __name__ == "__main__":
    build()
