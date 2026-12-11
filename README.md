# Qualix — TSB Tryout Bot

Discord bot for Big Clans tryout management: hosting, scheduling, a live
dashboard with join/update/close, and results publishing.

## 1. Discord setup

1. Create an application at https://discord.com/developers/applications →
   add a Bot → copy the **token** → that's `DISCORD_TOKEN`.
2. Under **Bot → Privileged Gateway Intents**, enable **Server Members
   Intent**. The bot needs it to resolve display names and check roles.
3. Invite the bot with these permissions: `Send Messages`, `Embed Links`,
   `Use Application Commands`, `Mention Everyone` (needed for the
   `tryout-pings` ping — or skip this and set `PING_ROLE_ID` to a
   mentionable role instead).
4. Create three text channels in your server, named **exactly**:
   - `tryout-anncs`
   - `tryout-pings`
   - `tryout-results`
5. Get your server ID (`GUILD_ID`) and the role ID(s) for tryout hosts /
   staff (`HOST_ROLE_IDS`) — enable Developer Mode in Discord settings,
   right-click → Copy ID.

## 2. Rank list

Open `config.py` and edit `MAIN_RANKS`. The picture you meant to attach
didn't come through on my end, so it's currently a placeholder:

```python
MAIN_RANKS = ["Bronze", "Silver", "Gold", "Platinum", "Diamond", "Grandmaster"]
```

Each entry automatically gets Weak / Stable / Strong sub-tiers, so 6 main
ranks → 18 selectable ranks in the Update dropdown. Discord caps a single
select menu at 25 options, so keep `len(MAIN_RANKS) * 3 ≤ 25` (8 main
ranks max) — the bot will refuse to start if you go over, rather than
silently truncate your list.

## 3. Database (Postgres on Render)

`render.yaml` provisions a free Postgres instance automatically — you
don't need to run any SQL by hand, `db.py` creates its tables on first
boot. If you'd rather use an existing Postgres (e.g. Neon, Supabase,
ElephantSQL), just set `DATABASE_URL` yourself and skip the `databases:`
block in `render.yaml`.

## 4. Deploy to Render

**Easiest path — Blueprint:**
1. Push this folder to a GitHub repo.
2. Render dashboard → **New → Blueprint** → point it at the repo. It
   reads `render.yaml` and creates the web service + database together.
3. Fill in `DISCORD_TOKEN`, `GUILD_ID`, `HOST_ROLE_IDS`, `PING_ROLE_ID`
   in the service's **Environment** tab (these are marked `sync: false`
   so Render prompts you for them instead of committing secrets to git).
4. Deploy. Watch the logs for `Slash commands synced to guild ...`.

**Manual path:** New → Web Service → connect repo → Render auto-detects
`Procfile`. Add a Postgres instance separately and paste its connection
string into `DATABASE_URL`.

## 5. Keep it awake (cron ping)

Render's free web services sleep after ~15 minutes idle, which would kill
the bot's gateway connection. `keepalive.py` runs a tiny HTTP server
alongside the bot so something can ping it:

1. Grab your service's public URL from the Render dashboard
   (`https://qualix-bot.onrender.com`).
2. Use a free scheduler like https://cron-job.org or Render's own Cron
   Jobs (paid tier) to `GET https://qualix-bot.onrender.com/health`
   every 5–10 minutes.

If you upgrade off the free tier later, this step becomes unnecessary —
leave the server in place, it's harmless either way.

## 6. How the flow works

- **`/host-tryout`** (host/staff only) — modal asks *when* (`now`, `in
  30m`, `in 2h`, `HH:MM` UTC, or `YYYY-MM-DD HH:MM` UTC) and an optional
  private server link. Posts the countdown announcement in
  `tryout-anncs` immediately; the link is **not** shown there.
- When the time hits (checked every 30s) or immediately if `now` was
  used: the bot pings `tryout-pings` and posts the **live dashboard**
  (session number, host, private link, participant list) with **Join /
  Update / Close** buttons.
- **Join** — anyone can click it. Adds them once (double-clicks are
  rejected) and shows which numbered tryout this is for them, computed
  live from their history.
- **Update** (host/staff only) — select a participant from a dropdown →
  select their rank from a dropdown (previous rank + prior tryout count
  shown live, pulled fresh from the database every time). Saved
  immediately but **not published** — the dashboard shows the pending
  rank next to their name so the host can track progress mid-session.
- **Close** (host/staff only) — choose:
  - **Session Terminated** → optional comment → posts a terminated
    notice to `tryout-results`, no ranks are touched.
  - **Session Successful** → review/edit any rank one more time →
    optional comment → publishes a before/after rank summary to
    `tryout-results` and permanently updates each ranked player's
    profile (rank + lifetime tryout count).
- Either way, the dashboard message is redrawn with all three buttons
  disabled so nobody can Join a session that's already over.

## 7. Updating the server link later

`/update-server-link session_number:<n> link:<url>` lets a host attach
or change the private server link after the fact (e.g. if the server
crashes mid-session and they spin up a new one) — it updates the live
dashboard in place.

## 8. Files

| File | Purpose |
|---|---|
| `bot.py` | Bot class, slash commands, scheduler loop, dashboard lifecycle |
| `views.py` | Embeds, buttons, selects, modals — the whole UI |
| `db.py` | Postgres schema + all queries (asyncpg) |
| `timeparse.py` | Parses the free-text "when" field |
| `config.py` | Channel names, ranks, env var loading |
| `keepalive.py` | aiohttp health server + process entrypoint |

## 9. Local testing

```bash
pip install -r requirements.txt
cp .env.example .env   # fill in values, including a local DATABASE_URL
python keepalive.py
```
