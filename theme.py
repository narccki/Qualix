"""
Qualix's visual language, in one place. Every embed in views.py pulls from
here — change a color below and it updates everywhere the bot posts, with
no need to touch any embed-building logic.

Design rule this file enforces: emoji are used only where they carry real
information (a rank's tier, a session's current status) — never as plain
decoration on labels or messages. Color does the rest of the work.
"""

import discord

# ── Brand ────────────────────────────────────────────────────────────
BRAND_AUTHOR = "QUALIX"
FOOTER_TEXT = "Qualix"
DIVIDER = "─" * 24

# ── Status, one color + one short label per lifecycle stage ─────────
COLOR_SCHEDULED = 0xF2C641   # amber — waiting on the clock
COLOR_LIVE = 0x57F287        # green — happening right now
COLOR_SUCCESSFUL = 0x5865F2  # blurple — wrapped clean, ranks published
COLOR_TERMINATED = 0xED4245  # red — cut short mid-session
COLOR_CANCELLED = 0x99AAB5   # muted grey — never happened at all

STATUS_BADGE = {
    "scheduled": "🕐 Scheduled",
    "live": "🟢 Live",
    "closed_successful": "✅ Complete",
    "closed_terminated": "⛔ Terminated",
    "cancelled": "🚫 Cancelled",
}

STATUS_COLOR = {
    "scheduled": COLOR_SCHEDULED,
    "live": COLOR_LIVE,
    "closed_successful": COLOR_SUCCESSFUL,
    "closed_terminated": COLOR_TERMINATED,
    "cancelled": COLOR_CANCELLED,
}

# ── Rank-tier color — mirrors the chart's own color coding ──────────
# Keyed by the leading digit of a main rank, e.g. "0HIGH" -> tier "0".
# This is the one emoji used purely for information density: in a list of
# a dozen participants, a colored dot reads faster than re-parsing text.
RANK_TIER_META = {
    "0": {"emoji": "🟡", "color": 0xF4C10F},  # gold tier
    "1": {"emoji": "🔵", "color": 0x3B9DF2},  # blue tier
    "2": {"emoji": "🟢", "color": 0x3FD16D},  # green tier
    "3": {"emoji": "🟣", "color": 0xB15CF2},  # purple tier
}
DEFAULT_TIER_EMOJI = "⚪"


def rank_dot(rank: str | None) -> str:
    """Colored-dot emoji matching a rank's tier; '⚪' for null/unranked."""
    if not rank:
        return DEFAULT_TIER_EMOJI
    return RANK_TIER_META.get(rank[0], {}).get("emoji", DEFAULT_TIER_EMOJI)


def tier_color(rank: str | None, fallback: int) -> int:
    """The tier's own color for use as an embed accent, e.g. right after a
    host assigns a rank — the confirmation card turns that rank's color."""
    if not rank:
        return fallback
    return RANK_TIER_META.get(rank[0], {}).get("color", fallback)


def progress_bar(done: int, total: int, length: int = 12) -> str:
    """A thin block-character progress bar, e.g. '███████▁▁▁▁▁'."""
    if total <= 0:
        return "▁" * length
    filled = round((done / total) * length)
    return "█" * filled + "▁" * (length - filled)


# ── Ephemeral "mini cards" — every popup/confirmation uses one of these
# instead of plain text, so a one-line response still reads as a card with
# a colored accent bar rather than a flat message. ────────────────────
COLOR_NEUTRAL = 0x2B2D31  # matches Discord's own dark embed background
COLOR_ERROR = COLOR_TERMINATED
COLOR_WARN = COLOR_SCHEDULED
COLOR_OK = COLOR_SUCCESSFUL


def mini_embed(text: str, color: int = COLOR_NEUTRAL) -> discord.Embed:
    """A small, accent-colored card for ephemeral replies and picker steps."""
    return discord.Embed(description=text, color=color)


def transition_embed(text: str = "Working…") -> discord.Embed:
    """The brief in-between frame used by animate_transition() in views.py —
    a session that already loads near-instantly still gets one beat of
    motion on actions worth a moment's weight (saving a rank, publishing
    results), without slowing down high-frequency ones like Join."""
    return discord.Embed(description=f"*{text}*", color=COLOR_NEUTRAL)
