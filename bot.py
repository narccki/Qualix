import logging

import discord
from discord import app_commands
from discord.ext import commands, tasks

import config
import db
import theme
from views import (
    HostTryoutModal, DashboardView, AnnouncementView, dashboard_embed, announcement_embed, is_host,
)

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("qualix")


class Qualix(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.members = True  # need member cache for display names / role checks
        super().__init__(command_prefix="!", intents=intents)

    async def setup_hook(self):
        await db.init_pool()
        log.info("Database pool ready.")

        guild = discord.Object(id=config.GUILD_ID)
        self.tree.copy_global_to(guild=guild)
        await self.tree.sync(guild=guild)
        log.info("Slash commands synced to guild %s", config.GUILD_ID)

        self.check_scheduled_tryouts.start()

    async def on_ready(self):
        log.info("Logged in as %s (%s)", self.user, self.user.id)
        await self._reattach_persistent_dashboards()

    async def _reattach_persistent_dashboards(self):
        """Re-register button callbacks after a restart: live dashboards
        (Join/Update/Close) and still-scheduled announcements (Cancel)."""
        live_rows = await db.pool().fetch("SELECT id FROM tryouts WHERE status = 'live'")
        for row in live_rows:
            self.add_view(DashboardView(self, row["id"]))

        scheduled_rows = await db.pool().fetch("SELECT id FROM tryouts WHERE status = 'scheduled'")
        for row in scheduled_rows:
            self.add_view(AnnouncementView(self, row["id"]))

        log.info(
            "Reattached %d live dashboard view(s), %d scheduled announcement view(s).",
            len(live_rows), len(scheduled_rows),
        )

    # ── dashboard lifecycle ─────────────────────────────────────────

    async def start_live_tryout(self, tryout_id: int, guild: discord.Guild):
        """Pings everyone, marks live, posts the dashboard message."""
        await db.mark_tryout_live(tryout_id)
        tryout = await db.get_tryout(tryout_id)

        pings_channel = discord.utils.get(guild.text_channels, name=config.PINGS_CHANNEL)
        if pings_channel is None:
            log.error("Channel #%s not found in guild %s", config.PINGS_CHANNEL, guild.id)
            return

        ping_text = f"<@&{config.PING_ROLE_ID}>" if config.PING_ROLE_ID else "@everyone"
        allowed = discord.AllowedMentions(everyone=True, roles=True)
        participants = await db.get_participants(tryout_id)
        embed = dashboard_embed(tryout, participants, guild)
        view = DashboardView(self, tryout_id)

        async with pings_channel.typing():
            await pings_channel.send(
                content=f"{ping_text} Tryout session **#{tryout['session_number']}** is now live!",
                allowed_mentions=allowed,
            )
            msg = await pings_channel.send(embed=embed, view=view)
        await db.set_tryout_message_ids(tryout_id, pings=msg.id)

        await self._lock_announcement_cancel_button(tryout_id, guild)

    async def _lock_announcement_cancel_button(self, tryout_id: int, guild: discord.Guild):
        """Called once a session goes live — disables Cancel on the original
        tryout-anncs message and flips its embed to the live state."""
        tryout = await db.get_tryout(tryout_id)
        if tryout["anncs_message_id"] is None:
            return
        anncs_channel = discord.utils.get(guild.text_channels, name=config.ANNOUNCE_CHANNEL)
        try:
            msg = await anncs_channel.fetch_message(tryout["anncs_message_id"])
        except discord.NotFound:
            return
        host = guild.get_member(tryout["host_id"])
        if host is None:
            return
        await msg.edit(embed=announcement_embed(tryout, host), view=AnnouncementView(self, tryout_id, disabled=True))

    async def refresh_dashboard_message(self, tryout_id: int, guild: discord.Guild):
        tryout = await db.get_tryout(tryout_id)
        if tryout["pings_message_id"] is None:
            return
        pings_channel = discord.utils.get(guild.text_channels, name=config.PINGS_CHANNEL)
        try:
            msg = await pings_channel.fetch_message(tryout["pings_message_id"])
        except discord.NotFound:
            return
        participants = await db.get_participants(tryout_id)
        embed = dashboard_embed(tryout, participants, guild)
        await msg.edit(embed=embed)

    async def finalize_dashboard_message(self, tryout_id: int, guild: discord.Guild):
        """Called after Close — redraws the dashboard with buttons disabled."""
        tryout = await db.get_tryout(tryout_id)
        if tryout["pings_message_id"] is None:
            return
        pings_channel = discord.utils.get(guild.text_channels, name=config.PINGS_CHANNEL)
        try:
            msg = await pings_channel.fetch_message(tryout["pings_message_id"])
        except discord.NotFound:
            return
        participants = await db.get_participants(tryout_id)
        embed = dashboard_embed(tryout, participants, guild)
        view = DashboardView(self, tryout_id, closed=True)
        await msg.edit(embed=embed, view=view)

    # ── scheduler ────────────────────────────────────────────────────

    @tasks.loop(seconds=config.SCHEDULER_INTERVAL_SECONDS)
    async def check_scheduled_tryouts(self):
        guild = self.get_guild(config.GUILD_ID)
        if guild is None:
            return
        due = await db.get_due_scheduled_tryouts()
        for tryout in due:
            log.info("Starting scheduled tryout #%s", tryout["session_number"])
            await self.start_live_tryout(tryout["id"], guild)

    @check_scheduled_tryouts.before_loop
    async def before_scheduler(self):
        await self.wait_until_ready()


bot = Qualix()


@bot.tree.command(name="host-tryout", description="Schedule or start a tryout session")
async def host_tryout(interaction: discord.Interaction):
    if not is_host(interaction.user):
        await interaction.response.send_message(
            embed=theme.mini_embed("Only tryout hosts or higher roles can host a tryout.", theme.COLOR_ERROR),
            ephemeral=True,
        )
        return
    await interaction.response.send_modal(HostTryoutModal(bot))


@bot.tree.command(name="update-server-link", description="Add or change the private server link for a tryout")
@app_commands.describe(session_number="The tryout's session number (shown on its dashboard)", link="New private server link")
async def update_server_link(interaction: discord.Interaction, session_number: int, link: str):
    if not is_host(interaction.user):
        await interaction.response.send_message(
            embed=theme.mini_embed("Only tryout hosts or higher roles can edit the server link.", theme.COLOR_ERROR),
            ephemeral=True,
        )
        return
    row = await db.pool().fetchrow(
        "SELECT * FROM tryouts WHERE session_number = $1 ORDER BY id DESC LIMIT 1", session_number
    )
    if row is None:
        await interaction.response.send_message(
            embed=theme.mini_embed("No tryout with that session number.", theme.COLOR_WARN), ephemeral=True
        )
        return
    await db.update_tryout_link(row["id"], link)
    await bot.refresh_dashboard_message(row["id"], interaction.guild)
    await interaction.response.send_message(
        embed=theme.mini_embed(
            f"Private server link updated for **Session №{session_number:03d}**.", theme.COLOR_OK
        ),
        ephemeral=True,
    )


def main():
    bot.run(config.DISCORD_TOKEN)


if __name__ == "__main__":
    main()
