"""The bot's connection to Discord, with discord.py. It decides nothing: bot.py does that.

"import discord" is the library, "from . import discord" our own module for the webhook. The library is only imported when a
bot is set up, so everything else works without it. The connection has a thread and an event loop of its own.
"""
import asyncio
import contextlib
import io
import logging
import os
import re
import threading
import time
from concurrent import futures

from . import bot as brain, discord as webhook

log = logging.getLogger("wrr")
AGAIN = (5, 15, 60, 300)     # seconds before connecting again after a failure that discord.py does not handle itself
LOOK = 60                    # seconds between looks at whether the bot can still use the channel
SEND = 90                    # seconds a report may take to post
CALL = 30
HISTORY = 500                # messages to look through per channel or thread
THREADS = 50
EXISTS = 160004              # Discord's code for "this message already has a thread"

NO_LIBRARY = "The bot can't start because discord.py isn't installed. Run: python -m pip install -r requirements.txt"
BAD_TOKEN = "Discord didn't accept the bot token. In the Developer Portal, open Bot, click Reset Token, then paste the new " \
            "token in Settings."
NO_INTENT = "The bot isn't allowed to read messages yet. In the Developer Portal, open Bot, turn on Message Content Intent, " \
            "then click Save in Settings."
BAD_WEBHOOK = "The bot couldn't look up the channel of your webhook. Check the webhook URL in Settings."
NOT_INVITED = "The bot isn't in your Discord server yet. Open Settings and click Invite bot."
NO_CHANNEL = "The bot can't see the review channel. Give it access in the channel's settings in Discord."
REFUSED = "Discord won't let the bot connect. Check the bot in the Developer Portal, then click Save in Settings."


class Stop(Exception):
    """There is no point in trying again until the user changes something. Holds what to do."""


def library():
    """discord.py, with its own messages kept out of our log and off the console."""
    import discord
    quiet = logging.getLogger("discord")
    if not quiet.handlers:
        quiet.addHandler(logging.NullHandler())
        quiet.propagate = False
    return discord


def self_check():
    """Makes everything but the connection, to see that the installed app has all of it. Returns the version of discord.py."""
    import types
    discord = library()

    async def job():
        client = make_client(discord, types.SimpleNamespace(bot=None, hook={"guild_id": "1", "channel_id": "1"}))
        await client.setup_hook()
        make_buttons("0" * 16)
        await client.close()
    asyncio.run(job())
    return discord.__version__


