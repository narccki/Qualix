from __future__ import annotations

import asyncio
import discord
from datetime import datetime, timezone

import config
import db
import theme
from timeparse import parse_when


def is_host(member: discord.Member) -> bool:
    if member.guild_permissions.administrator:
        return True
    return any(r.id in config.HOST_ROLE_IDS for r in member.roles)


def fmt_count_label(count: int) -> str:
    """0 -> '1st tryout', 1 -> '2nd tryout', 2 -> '3rd tryout', ..."""
    n = count + 1
    if 10 <= n % 100 <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix} tryout"


async def animate(interaction: discord.Interaction, text: str = "Working…", delay: float = 0.45):
    """One beat of motion before a result lands: edits the current card to
    a neutral 'Working…' frame, waits briefly, then the caller finishes
    with interaction.edit_original_response(...) for the real result.
    Used only on actions worth a moment's weight (saving a rank,
    publishing, terminating) — never on high-frequency ones like Join,
    where any added delay would just feel slow."""
    await interaction.response.edit_message(embed=theme.transition_embed(text), view=None)
    await asyncio.sleep(delay)


# ── Embeds ───────────────────────────────────────────────────────────

def _session_tag(tryout) -> str:
    return f"Tryout Session №{tryout['session_number']:03d}"


def announcement_embed(tryout, host: discord.abc.User, cancel_reason: str | None = None) -> discord.Embed:
    """Posted in tryout-anncs. Reads status straight off the tryout row —
    'live' (hosted now), 'scheduled' (waiting), or 'cancelled'."""
    status = tryout["status"]
    e = discord.Embed(color=theme.STATUS_COLOR.get(status, theme.COLOR_SCHEDULED))
    e.set_author(name=theme.BRAND_AUTHOR)
    e.title = _session_tag(tryout)

    lines = [theme.STATUS_BADGE.get(status, status), theme.DIVIDER]
    if status == "cancelled":
        lines.append("This session was cancelled before it started.")
        if cancel_reason:
            lines.append(f"*{cancel_reason}*")
    elif status == "live":
        lines.append(f"Live now — the dashboard is up in **#{config.PINGS_CHANNEL}**.")
    else:
        ts = int(tryout["scheduled_time"].timestamp())
        lines.append(f"<t:{ts}:F>  ·  <t:{ts}:R>")
    e.description = "\n".join(lines)

    e.add_field(name="Host", value=host.mention, inline=True)
    if status != "cancelled":
        e.add_field(name="Private server", value="*revealed once live*", inline=True)

    e.set_thumbnail(url=host.display_avatar.url)
    e.set_footer(text=theme.FOOTER_TEXT)
    e.timestamp = datetime.now(timezone.utc)
    return e


def dashboard_embed(tryout, participants: list, guild: discord.Guild) -> discord.Embed:
    status = tryout["status"]
    e = discord.Embed(color=theme.STATUS_COLOR.get(status, theme.COLOR_SCHEDULED))
    e.set_author(name=theme.BRAND_AUTHOR)
    e.title = _session_tag(tryout)
    e.description = f"{theme.STATUS_BADGE.get(status, status)}\n{theme.DIVIDER}"

    host = guild.get_member(tryout["host_id"])
    e.add_field(name="Host", value=host.mention if host else f"<@{tryout['host_id']}>", inline=True)
    if tryout["private_server_link"] and status == "live":
        e.add_field(name="Private server", value=tryout["private_server_link"], inline=True)

    if participants:
        lines = []
        for p in participants:
            dot = theme.rank_dot(p["assigned_rank"] or p["previous_rank"])
            ordinal = fmt_count_label(p["previous_count"])
            rank_part = f" — **{p['assigned_rank']}**" if p["assigned_rank"] else " — *pending*"
            lines.append(f"{dot} <@{p['user_id']}>  ·  {ordinal}{rank_part}")
        e.add_field(name=f"Participants ({len(participants)})", value="\n".join(lines)[:1024], inline=False)
    else:
        e.add_field(name="Participants (0)", value="*Nobody has joined yet.*", inline=False)

    if host:
        e.set_thumbnail(url=host.display_avatar.url)
    e.set_footer(text=theme.FOOTER_TEXT)
    e.timestamp = datetime.now(timezone.utc)
    return e


