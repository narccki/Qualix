import os

try:
    from dotenv import load_dotenv
    load_dotenv()  # no-op in prod on Render; loads .env for local dev
except ImportError:
    pass

# ── Discord IDs / env ────────────────────────────────────────────────
DISCORD_TOKEN = os.environ["DISCORD_TOKEN"]
GUILD_ID = int(os.environ["GUILD_ID"])  # for instant (non-global) slash command sync

# Role IDs allowed to use Update / Close (tryout hosts + higher staff).
# Put every role ID that should count as "tryout host or higher" here.
HOST_ROLE_IDS = {int(x) for x in os.environ.get("HOST_ROLE_IDS", "").split(",") if x.strip()}

DATABASE_URL = os.environ["DATABASE_URL"]

# ── Channel names (the bot resolves these by name inside GUILD_ID) ──
ANNOUNCE_CHANNEL = "tryout-anncs"
PINGS_CHANNEL = "tryout-pings"
RESULTS_CHANNEL = "tryout-results"

# Role to ping in tryout-pings when a session goes live. Leave as None to
# just ping @everyone in that channel instead (simplest default).
PING_ROLE_ID = int(os.environ["PING_ROLE_ID"]) if os.environ.get("PING_ROLE_ID") else None

# ── Ranks ─────────────────────────────────────────────────────────────
# From the TSB rank chart. Ordered STRONGEST FIRST (top of the chart) to
# weakest last (bottom of the chart) — this order drives dropdown display
# order everywhere.
MAIN_RANKS = [
    "0HIGH", "0MID", "0LOW",
    "1HIGH", "1MID", "1LOW",
    "2HIGH", "2MID", "2LOW",
    "3HIGH", "3MID", "3LOW",
]
SUB_TIERS = ["Strong", "Stable", "Weak"]  # strongest sub-tier first

# 12 main ranks x 3 sub-tiers = 36 total — too many for one Discord select
# menu (25-option cap), so the Update flow picks main rank then sub-tier
# in two steps (see views.py: MainRankPickerView -> SubTierPickerView).
assert len(MAIN_RANKS) <= 25, "Too many main ranks for one Select menu."
assert len(SUB_TIERS) <= 25, "Too many sub-tiers for one Select menu."

ALL_RANKS: list[str] = [f"{main} {sub}" for main in MAIN_RANKS for sub in SUB_TIERS]

BRAND_NAME = "Qualix"
BRAND_COLOR = 0x5865F2  # blurple, change if you want a theme

# how often the scheduled-tryout checker + countdown editor runs
SCHEDULER_INTERVAL_SECONDS = 30