class Link:
    def __init__(self, bot):
        self.bot = bot
        self.token, self.url = bot.config["discord_bot_token"], bot.config["discord_webhook_url"]
        self.loop = self.main = self.client = self.channel = None
        self.hook = {}
        self.closing = threading.Event()
        self.runner = threading.Thread(target=self._run, name="bot connection", daemon=True)

    def start(self): self.runner.start()

    def stop(self):
        self.closing.set()
        loop, main = self.loop, self.main
        if loop and main:
            with contextlib.suppress(RuntimeError):    # it ended by itself
                loop.call_soon_threadsafe(main.cancel)
        if self.runner.ident:
            self.runner.join(10)

    # the thread of the connection

    def _run(self):
        failures = 0
        while not self.closing.is_set():
            began = time.monotonic()
            try:
                asyncio.run(self._session())
                if not self.closing.is_set():
                    self.bot.set_status("lost", "reconnecting")
            except Stop as e:
                self.bot.set_status("problem", str(e))
                return
            except ImportError:
                self.bot.set_status("problem", NO_LIBRARY)
                return
            except asyncio.CancelledError:
                pass
            except Exception as e:    # the text could hold an address, so only where it happened
                log.warning("bot: the connection failed: %s", brain._where(e))
                self.bot.set_status("lost", "can't connect to Discord, trying again")
            finally:
                self.loop = self.main = self.client = self.channel = None
            if time.monotonic() - began > 600:
                failures = 0
            self.closing.wait(AGAIN[min(failures, len(AGAIN) - 1)])
            failures += 1

    async def _session(self):
        discord = library()
        self.loop, self.main = asyncio.get_running_loop(), asyncio.current_task()
        if self.closing.is_set():
            return
        try:
            self.hook = await asyncio.to_thread(webhook.lookup, self.url)
        except webhook.DiscordError as e:
            if e.rejected:
                raise Stop(BAD_WEBHOOK) from None
            raise
        self.client = make_client(discord, self)
        try:
            async with self.client:
                await self.client.start(self.token)
        except discord.LoginFailure:
            raise Stop(BAD_TOKEN) from None
        except discord.PrivilegedIntentsRequired:
            raise Stop(NO_INTENT) from None
        except discord.ConnectionClosed as e:
            if e.code == 4004:
                raise Stop(BAD_TOKEN) from None
            if e.code == 4014:
                raise Stop(NO_INTENT) from None
            if e.code in (4010, 4011, 4012, 4013):
                raise Stop(REFUSED) from None
            raise

    async def check(self):
        """Is everything there to work with? Returns True once the bot can use the channel."""
        client, guild_id = self.client, int(self.hook["guild_id"])
        guild = client.get_guild(guild_id)
        channel = guild and guild.get_channel(int(self.hook["channel_id"]))
        problem = ""
        if guild and guild.unavailable:
            self.bot.set_status("lost", "Discord is having problems, trying again")
            return False
        if not guild:
            problem = NOT_INVITED
        elif not channel:
            problem = NO_CHANNEL
        else:
            have = channel.permissions_for(guild.me)
            missing = [name for key, (_, name) in brain.NEEDED.items() if not getattr(have, key)]
            if missing:
                problem = f"The bot is missing permissions in the review channel: {', '.join(missing)}. Allow them in the " \
                          "channel's settings in Discord, or click Invite bot in Settings."
        self.channel = None if problem else channel
        if problem:
            self.bot.set_status("problem", problem, str(client.application_id), guild_id)
            return False
        if not self.bot.connected:
            info = await client.application_info()
            self.bot.hello(channel.id, owners(info), str(client.application_id), guild_id)
        return True

    # what bot.py asks for, from other threads

    def _call(self, make, seconds=CALL):
        """Runs a coroutine on the connection's loop. Raises NotSent or Unsure, without anything secret in the text."""
        loop = self.loop
        if not loop or not self.channel or self.closing.is_set():
            raise brain.NotSent("the bot isn't connected")
        job = make()
        try:
            waiting = asyncio.run_coroutine_threadsafe(self._safely(job), loop)
        except RuntimeError:    # the loop has just closed
            job.close()
            raise brain.NotSent("the bot isn't connected") from None
        try:
            result = waiting.result(seconds)
        except futures.CancelledError:    # the connection ended while this was on its way
            raise brain.Unsure("the connection was lost before Discord confirmed it") from None
        except Exception as e:    # too late, or something unexpected; the message may be there
            waiting.cancel()
            log.warning("bot: no answer from Discord: %s", brain._where(e))
            raise brain.Unsure(f"Discord didn't confirm it ({type(e).__name__})") from None
        if isinstance(result, Exception):
            raise result
        return result

    @staticmethod
    async def _safely(job):
        """The result, or what went wrong as NotSent or Unsure."""
        import aiohttp
        import discord
        try:
            return await job
        except discord.DiscordServerError as e:
            return brain.Unsure(f"Discord is having problems (error {e.status})")
        except discord.HTTPException as e:
            return brain.NotSent(f"Discord refused it (error {e.status})")
        except discord.RateLimited:
            return brain.NotSent("Discord is limiting requests")
        except aiohttp.ClientConnectorError:
            return brain.NotSent("Discord could not be reached")
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as e:
            return brain.Unsure(f"Discord didn't confirm it ({type(e).__name__})")

    def send_report(self, text, path, nonce):
        import discord
        with open(path, "rb") as f:
            content = f.read()

        async def job():
            # Discord posts a message with the same nonce only once, so discord.py can safely try again.
            sent = await self.channel.send(text[:1900], file=discord.File(io.BytesIO(content), os.path.basename(path)), nonce=nonce)
            return {"id": sent.id, "channel": sent.channel.id}
        return self._call(job, SEND)

    def find_report(self, name, since, known):
        import discord

        async def job():
            after = discord.utils.snowflake_time(discord.utils.time_snowflake(_when(since - 600)))
            async for m in self.channel.history(after=after, limit=HISTORY, oldest_first=False):
                if m.author.id == self.client.user.id and m.id not in known and any(a.filename == name for a in m.attachments):
                    return {"id": m.id, "channel": m.channel.id}
        return self._call(job)

    def thread(self, message, name):
        """The thread under a message. It is made if there is none."""
        async def job():
            import discord
            found = self.channel.guild.get_thread(message)
            if found:
                return found.id
            try:
                return (await self.channel.get_partial_message(message).create_thread(name=name)).id
            except discord.HTTPException as e:
                if e.code != EXISTS:
                    raise
            return (await self.client.fetch_channel(message)).id    # a thread has the id of its message
        return self._call(job)

    def _place(self, id):
        guild = self.channel.guild
        return guild.get_channel_or_thread(id) or self.client.get_partial_messageable(id, guild_id=guild.id)

    def send(self, channel, text, reply_to=0, buttons=""):
        async def job():
            import discord
            place, more = self._place(channel), {}
            if reply_to:
                more["reference"] = discord.MessageReference(message_id=reply_to, channel_id=channel, fail_if_not_exists=False)
            if buttons:
                more["view"] = make_buttons(buttons)
            return (await place.send(text, **more)).id
        return self._call(job)

    def notice(self, message, text):
        """A short reply that nobody waits for. Called on the connection's own thread."""
        async def job():
            import discord
            reference = discord.MessageReference(message_id=message.id, channel_id=message.channel, fail_if_not_exists=False)
            result = await self._safely(self._place(message.channel).send(text, reference=reference))
            if isinstance(result, Exception):
                log.warning("bot: a reply could not be posted: %s", result)
        self._later(job)

    def _later(self, job):
        loop = self.loop
        if loop and self.channel and not self.closing.is_set():
            with contextlib.suppress(RuntimeError):
                asyncio.run_coroutine_threadsafe(self._guarded(job), loop)

    async def _guarded(self, job):
        try:
            await job()
        except Exception as e:
            log.warning("bot: %s", brain._where(e))

    @contextlib.contextmanager
    def typing(self, channel):
        async def job():
            with contextlib.suppress(Exception):    # only for show
                async with self._place(channel).typing():
                    await asyncio.sleep(1800)
        try:
            showing = asyncio.run_coroutine_threadsafe(job(), self.loop) if self.loop and self.channel else None
        except RuntimeError:
            showing = None
        try:
            yield
        finally:
            if showing:
                showing.cancel()

    def context(self, channel, before, limit=8):
        """The last messages before this one, the oldest first."""
        import discord

        async def job():
            found = [m async for m in self._place(channel).history(limit=limit, before=discord.Object(before))]
            return [self.message(m) for m in reversed(found) if m.content]
        try:
            return self._call(job)
        except (brain.NotSent, brain.Unsure) as e:    # the question can be answered without
            log.warning("bot: the earlier messages could not be read: %s", e)
            return []

    def look_back(self): self._later(self.catch_up)

    async def catch_up(self):
        """Hands over everything that was said in the channel and its threads while the bot was away."""
        import discord
        since = self.bot.catch_up_from()
        after, channel, guild = _when(since), self.channel, self.channel.guild
        found = [m async for m in channel.history(after=after, limit=HISTORY, oldest_first=True)]
        threads = {t.id: t for t in await guild.active_threads() if t.parent_id == channel.id}
        try:
            async for t in channel.archived_threads(limit=THREADS):
                threads.setdefault(t.id, t)
        except discord.HTTPException:
            pass
        for t in threads.values():
            if discord.utils.snowflake_time(t.last_message_id or t.id) >= after:
                found += [m async for m in t.history(after=after, limit=HISTORY, oldest_first=True)]
        self.bot.catch_up([await self.incoming(m) for m in found if usable(m)])

    # from discord.py's messages to ours

    def _is_report(self, m):
        mine = m.author.id == self.client.user.id or m.webhook_id and str(m.webhook_id) == str(self.hook.get("id"))
        return bool(mine) and any(a.filename.lower().endswith(".pdf") for a in m.attachments)

    def message(self, m):
        me = self.client.user.id
        names = {u.id: u.display_name for u in m.mentions}
        role = m.guild and m.guild.self_role    # people pick the bot's role from the list as easily as the bot
        text = re.sub(r"<@!?(\d+)>", lambda x: "" if int(x[1]) == me else names.get(int(x[1]), "someone"), m.content)
        text = re.sub(r"<@&(\d+)>", lambda x: "" if role and int(x[1]) == role.id else "a role", text)
        text = re.sub(r"<(?:#\d+|/[^>]*|a?:\w+:\d+|t:[^>]*)>", "", text)
        parent = getattr(m.channel, "parent_id", 0) or 0
        return brain.Message(
            id=m.id, author=m.author.id, name=m.author.display_name, text=" ".join(text.split()), channel=m.channel.id,
            at=m.created_at.timestamp(), parent=parent, machine=bool(m.author.bot or m.webhook_id),
            mentioned=me in m.raw_mentions or bool(role and role.id in m.raw_role_mentions))

    async def incoming(self, m):
        """With what only Discord can tell: what it replies to, and what kind of thread it is in."""
        import dataclasses

        import discord
        out, more = self.message(m), {}
        if m.type is discord.MessageType.reply and m.reference and m.reference.message_id:
            more["reply_to"] = m.reference.message_id
            to = m.reference.resolved
            if to is None:
                with contextlib.suppress(discord.HTTPException):
                    to = await m.channel.fetch_message(m.reference.message_id)
            if isinstance(to, discord.Message):
                more |= {"reply_to_me": to.author.id == self.client.user.id, "reply_to_report": self._is_report(to)}
        if out.parent == self.channel.id:
            more["old_thread"] = m.channel.owner_id == self.client.user.id
            if out.mentioned and not more["old_thread"]:
                with contextlib.suppress(discord.HTTPException):
                    more["old_thread"] = self._is_report(await self.channel.fetch_message(m.channel.id))
        return dataclasses.replace(out, **more)