def results_embed_successful(tryout, participants: list, closer: discord.abc.User, comment: str | None) -> discord.Embed:
    e = discord.Embed(color=theme.COLOR_SUCCESSFUL)
    e.set_author(name=theme.BRAND_AUTHOR)
    e.title = f"{_session_tag(tryout)} — Results"
    e.description = f"{theme.STATUS_BADGE['closed_successful']}\n{theme.DIVIDER}"

    ranked = [p for p in participants if p["assigned_rank"]]
    if ranked:
        lines = [
            f"{theme.rank_dot(p['assigned_rank'])} <@{p['user_id']}> — *{p['previous_rank'] or 'null'}* → **{p['assigned_rank']}**"
            for p in ranked
        ]
        e.add_field(name="Ranks assigned", value="\n".join(lines)[:1024], inline=False)
    unranked = [p for p in participants if not p["assigned_rank"]]
    if unranked:
        e.add_field(
            name="Not ranked this session",
            value=", ".join(f"<@{p['user_id']}>" for p in unranked)[:1024],
            inline=False,
        )
    e.add_field(name="Closed by", value=closer.mention, inline=True)
    if comment:
        e.add_field(name="Comment", value=comment, inline=False)
    e.set_footer(text=theme.FOOTER_TEXT)
    e.timestamp = datetime.now(timezone.utc)
    return e


def results_embed_terminated(tryout, closer: discord.abc.User, comment: str | None) -> discord.Embed:
    e = discord.Embed(color=theme.COLOR_TERMINATED)
    e.set_author(name=theme.BRAND_AUTHOR)
    e.title = f"{_session_tag(tryout)} — Terminated"
    e.description = f"{theme.STATUS_BADGE['closed_terminated']}\n{theme.DIVIDER}\nTerminated by {closer.mention}."
    if comment:
        e.add_field(name="Comment", value=comment, inline=False)
    e.set_footer(text=theme.FOOTER_TEXT)
    e.timestamp = datetime.now(timezone.utc)
    return e


# ── Modal: /host-tryout ─────────────────────────────────────────────

class HostTryoutModal(discord.ui.Modal, title="Host a Tryout"):
    when = discord.ui.TextInput(
        label="When? (now / in 30m / HH:MM / date)",
        placeholder="now",
        required=True,
        max_length=40,
    )
    link = discord.ui.TextInput(
        label="Private server link (optional, can add later)",
        required=False,
        max_length=200,
    )

    def __init__(self, bot):
        super().__init__()
        self.bot = bot

    async def on_submit(self, interaction: discord.Interaction):
        is_now, when_dt, error = parse_when(str(self.when.value))
        if error:
            await interaction.response.send_message(embed=theme.mini_embed(error, theme.COLOR_ERROR), ephemeral=True)
            return

        link_value = str(self.link.value).strip() or None
        tryout = await db.create_tryout(
            host_id=interaction.user.id,
            scheduled_time=None if is_now else when_dt,
            link=link_value,
        )

        anncs_channel = discord.utils.get(interaction.guild.text_channels, name=config.ANNOUNCE_CHANNEL)
        embed = announcement_embed(tryout, interaction.user)
        async with anncs_channel.typing():
            if is_now:
                anncs_msg = await anncs_channel.send(content=interaction.user.mention, embed=embed)
            else:
                anncs_msg = await anncs_channel.send(
                    content=interaction.user.mention, embed=embed,
                    view=AnnouncementView(self.bot, tryout["id"]),
                )
        await db.set_tryout_message_ids(tryout["id"], anncs=anncs_msg.id)

        status = "live" if is_now else "scheduled"
        confirm = theme.mini_embed(
            f"{theme.STATUS_BADGE[status]}\n{theme.DIVIDER}\n"
            f"**{_session_tag(tryout)}** {'is going live right now' if is_now else 'is on the books'} "
            f"— announced in {anncs_channel.mention}.",
            theme.STATUS_COLOR[status],
        )
        await interaction.response.send_message(embed=confirm, ephemeral=True)

        if is_now:
            await self.bot.start_live_tryout(tryout["id"], interaction.guild)


