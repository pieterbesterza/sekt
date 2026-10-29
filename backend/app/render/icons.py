"""Icons in on-screen text: Material Icons (Apache-2.0, assets/fonts) drawn as glyphs by libass.

In a text, `:name:` is an icon (":phone: Call now"). Emoji people type become the matching icon, because libass
can't draw colour emoji (they'd come out as empty boxes); emoji without a match are dropped.
"""
from __future__ import annotations

import difflib
import functools
import json
import re
from pathlib import Path

FONTS_DIR = Path(__file__).resolve().parents[3] / "assets" / "fonts"
ICON_FONT = "SEKT Icons"  # Material Icons moved down to sit on the text (scripts/font_metrics.py)
TOKEN = re.compile(r":([a-z0-9_]{2,40}):")

EMOJI = {
    "📞": "phone", "☎": "phone", "📱": "smartphone", "✅": "check_circle", "✔": "check", "☑": "check_box",
    "❌": "cancel", "⭐": "star", "🌟": "star", "🔥": "local_fire_department", "⚡": "bolt", "💡": "lightbulb",
    "➡": "arrow_forward", "👉": "arrow_forward", "⬇": "arrow_downward", "👇": "arrow_downward", "⬆": "arrow_upward",
    "👆": "arrow_upward", "⬅": "arrow_back", "💰": "payments", "💵": "payments", "💸": "payments", "💳": "credit_card",
    "🏷": "sell", "📍": "place", "🗺": "map", "⏰": "schedule", "🕒": "schedule", "⌛": "hourglass_empty",
    "📅": "event", "🗓": "event", "❤": "favorite", "💖": "favorite", "👍": "thumb_up", "👎": "thumb_down",
    "🏠": "home", "🏡": "home", "🔨": "build", "🔧": "build", "🛠": "handyman", "🚚": "local_shipping",
    "📦": "inventory_2", "🛒": "shopping_cart", "🛍": "shopping_bag", "📧": "email", "✉": "email", "💬": "chat",
    "🎉": "celebration", "🎁": "redeem", "🏆": "emoji_events", "📸": "photo_camera", "🎥": "videocam",
    "🎵": "music_note", "🎶": "music_note", "🔒": "lock", "🔑": "key", "🌍": "public", "🌐": "language",
    "⏱": "timer", "📈": "trending_up", "📉": "trending_down", "💯": "verified", "👀": "visibility", "🔔": "notifications",
    "🍕": "local_pizza", "☕": "local_cafe", "🍔": "lunch_dining", "🍽": "restaurant", "🏋": "fitness_center",
    "💪": "fitness_center", "✈": "flight", "🚗": "directions_car", "🛏": "bed", "🧹": "cleaning_services",
    "🎨": "palette", "📚": "menu_book", "🎓": "school", "⚠": "warning", "❗": "priority_high", "❓": "help",
    "♻": "recycling", "🌱": "eco", "☀": "light_mode", "🌙": "dark_mode", "👤": "person", "👥": "group",
}
_EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF☀-➿⬀-⯿⌀-⏿️‍\U0001F1E6-\U0001F1FF]")


@functools.cache
def icons() -> dict[str, int]:
    try:
        return json.loads((FONTS_DIR / "icons.json").read_text())
    except (OSError, ValueError):
        return {}


def glyph(name: str) -> str | None:
    cp = icons().get(name)
    return chr(cp) if cp else None


def emoji_to_tokens(text: str) -> str:
    """'📞 Call now' -> ':phone: Call now'; emoji without an icon are removed."""
    for e, name in EMOJI.items():
        if e in text and name in icons():
            text = text.replace(e, f" :{name}: ")
    return re.sub(r"\s{2,}", " ", _EMOJI_RE.sub("", text)).strip()


def unknown(text: str) -> list[str]:
    """Icon names in `text` that the icon font doesn't have."""
    return [n for n in TOKEN.findall(text) if n not in icons()]


def suggest(name: str) -> list[str]:
    return difflib.get_close_matches(name, list(icons()), n=3, cutoff=0.6)


def check(text: str) -> None:
    """Raise ValueError naming an unknown icon and its closest real names."""
    for n in unknown(text):
        close = suggest(n)
        raise ValueError(f"there is no icon :{n}:" + (f" (did you mean {', '.join(close)}?)" if close else ""))
