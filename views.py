from __future__ import annotations

import discord
from datetime import datetime, timezone

import config
import db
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


# ── Embeds ───────────────────────────────────────────────────────────

def announcement_embed(tryout, host: discord.abc.User, is_now: bool) -> discord.Embed:
    e = discord.Embed(
        title=f"📋 Tryout Session #{tryout['session_number']} Scheduled",
        color=config.BRAND_COLOR,
    )
    e.add_field(name="Host", value=host.mention, inline=True)
    if is_now:
        e.add_field(name="Starting", value="**Right now**", inline=True)
        e.description = f"The host is starting this tryout immediately — check #{config.PINGS_CHANNEL} shortly."
    else:
        ts = int(tryout["scheduled_time"].timestamp())
        e.add_field(name="Starts", value=f"<t:{ts}:F>\n<t:{ts}:R>", inline=True)
    e.add_field(
        name="Private server link",
        value="Will be revealed once the session goes live.",
        inline=False,
    )
    e.set_footer(text=config.BRAND_NAME)
    return e


def dashboard_embed(tryout, participants: list, guild: discord.Guild) -> discord.Embed:
    status = tryout["status"]
    status_label = {
        "live": "🟢 LIVE",
        "closed_successful": "✅ ENDED — results published",
        "closed_terminated": "⛔ ENDED — terminated",
    }.get(status, status)

    e = discord.Embed(
        title=f"Tryout Session #{tryout['session_number']}",
        description=f"**Status:** {status_label}",
        color=config.BRAND_COLOR if status == "live" else discord.Color.dark_grey(),
    )
    host = guild.get_member(tryout["host_id"])
    e.add_field(name="Host", value=host.mention if host else f"<@{tryout['host_id']}>", inline=True)

    if tryout["private_server_link"] and status == "live":
        e.add_field(name="Private server", value=tryout["private_server_link"], inline=True)

    if participants:
        lines = []
        for p in participants:
            tag = f"<@{p['user_id']}>"
            ordinal = fmt_count_label(p["previous_count"])
            assigned = f" — **{p['assigned_rank']}**" if p["assigned_rank"] else ""
            lines.append(f"• {tag} ({ordinal}){assigned}")
        e.add_field(name=f"Participants ({len(participants)})", value="\n".join(lines)[:1024], inline=False)
    else:
        e.add_field(name="Participants (0)", value="Nobody has joined yet.", inline=False)

    e.set_footer(text=config.BRAND_NAME)
    return e