# ── Announcement view: Cancel (only while still scheduled) ──────────

class AnnouncementView(discord.ui.View):
    """Lives on the tryout-anncs message. custom_id: qualix:anncs:<id>:cancel"""

    def __init__(self, bot, tryout_id: int, disabled: bool = False):
        super().__init__(timeout=None)
        self.bot = bot
        self.tryout_id = tryout_id

        btn = discord.ui.Button(
            label="Cancel Tryout", style=discord.ButtonStyle.danger,
            custom_id=f"qualix:anncs:{tryout_id}:cancel", disabled=disabled,
        )
        btn.callback = self.on_cancel
        self.add_item(btn)

    async def on_cancel(self, interaction: discord.Interaction):
        if not is_host(interaction.user):
            await interaction.response.send_message(
                embed=theme.mini_embed("Only the tryout host or higher roles can cancel this.", theme.COLOR_ERROR),
                ephemeral=True,
            )
            return
        tryout = await db.get_tryout(self.tryout_id)
        if tryout["status"] != "scheduled":
            await interaction.response.send_message(
                embed=theme.mini_embed(
                    "This session already went live or ended — cancel only works before it starts.\n"
                    "Use **Close** on its live dashboard instead.",
                    theme.COLOR_WARN,
                ),
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(CancelReasonModal(self.bot, self.tryout_id))


class CancelReasonModal(discord.ui.Modal, title="Cancel Tryout"):
    reason = discord.ui.TextInput(
        label="Reason (optional)", style=discord.TextStyle.paragraph, required=False, max_length=300,
    )

    def __init__(self, bot, tryout_id: int):
        super().__init__()
        self.bot = bot
        self.tryout_id = tryout_id

    async def on_submit(self, interaction: discord.Interaction):
        cancelled = await db.cancel_tryout(self.tryout_id, interaction.user.id, str(self.reason.value).strip() or None)
        if not cancelled:
            await interaction.response.send_message(
                embed=theme.mini_embed(
                    "Too late — this session already went live while that form was open.", theme.COLOR_WARN
                ),
                ephemeral=True,
            )
            return

        tryout = await db.get_tryout(self.tryout_id)
        host = interaction.guild.get_member(tryout["host_id"]) or interaction.user
        embed = announcement_embed(tryout, host, cancel_reason=tryout["end_comment"])
        view = AnnouncementView(self.bot, self.tryout_id, disabled=True)

        anncs_channel = discord.utils.get(interaction.guild.text_channels, name=config.ANNOUNCE_CHANNEL)
        if tryout["anncs_message_id"]:
            try:
                msg = await anncs_channel.fetch_message(tryout["anncs_message_id"])
                await msg.edit(embed=embed, view=view)
            except discord.NotFound:
                pass

        await interaction.response.send_message(
            embed=theme.mini_embed(
                "**Tryout cancelled.**\nNo results will be posted, and nobody gets pinged.", theme.COLOR_CANCELLED
            ),
            ephemeral=True,
        )


# ── Persistent dashboard view (Join / Update / Close) ───────────────

class DashboardView(discord.ui.View):
    """custom_id format: qualix:dash:<tryout_id>:<action>"""

    def __init__(self, bot, tryout_id: int, closed: bool = False):
        super().__init__(timeout=None)
        self.bot = bot
        self.tryout_id = tryout_id

        join_btn = discord.ui.Button(
            label="Join", style=discord.ButtonStyle.success,
            custom_id=f"qualix:dash:{tryout_id}:join", disabled=closed,
        )
        join_btn.callback = self.on_join
        self.add_item(join_btn)

        update_btn = discord.ui.Button(
            label="Update", style=discord.ButtonStyle.primary,
            custom_id=f"qualix:dash:{tryout_id}:update", disabled=closed,
        )
        update_btn.callback = self.on_update
        self.add_item(update_btn)

        close_btn = discord.ui.Button(
            label="Close", style=discord.ButtonStyle.danger,
            custom_id=f"qualix:dash:{tryout_id}:close", disabled=closed,
        )
        close_btn.callback = self.on_close
        self.add_item(close_btn)

    async def _refresh_dashboard(self, interaction: discord.Interaction):
        tryout = await db.get_tryout(self.tryout_id)
        participants = await db.get_participants(self.tryout_id)
        embed = dashboard_embed(tryout, participants, interaction.guild)
        await interaction.message.edit(embed=embed, view=self)

    async def on_join(self, interaction: discord.Interaction):
        # Deliberately instant — no transition animation. This is the
        # highest-frequency action on the whole bot; any added delay here
        # would be felt by every participant, every session.
        tryout = await db.get_tryout(self.tryout_id)
        if tryout["status"] != "live":
            await interaction.response.send_message(
                embed=theme.mini_embed("This session isn't live anymore.", theme.COLOR_WARN), ephemeral=True
            )
            return
        added = await db.add_participant(self.tryout_id, interaction.user.id)
        if not added:
            await interaction.response.send_message(
                embed=theme.mini_embed("You're already on the list for this session.", theme.COLOR_WARN),
                ephemeral=True,
            )
            return
        await interaction.response.defer()
        await self._refresh_dashboard(interaction)

    async def on_update(self, interaction: discord.Interaction):
        if not is_host(interaction.user):
            await interaction.response.send_message(
                embed=theme.mini_embed("Only tryout hosts or higher can update ranks.", theme.COLOR_ERROR),
                ephemeral=True,
            )
            return
        tryout = await db.get_tryout(self.tryout_id)
        participants = await db.get_participants(self.tryout_id)
        if not participants:
            await interaction.response.send_message(
                embed=theme.mini_embed("Nobody has joined this session yet.", theme.COLOR_NEUTRAL), ephemeral=True
            )
            return
        view = ParticipantPickerView(self.bot, self.tryout_id, participants, purpose="update", guild=interaction.guild)
        await interaction.response.send_message(
            embed=theme.mini_embed(f"**Update a rank**\n{theme.DIVIDER}\nPick who you're ranking:", theme.COLOR_NEUTRAL),
            view=view, ephemeral=True,
        )

    async def on_close(self, interaction: discord.Interaction):
        if not is_host(interaction.user):
            await interaction.response.send_message(
                embed=theme.mini_embed("Only tryout hosts or higher can close a session.", theme.COLOR_ERROR),
                ephemeral=True,
            )
            return
        tryout = await db.get_tryout(self.tryout_id)
        if tryout["status"] != "live":
            await interaction.response.send_message(
                embed=theme.mini_embed("This session is already closed.", theme.COLOR_WARN), ephemeral=True
            )
            return
        await interaction.response.send_message(
            embed=theme.mini_embed(f"**How did this session end?**\n{theme.DIVIDER}", theme.COLOR_NEUTRAL),
            view=CloseChoiceView(self.bot, self.tryout_id), ephemeral=True,
        )


# ── Update flow: pick participant -> pick rank ──────────────────────

class ParticipantPickerView(discord.ui.View):
    def __init__(self, bot, tryout_id: int, participants: list, purpose: str, guild: discord.Guild | None = None):
        super().__init__(timeout=180)
        self.bot = bot
        self.tryout_id = tryout_id
        self.purpose = purpose  # "update" or "review" (pre-publish edit)

        options = []
        for p in participants[:25]:
            member = guild.get_member(p["user_id"]) if guild else None
            label = member.display_name if member else f"User {p['user_id']}"
            dot = theme.rank_dot(p["assigned_rank"] or p["previous_rank"])
            desc = f"Prev: {p['previous_rank'] or 'null'} · {fmt_count_label(p['previous_count'])}"
            if p["assigned_rank"]:
                desc = f"Set: {p['assigned_rank']} · " + desc
            options.append(discord.SelectOption(
                label=label[:100], description=desc[:100], value=str(p["user_id"]), emoji=dot,
            ))

        select = discord.ui.Select(placeholder="Select a participant…", options=options)
        select.callback = self.on_pick
        self.add_item(select)

    async def on_pick(self, interaction: discord.Interaction):
        user_id = int(interaction.data["values"][0])
        count, current_rank = await db.get_live_count_and_rank(user_id)
        view = MainRankPickerView(self.bot, self.tryout_id, user_id, self.purpose)
        member = interaction.guild.get_member(user_id)
        name = member.mention if member else f"<@{user_id}>"
        dot = theme.rank_dot(current_rank)
        embed = theme.mini_embed(
            f"**{name}**\n{theme.DIVIDER}\n"
            f"Previous rank: {dot} **{current_rank or 'null'}**  ·  tryouts so far: **{count}**\n\n"
            "Pick the **main rank**:",
            theme.COLOR_NEUTRAL,
        )
        await interaction.response.edit_message(embed=embed, view=view)


class MainRankPickerView(discord.ui.View):
    """Step 1 of 2: pick 0HIGH..3LOW. 12 options comfortably fits one select."""

    def __init__(self, bot, tryout_id: int, user_id: int, purpose: str):
        super().__init__(timeout=180)
        self.bot = bot
        self.tryout_id = tryout_id
        self.user_id = user_id
        self.purpose = purpose

        options = [discord.SelectOption(label=r, emoji=theme.rank_dot(r)) for r in config.MAIN_RANKS]
        select = discord.ui.Select(placeholder="Select main rank…", options=options)
        select.callback = self.on_pick
        self.add_item(select)

    async def on_pick(self, interaction: discord.Interaction):
        main_rank = interaction.data["values"][0]
        view = SubTierPickerView(self.bot, self.tryout_id, self.user_id, main_rank)
        dot = theme.rank_dot(main_rank)
        embed = theme.mini_embed(
            f"{dot} Main rank: **{main_rank}**\n{theme.DIVIDER}\nPick the **sub-tier**:",
            theme.tier_color(main_rank, theme.COLOR_NEUTRAL),
        )
        await interaction.response.edit_message(embed=embed, view=view)


class SubTierPickerView(discord.ui.View):
    """Step 2 of 2: Weak / Stable / Strong within the chosen main rank."""

    def __init__(self, bot, tryout_id: int, user_id: int, main_rank: str):
        super().__init__(timeout=180)
        self.bot = bot
        self.tryout_id = tryout_id
        self.user_id = user_id
        self.main_rank = main_rank

        options = [discord.SelectOption(label=s) for s in config.SUB_TIERS]
        select = discord.ui.Select(placeholder="Select sub-tier…", options=options)
        select.callback = self.on_pick
        self.add_item(select)

    async def on_pick(self, interaction: discord.Interaction):
        sub_tier = interaction.data["values"][0]
        rank = f"{self.main_rank} {sub_tier}"
        await animate(interaction, "Saving rank…")
        await db.set_participant_rank(self.tryout_id, self.user_id, rank)
        dot = theme.rank_dot(rank)
        embed = theme.mini_embed(
            f"**Saved**\n{theme.DIVIDER}\n{dot} <@{self.user_id}> → **{rank}**\n"
            "*Not published yet — hit Close when the session wraps.*",
            theme.tier_color(rank, theme.COLOR_OK),
        )
        await interaction.edit_original_response(embed=embed, view=None)
        await self.bot.refresh_dashboard_message(self.tryout_id, interaction.guild)


# ── Close flow ────────────────────────────────────────────────────────

class CloseChoiceView(discord.ui.View):
    def __init__(self, bot, tryout_id: int):
        super().__init__(timeout=180)
        self.bot = bot
        self.tryout_id = tryout_id

    @discord.ui.button(label="Session Successful", style=discord.ButtonStyle.success)
    async def successful(self, interaction: discord.Interaction, button: discord.ui.Button):
        participants = await db.get_participants(self.tryout_id)
        view = SuccessfulReviewView(self.bot, self.tryout_id, participants)
        ranked_n = len([p for p in participants if p["assigned_rank"]])
        bar = theme.progress_bar(ranked_n, len(participants) or 1)
        embed = theme.mini_embed(
            f"**Final review**\n{theme.DIVIDER}\n"
            f"`{bar}`  **{ranked_n}/{len(participants)}** ranked\n\n"
            "Edit anyone if needed, then confirm to publish.",
            theme.COLOR_OK,
        )
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="Session Terminated", style=discord.ButtonStyle.danger)
    async def terminated(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(TerminateCommentModal(self.bot, self.tryout_id))


class SuccessfulReviewView(discord.ui.View):
    def __init__(self, bot, tryout_id: int, participants: list):
        super().__init__(timeout=300)
        self.bot = bot
        self.tryout_id = tryout_id
        self.participants = participants

    @discord.ui.button(label="Edit a rank", style=discord.ButtonStyle.secondary)
    async def edit(self, interaction: discord.Interaction, button: discord.ui.Button):
        participants = await db.get_participants(self.tryout_id)
        view = ParticipantPickerView(self.bot, self.tryout_id, participants, purpose="review", guild=interaction.guild)
        embed = theme.mini_embed("Pick a participant to edit:", theme.COLOR_NEUTRAL)
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="Confirm & Publish", style=discord.ButtonStyle.success)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(PublishCommentModal(self.bot, self.tryout_id))


