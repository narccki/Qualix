"""
Render's free/web-service tier expects something listening on $PORT and
will spin the instance down after inactivity. This tiny aiohttp server
gives it something to ping, and your cron job (see README) pings it from
the outside every few minutes to keep the whole process — bot included —
awake.
"""

import os
import asyncio
from aiohttp import web


async def _health(request):
    return web.Response(text="Qualix is alive.")


async def run_keepalive_server():
    app = web.Application()
    app.add_routes([web.get("/", _health), web.get("/health", _health)])
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get("PORT", 10000))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()


async def main():
    from bot import bot
    await asyncio.gather(
        run_keepalive_server(),
        bot.start(bot_token()),
    )


def bot_token():
    import config
    return config.DISCORD_TOKEN


if __name__ == "__main__":
    asyncio.run(main())