def _when(ts):
    import datetime
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc)


def usable(m):
    import discord
    return m.type in (discord.MessageType.default, discord.MessageType.reply) and not m.author.bot and not m.webhook_id


def owners(info):
    """Who may approve: the owner of the application, or everyone in its team who can change it."""
    import discord
    if not info.team:
        return {info.owner.id}
    return {m.id for m in info.team.members if m.membership_state is discord.TeamMembershipState.accepted
            and m.role is not discord.TeamMemberRole.read_only} | ({info.team.owner_id} if info.team.owner_id else set())


def make_buttons(id):
    """They work after a restart as well, because the id says it all. make_client() has what a click does."""
    import discord
    view = discord.ui.View(timeout=None)
    for what, label, style in (("approve", "Approve", discord.ButtonStyle.success), ("reject", "Reject", discord.ButtonStyle.danger)):
        view.add_item(discord.ui.Button(label=label, style=style, custom_id=f"wrr:{what}:{id}"))
    view.stop()    # nobody waits for a click on this one
    return view


def make_client(discord, link):
    bot = link.bot

    class Decide(discord.ui.DynamicItem[discord.ui.Button], template=r"wrr:(?P<what>approve|reject):(?P<id>[0-9a-f]{16})"):
        def __init__(self, item, what, id):
            super().__init__(item)
            self.what, self.id_ = what, id

        @classmethod
        async def from_custom_id(cls, interaction, item, match):
            return cls(item, match["what"], match["id"])

        async def callback(self, interaction):
            mine = interaction.user.id in bot.owners
            if mine:    # writing the file may take longer than Discord waits
                await interaction.response.defer()
            text, private = await asyncio.to_thread(bot.decide, self.id_, self.what == "approve", interaction.user.id)
            if text:
                await interaction.edit_original_response(content=text, view=None)
            if private:
                say = interaction.followup.send if mine else interaction.response.send_message
                await say(private, ephemeral=True)

    class Client(discord.Client):
        def __init__(self):
            super().__init__(intents=discord.Intents(guilds=True, guild_messages=True, message_content=True),
                             allowed_mentions=discord.AllowedMentions.none(), max_messages=None)
            self.tree = discord.app_commands.CommandTree(self)
            self.add_dynamic_items(Decide)
            self.synced = self.online = False
            self.watching, self.busy = None, asyncio.Lock()

        async def setup_hook(self):
            guild = discord.Object(int(link.hook["guild_id"]))

            @self.tree.command(name="review", description="Review the latest dungeon or raid run now", guild=guild)
            async def review(interaction):
                here = interaction.channel
                if bot.channel not in (interaction.channel_id, getattr(here, "parent_id", None)):
                    await interaction.response.send_message(f"Use this in <#{link.hook['channel_id']}>.", ephemeral=True)
                    return
                no = bot.no_review()
                if no:
                    await interaction.response.send_message(no, ephemeral=True)
                    return
                await interaction.response.defer(thinking=True)
                await interaction.edit_original_response(content=await asyncio.to_thread(bot.review, interaction.id))

            @self.tree.command(name="stats", description="Numbers over your recent runs, or one player's runs and fixes",
                               guild=guild)
            @discord.app_commands.describe(player="A character's name")
            async def stats(interaction, player: str = ""):
                if bot.channel not in (interaction.channel_id, getattr(interaction.channel, "parent_id", None)):
                    await interaction.response.send_message(f"Use this in <#{link.hook['channel_id']}>.", ephemeral=True)
                    return
                await interaction.response.defer(thinking=True)
                await interaction.edit_original_response(content=await asyncio.to_thread(bot.stats, player))

        async def _up(self):
            """After connecting, and when something about the server changed."""
            async with self.busy:
                if not await link.check():
                    return
                if not self.synced:
                    try:
                        await self.tree.sync(guild=discord.Object(int(link.hook["guild_id"])))
                        self.synced = True
                    except discord.HTTPException as e:
                        log.warning("bot: /review and /stats could not be registered (error %s)", e.status)
                await link.catch_up()

        async def _keep_looking(self):
            """Discord does not say when a missing permission is given, not in one place at least."""
            while True:
                await asyncio.sleep(LOOK)
                if self.online:
                    try:
                        if bot.connected:
                            await link.check()
                        else:
                            await self._up()
                    except Exception as e:
                        log.warning("bot: %s", brain._where(e))

        async def on_ready(self):
            if not self.watching:
                self.watching = asyncio.create_task(self._keep_looking())
            self.online = True
            await self._up()

        async def on_resumed(self):
            self.online = True
            await self._up()

        async def on_guild_join(self, guild): await self._up()

        async def on_disconnect(self):
            self.online = False
            if bot.connected and not self.is_closed():
                bot.set_status("lost", "reconnecting")

        async def on_message(self, m):
            if usable(m) and link.channel and m.guild == link.channel.guild:
                bot.receive(await link.incoming(await self._with_thread(m)))

        async def _with_thread(self, m):
            """A thread that was asleep is not known yet, and then the message does not say what it belongs to."""
            if isinstance(m.channel, discord.PartialMessageable):
                with contextlib.suppress(discord.HTTPException):
                    m.channel = await self.fetch_channel(m.channel.id)
            return m

        async def on_thread_create(self, thread):
            """Someone else opened it, under a report. Join, so its messages keep coming."""
            if link.channel and thread.parent_id == link.channel.id and not thread.me:
                with contextlib.suppress(discord.HTTPException):
                    await thread.join()

        async def on_error(self, event, *args, **more):
            import sys
            log.error("bot: %s: %s", event, brain._where(sys.exc_info()[1]))

    return Client()