class TerminateCommentModal(discord.ui.Modal, title="Terminate Session"):
    comment = discord.ui.TextInput(
        label="Comment (optional)", style=discord.TextStyle.paragraph, required=False, max_length=500,
    )

    def __init__(self, bot, tryout_id: int):
        super().__init__()
        self.bot = bot
        self.tryout_id = tryout_id

    async def on_submit(self, interaction: discord.Interaction):
        comment = str(self.comment.value).strip() or None
        await animate(interaction, "Closing session…")
        await db.close_tryout_terminated(self.tryout_id, interaction.user.id, comment)
        tryout = await db.get_tryout(self.tryout_id)

        results_channel = discord.utils.get(interaction.guild.text_channels, name=config.RESULTS_CHANNEL)
        async with results_channel.typing():
            await results_channel.send(embed=results_embed_terminated(tryout, interaction.user, comment))

        await self.bot.finalize_dashboard_message(self.tryout_id, interaction.guild)
        embed = theme.mini_embed(
            f"{theme.STATUS_BADGE['closed_terminated']}\n{theme.DIVIDER}\nPosted to results.",
            theme.COLOR_TERMINATED,
        )
        await interaction.edit_original_response(embed=embed, view=None)


class PublishCommentModal(discord.ui.Modal, title="Publish Results"):
    comment = discord.ui.TextInput(
        label="Comment (optional)", style=discord.TextStyle.paragraph, required=False, max_length=500,
    )

    def __init__(self, bot, tryout_id: int):
        super().__init__()
        self.bot = bot
        self.tryout_id = tryout_id

    async def on_submit(self, interaction: discord.Interaction):
        comment = str(self.comment.value).strip() or None
        await animate(interaction, "Publishing results…")
        await db.close_tryout_successful(self.tryout_id, interaction.user.id, comment)
        tryout = await db.get_tryout(self.tryout_id)
        participants = await db.get_participants(self.tryout_id)

        results_channel = discord.utils.get(interaction.guild.text_channels, name=config.RESULTS_CHANNEL)
        async with results_channel.typing():
            await results_channel.send(embed=results_embed_successful(tryout, participants, interaction.user, comment))

        await self.bot.finalize_dashboard_message(self.tryout_id, interaction.guild)
        embed = theme.mini_embed(
            f"{theme.STATUS_BADGE['closed_successful']}\n{theme.DIVIDER}\nResults are live in the results channel.",
            theme.COLOR_SUCCESSFUL,
        )
        await interaction.edit_original_response(embed=embed, view=None)