def results_embed_successful(tryout, participants: list, closer: discord.abc.User, comment: str | None) -> discord.Embed:
    e = discord.Embed(
        title=f"✅ Tryout Session #{tryout['session_number']} — Results",
        color=discord.Color.green(),
    )
    ranked = [p for p in participants if p["assigned_rank"]]
    if ranked:
        lines = [
            f"<@{p['user_id']}> — *{p['previous_rank'] or 'null'}* → **{p['assigned_rank']}**"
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
    e.set_footer(text=config.BRAND_NAME)
    return e


def results_embed_terminated(tryout, closer: discord.abc.User, comment: str | None) -> discord.Embed:
    e = discord.Embed(
        title=f"⛔ Tryout Session #{tryout['session_number']} — Terminated",
        description=f"Session terminated by {closer.mention}.",
        color=discord.Color.red(),
    )
    if comment:
        e.add_field(name="Comment", value=comment, inline=False)
    e.set_footer(text=config.BRAND_NAME)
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
            await interaction.response.send_message(f"❌ {error}", ephemeral=True)
            return

        link_value = str(self.link.value).strip() or None
        tryout = await db.create_tryout(
            host_id=interaction.user.id,
            scheduled_time=None if is_now else when_dt,
            link=link_value,
        )

        anncs_channel = discord.utils.get(interaction.guild.text_channels, name=config.ANNOUNCE_CHANNEL)
        embed = announcement_embed(tryout, interaction.user, is_now)
        anncs_msg = await anncs_channel.send(content=interaction.user.mention, embed=embed)
        await db.set_tryout_message_ids(tryout["id"], anncs=anncs_msg.id)

        await interaction.response.send_message(
            f"✅ Tryout **#{tryout['session_number']}** {'is starting now' if is_now else 'scheduled'} "
            f"— announced in {anncs_channel.mention}.",
            ephemeral=True,
        )

        if is_now:
            await self.bot.start_live_tryout(tryout["id"], interaction.guild)


# ── Persistent dashboard view (Join / Update / Close) ───────────────

class DashboardView(discord.ui.View):
    """custom_id format: qualix:dash:<tryout_id>:<action>"""

    def __init__(self, bot, tryout_id: int, closed: bool = False):
        super().__init__(timeout=None)
        self.bot = bot
        self.tryout_id = tryout_id

        join_btn = discord.ui.Button(
            label="Join", style=discord.ButtonStyle.success, emoji="✅",
            custom_id=f"qualix:dash:{tryout_id}:join", disabled=closed,
        )
        join_btn.callback = self.on_join
        self.add_item(join_btn)

        update_btn = discord.ui.Button(
            label="Update", style=discord.ButtonStyle.primary, emoji="📝",
            custom_id=f"qualix:dash:{tryout_id}:update", disabled=closed,
        )
        update_btn.callback = self.on_update
        self.add_item(update_btn)

        close_btn = discord.ui.Button(
            label="Close", style=discord.ButtonStyle.danger, emoji="🔒",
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
        tryout = await db.get_tryout(self.tryout_id)
        if tryout["status"] != "live":
            await interaction.response.send_message("This session isn't live anymore.", ephemeral=True)
            return
        added = await db.add_participant(self.tryout_id, interaction.user.id)
        if not added:
            await interaction.response.send_message("You're already on the list for this session.", ephemeral=True)
            return
        await interaction.response.defer()
        await self._refresh_dashboard(interaction)

    async def on_update(self, interaction: discord.Interaction):
        if not is_host(interaction.user):
            await interaction.response.send_message("Only tryout hosts or higher can update ranks.", ephemeral=True)
            return
        tryout = await db.get_tryout(self.tryout_id)
        participants = await db.get_participants(self.tryout_id)
        if not participants:
            await interaction.response.send_message("Nobody has joined this session yet.", ephemeral=True)
            return
        view = ParticipantPickerView(self.bot, self.tryout_id, participants, purpose="update", guild=interaction.guild)
        await interaction.response.send_message(
            "Pick a participant to assign/update their rank for this session:",
            view=view, ephemeral=True,
        )

    async def on_close(self, interaction: discord.Interaction):
        if not is_host(interaction.user):
            await interaction.response.send_message("Only tryout hosts or higher can close a session.", ephemeral=True)
            return
        tryout = await db.get_tryout(self.tryout_id)
        if tryout["status"] != "live":
            await interaction.response.send_message("This session is already closed.", ephemeral=True)
            return
        await interaction.response.send_message(
            "How did this session end?", view=CloseChoiceView(self.bot, self.tryout_id), ephemeral=True,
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
            desc = f"Prev: {p['previous_rank'] or 'null'} | {fmt_count_label(p['previous_count'])}"
            if p["assigned_rank"]:
                desc = f"Set: {p['assigned_rank']} | " + desc
            options.append(discord.SelectOption(label=label[:100], description=desc[:100], value=str(p["user_id"])))

        select = discord.ui.Select(placeholder="Select a participant…", options=options)
        select.callback = self.on_pick
        self.add_item(select)

    async def on_pick(self, interaction: discord.Interaction):
        user_id = int(interaction.data["values"][0])
        count, current_rank = await db.get_live_count_and_rank(user_id)
        view = MainRankPickerView(self.bot, self.tryout_id, user_id, self.purpose)
        member = interaction.guild.get_member(user_id)
        name = member.mention if member else f"<@{user_id}>"
        await interaction.response.edit_message(
            content=(
                f"**{name}** — previous rank: **{current_rank or 'null'}**, "
                f"tryouts completed before this one: **{count}**.\nPick the main rank:"
            ),
            view=view,
        )


class MainRankPickerView(discord.ui.View):
    """Step 1 of 2: pick 0HIGH..3LOW. 12 options comfortably fits one select."""

    def __init__(self, bot, tryout_id: int, user_id: int, purpose: str):
        super().__init__(timeout=180)
        self.bot = bot
        self.tryout_id = tryout_id
        self.user_id = user_id
        self.purpose = purpose

        options = [discord.SelectOption(label=r) for r in config.MAIN_RANKS]
        select = discord.ui.Select(placeholder="Select main rank…", options=options)
        select.callback = self.on_pick
        self.add_item(select)

    async def on_pick(self, interaction: discord.Interaction):
        main_rank = interaction.data["values"][0]
        view = SubTierPickerView(self.bot, self.tryout_id, self.user_id, main_rank)
        await interaction.response.edit_message(
            content=f"Main rank: **{main_rank}**. Now pick the sub-tier:",
            view=view,
        )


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
        await db.set_participant_rank(self.tryout_id, self.user_id, rank)
        await interaction.response.edit_message(
            content=f"✅ Saved — <@{self.user_id}> set to **{rank}** for this session (not published yet).",
            view=None,
        )
        await self.bot.refresh_dashboard_message(self.tryout_id, interaction.guild)


# ── Close flow ────────────────────────────────────────────────────────

class CloseChoiceView(discord.ui.View):
    def __init__(self, bot, tryout_id: int):
        super().__init__(timeout=180)
        self.bot = bot
        self.tryout_id = tryout_id

    @discord.ui.button(label="Session Successful", style=discord.ButtonStyle.success, emoji="✅")
    async def successful(self, interaction: discord.Interaction, button: discord.ui.Button):
        participants = await db.get_participants(self.tryout_id)
        view = SuccessfulReviewView(self.bot, self.tryout_id, participants)
        ranked_n = len([p for p in participants if p["assigned_rank"]])
        await interaction.response.edit_message(
            content=(
                f"Reviewing before publish — {ranked_n}/{len(participants)} participants have a rank set. "
                "Edit anyone if needed, then confirm."
            ),
            view=view,
        )

    @discord.ui.button(label="Session Terminated", style=discord.ButtonStyle.danger, emoji="⛔")
    async def terminated(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(TerminateCommentModal(self.bot, self.tryout_id))


class SuccessfulReviewView(discord.ui.View):
    def __init__(self, bot, tryout_id: int, participants: list):
        super().__init__(timeout=300)
        self.bot = bot
        self.tryout_id = tryout_id
        self.participants = participants

    @discord.ui.button(label="Edit a rank", style=discord.ButtonStyle.secondary, emoji="✏️")
    async def edit(self, interaction: discord.Interaction, button: discord.ui.Button):
        participants = await db.get_participants(self.tryout_id)
        view = ParticipantPickerView(self.bot, self.tryout_id, participants, purpose="review", guild=interaction.guild)
        await interaction.response.edit_message(content="Pick a participant to edit:", view=view)

    @discord.ui.button(label="Confirm & Publish", style=discord.ButtonStyle.success, emoji="📣")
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
        await db.close_tryout_terminated(self.tryout_id, interaction.user.id, comment)
        tryout = await db.get_tryout(self.tryout_id)

        results_channel = discord.utils.get(interaction.guild.text_channels, name=config.RESULTS_CHANNEL)
        await results_channel.send(embed=results_embed_terminated(tryout, interaction.user, comment))

        await self.bot.finalize_dashboard_message(self.tryout_id, interaction.guild)
        await interaction.response.edit_message(content="⛔ Session marked as terminated and posted to results.", view=None)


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
        await db.close_tryout_successful(self.tryout_id, interaction.user.id, comment)
        tryout = await db.get_tryout(self.tryout_id)
        participants = await db.get_participants(self.tryout_id)

        results_channel = discord.utils.get(interaction.guild.text_channels, name=config.RESULTS_CHANNEL)
        await results_channel.send(embed=results_embed_successful(tryout, participants, interaction.user, comment))

        await self.bot.finalize_dashboard_message(self.tryout_id, interaction.guild)
        await interaction.response.edit_message(content="✅ Results published.", view=None)
