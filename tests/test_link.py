"""The real discord.py against a small Discord on this computer: its web addresses and its gateway. No token, no internet."""
import asyncio
import json
import os
import threading
import time
import unittest
from unittest import mock

from wow_run_reports import bot, link, rules, trends
from tests.test_bot import GOOD_ANSWER, KEY, TOKEN, WithBot, change

try:
    import discord as library
    from aiohttp import WSMsgType, web
except ImportError:
    library = None

GUILD, CHANNEL, OTHER, APP, OWNER, ANNA, HOOK = 10 ** 17 + 1, 10 ** 17 + 2, 10 ** 17 + 3, 9 * 10 ** 17, 10 ** 17 + 5, 10 ** 17 + 6, 10 ** 17 + 7
SECRET = "very-secret-hook"
NEEDED = sum(1 << b for b, _ in bot.NEEDED.values())


def snowflake(ts, n=0): return (int(ts * 1000) - 1420070400000 << 22) + n


def as_json(data, status=200):    # discord.py only reads it with exactly this type
    return web.Response(body=json.dumps(data).encode(), status=status, headers={"Content-Type": "application/json"})


def user(id, name, robot=False):
    return {"id": str(id), "username": name, "global_name": None, "discriminator": "0", "avatar": None, "bot": robot}


class FakeDiscord:
    def __init__(self):
        self.messages, self.threads, self.calls, self.sockets = [], {}, [], []
        self.close_code = self.identify = None
        self.permissions, self.member, self.count, self.fail = NEEDED, True, 0, {}
        self.ready, self.loop = threading.Event(), asyncio.new_event_loop()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        self.ready.wait(10)

    def _run(self):
        asyncio.set_event_loop(self.loop)
        app = web.Application()
        app.router.add_get("/gateway/", self.gateway)
        app.router.add_route("*", "/{path:.*}", self.api)
        self.runner = web.AppRunner(app, shutdown_timeout=0.1)
        self.loop.run_until_complete(self.runner.setup())
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        self.loop.run_until_complete(site.start())
        self.port = site._server.sockets[0].getsockname()[1]
        self.ready.set()
        self.loop.run_forever()
        self.loop.run_until_complete(self.runner.cleanup())
        self.loop.close()

    def stop(self):
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(10)

    @property
    def base(self): return f"http://127.0.0.1:{self.port}"

    # what happens in the server

    def new_id(self, at=None):
        self.count += 1
        return snowflake(at or time.time(), self.count)

    def message(self, text, author=ANNA, channel=CHANNEL, at=None, reply_to=None, mentions=(), files=(), robot=False):
        id = self.new_id(at)
        m = {"id": str(id), "channel_id": str(channel), "guild_id": str(GUILD), "author": user(author, "Anna" if author == ANNA else "App", robot),
             "content": text, "timestamp": library.utils.snowflake_time(id).isoformat(), "edited_timestamp": None, "tts": False,
             "mention_everyone": False, "mentions": [user(u, "Bot", True) for u in mentions], "mention_roles": [], "pinned": False, "type": 0,
             "attachments": [{"id": "1", "filename": f, "size": 1, "url": "http://x/", "proxy_url": "http://x/"} for f in files],
             "embeds": [], "components": [], "flags": 0}
        if reply_to:
            m |= {"type": 19, "message_reference": {"message_id": str(reply_to), "channel_id": str(channel), "guild_id": str(GUILD)},
                  "referenced_message": next((x for x in self.messages if x["id"] == str(reply_to)), None)}
        self.messages.append(m)
        return m

    def dispatch(self, event, data):
        async def job():
            for ws in self.sockets:
                self.count += 1
                await ws.send_str(json.dumps({"op": 0, "s": self.count, "t": event, "d": data}))
        asyncio.run_coroutine_threadsafe(job(), self.loop).result(5)

    def says(self, *args, **more):
        m = self.message(*args, **more)
        self.dispatch("MESSAGE_CREATE", {**m, "member": {"roles": [], "joined_at": "2030-01-01T00:00:00+00:00", "deaf": False, "mute": False}})
        return m

    def clicks(self, message, custom_id, who):
        self.interaction(3, who, {"custom_id": custom_id, "component_type": 2}, message=message)

    def interaction(self, kind, who, data, **more):
        self.dispatch("INTERACTION_CREATE", {
            "id": str(self.new_id()), "application_id": str(APP), "type": kind, "token": "click-token", "version": 1, "data": data,
            "guild_id": str(GUILD), "channel_id": str(CHANNEL), "channel": self.channel(CHANNEL), "locale": "en-US", "entitlements": [],
            "authorizing_integration_owners": {}, "app_permissions": "0", "attachment_size_limit": 1000,
            "member": {"user": user(who, "Someone"), "roles": [], "joined_at": "2030-01-01T00:00:00+00:00", "deaf": False, "mute": False,
                       "permissions": "0", "flags": 0}, **more})

    def channel(self, id):
        if id in self.threads:
            return self.threads[id]
        return {"id": str(id), "type": 0, "guild_id": str(GUILD), "name": "runs", "position": 0, "permission_overwrites": [], "nsfw": False,
                "parent_id": None}

    def drop(self):
        async def job():
            for ws in list(self.sockets):
                await ws.close(code=1011)
        asyncio.run_coroutine_threadsafe(job(), self.loop).result(5)

    def sent(self, path=None):
        """The messages the bot posted, as (channel, text)."""
        return [(int(m["channel_id"]), m["content"]) for m in list(self.messages) if m["author"]["id"] == str(APP)]

    def called(self, method, end): return [body for m, p, body in list(self.calls) if m == method and p.endswith(end)]

    # the gateway

    async def gateway(self, request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_str(json.dumps({"op": 10, "d": {"heartbeat_interval": 40000}}))
        async for m in ws:
            if m.type != WSMsgType.TEXT:
                break
            data = json.loads(m.data)
            if data["op"] == 1:
                await ws.send_str(json.dumps({"op": 11}))
            if data["op"] == 6:    # it goes on where it was
                await ws.send_str(json.dumps({"op": 0, "s": self.count, "t": "RESUMED", "d": {}}))
                self.sockets.append(ws)
            if data["op"] == 2:
                if self.close_code:
                    await ws.close(code=self.close_code)
                    break
                self.identify = data["d"]
                await ws.send_str(json.dumps({"op": 0, "s": 1, "t": "READY", "d": {
                    "v": 10, "user": user(APP, "Bot", True), "guilds": [{"id": str(GUILD), "unavailable": True}] if self.member else [],
                    "session_id": "s", "resume_gateway_url": f"ws://127.0.0.1:{self.port}/gateway/", "application": {"id": str(APP), "flags": 0}}}))
                if self.member:
                    await ws.send_str(json.dumps({"op": 0, "s": 2, "t": "GUILD_CREATE", "d": self.guild()}))
                self.sockets.append(ws)
        if ws in self.sockets:
            self.sockets.remove(ws)
        return ws

    def guild(self):
        return {"id": str(GUILD), "name": "Friends", "owner_id": str(OWNER), "member_count": 3, "large": False, "features": [], "emojis": [],
                "stickers": [], "roles": [{"id": str(GUILD), "name": "@everyone", "permissions": str(self.permissions), "position": 0,
                                           "color": 0, "colors": {"primary_color": 0, "secondary_color": None, "tertiary_color": None},
                                           "hoist": False, "managed": False, "mentionable": False, "flags": 0}],
                "channels": [self.channel(CHANNEL), self.channel(OTHER)], "threads": [], "voice_states": [], "presences": [],
                "members": [{"user": user(APP, "Bot", True), "roles": [], "joined_at": "2030-01-01T00:00:00+00:00", "deaf": False, "mute": False,
                             "flags": 0}],
                "verification_level": 0, "default_message_notifications": 0, "explicit_content_filter": 0, "mfa_level": 0, "nsfw_level": 0,
                "premium_tier": 0, "preferred_locale": "en-US", "system_channel_flags": 0, "afk_timeout": 60, "stage_instances": [],
                "guild_scheduled_events": [], "soundboard_sounds": []}

    # the web addresses

    async def api(self, request):
        path, body = "/" + request.match_info["path"].removeprefix("api/v10/"), None
        if request.content_type == "application/json":
            body = await request.json()
        elif request.content_type.startswith("multipart/"):
            body = {}
            async for part in await request.multipart():
                raw = await part.read(decode=False)
                body |= json.loads(raw) if part.name == "payload_json" else {"file": (part.filename, bytes(raw))}
        self.calls.append((request.method, path, body))
        for end, answer in list(self.fail.items()):
            if request.method + path == end or request.method + path.rsplit("/", 1)[-1] == end:
                if answer == "drop":    # it arrives, but the answer gets lost
                    self._post(path, body)
                    request.transport.close()
                    return web.Response()
                return as_json({"message": "no", "code": 0}, status=answer)
        parts = path.strip("/").split("/")
        reply = lambda x: as_json(x)
        if parts[0] == "webhooks" and len(parts) == 3 and request.method == "GET":
            return reply({"id": str(HOOK), "channel_id": str(CHANNEL), "guild_id": str(GUILD)})
        if path == "/users/@me":
            return reply(user(APP, "Bot", True))
        if path.endswith("applications/@me"):
            return reply({"id": str(APP), "name": "Bot", "description": "", "icon": None, "bot_public": False, "bot_require_code_grant": False,
                          "owner": user(OWNER, "Owner"), "team": None, "verify_key": "", "flags": 0, "rpc_origins": []})
        if path.startswith("/gateway/bot"):
            return reply({"url": f"ws://127.0.0.1:{self.port}/gateway/", "shards": 1,
                          "session_start_limit": {"total": 9, "remaining": 9, "reset_after": 0, "max_concurrency": 1}})
        if parts[-1] == "commands":
            return reply([{**c, "id": "77", "application_id": str(APP), "version": "1", "type": 1, "guild_id": str(GUILD)} for c in body])
        if parts[-1] == "messages" and request.method == "POST":
            return reply(self._post(path, body))
        if parts[-1] == "messages":
            after, before = int(request.query.get("after", 0)), int(request.query.get("before", 1 << 63))
            found = [m for m in self.messages if m["channel_id"] == parts[1] and after < int(m["id"]) < before]
            return reply(sorted(found, key=lambda m: -int(m["id"])) if "after" not in request.query else
                         sorted(found, key=lambda m: int(m["id"]))[:int(request.query.get("limit", 50))][::-1])
        if len(parts) == 4 and parts[2] == "messages":
            found = [m for m in self.messages if m["id"] == parts[3]]
            return reply(found[0]) if found else as_json({"message": "Unknown Message", "code": 10008}, status=404)
        if parts[-1] == "threads" and parts[0] == "channels":
            id = int(parts[3])
            if id in self.threads:
                return as_json({"message": "A thread has already been created", "code": 160004}, status=400)
            self.threads[id] = {"id": str(id), "type": 11, "guild_id": str(GUILD), "parent_id": str(CHANNEL), "owner_id": str(APP),
                                "name": body["name"], "last_message_id": str(id), "message_count": 0, "member_count": 1,
                                "thread_metadata": {"archived": False, "auto_archive_duration": 1440, "locked": False,
                                                    "archive_timestamp": "2030-01-01T00:00:00+00:00"}}
            return reply(self.threads[id])
        if path.endswith("threads/active"):
            for id, t in self.threads.items():
                t["last_message_id"] = max([m["id"] for m in self.messages if m["channel_id"] == str(id)] + [str(id)], key=int)
            return reply({"threads": list(self.threads.values()), "members": []})
        if path.endswith("archived/public"):
            return reply({"threads": [], "members": [], "has_more": False})
        if parts[-1] == "callback":
            return reply({"interaction": {"id": parts[1], "type": 3}}) if "with_response" in request.query else web.Response(status=204)
        if parts[0] == "channels" and len(parts) == 2:
            return reply(self.channel(int(parts[1])))
        if parts[0] == "webhooks":    # answers to clicks and commands
            return reply(self.message((body or {}).get("content") or "", OTHER))
        return web.Response(status=204)

    def _post(self, path, body):
        files = [body["file"][0]] if "file" in body else []
        return self.message(body.get("content") or "", APP, int(path.split("/")[2]), files=files, robot=True)


@unittest.skipUnless(library, "needs discord.py")
class Connection(WithBot):
    def setUp(self):
        self.discord = FakeDiscord()
        self.addCleanup(self.discord.stop)
        self.patch(link, AGAIN=(0.05,), LOOK=0.1)
        self.stay_here()
        super().setUp()

    def stay_here(self):
        """Everything goes to the stand-in. Should an address slip through, looking it up fails, so nothing reaches Discord."""
        import socket

        import yarl
        self.patch(library.http.Route, BASE=self.discord.base + "/api/v10")
        self.patch(library.gateway.DiscordWebSocket, DEFAULT_GATEWAY=yarl.URL(self.discord.base.replace("http", "ws") + "/gateway/"))
        real = socket.getaddrinfo

        def only_here(host, *args, **more):
            if host not in ("127.0.0.1", "localhost", None):
                raise socket.gaierror(f"a test wanted to reach {host}")
            return real(host, *args, **more)
        self.patch(socket, getaddrinfo=only_here)

    def start(self, up=False):
        self.config_ |= {"discord_webhook_url": f"{self.discord.base}/webhooks/{HOOK}/{SECRET}", "discord_bot_token": TOKEN}
        self.clock = time.time()
        self.bot = bot.Bot(self.config_, self.data, self.gate, self.told.append, None, self.claude, time.time, lambda: self.paused,
                           lambda: self.bot.review_found("queued", "Test Cavern"))
        self.addCleanup(self.bot.stop)

    def connect(self):
        self.bot.start()
        self.until(lambda: self.bot.connected, "connecting")
        self.until(lambda: self.discord.called("GET", "archived/public"), "catching up")

    def restart(self):
        self.bot.stop()
        self.discord.calls.clear()
        self.start()

    def report(self):
        """The bot posts a report, and its details are kept."""
        pdf = self.write(os.path.join(self.dir, "review.pdf"), "%PDF-")
        message = self.bot.post_report("Test Cavern: 1 boss killed.", pdf, "nonce-1")
        self.bot.store.save(self.detail, message)
        return message["id"]

    def answers(self): return [(c, t) for c, t in self.discord.sent() if "damage in the last" in t]

    def test_a_report_a_reply_and_the_thread(self):
        self.connect()
        self.assertEqual(self.discord.identify["intents"], 1 | 1 << 9 | 1 << 15)
        report = self.report()
        body = self.discord.called("POST", f"/channels/{CHANNEL}/messages")[0]
        self.assertEqual((body["file"], body["nonce"], body["enforce_nonce"]), (("review.pdf", b"%PDF-"), "nonce-1", True))
        self.discord.says("Why did Brakka die?", reply_to=report)
        self.until(lambda: self.answers(), "an answer")
        self.assertEqual(self.answers(), [(report, "Brakka took 900 damage in the last 15 seconds.")])
        self.until(lambda: any("I answered in" in t for _, t in self.discord.sent()), "the pointer")
        self.assertTrue(self.discord.called("POST", f"/channels/{report}/typing"))
        self.discord.says("And then?", channel=report)    # nobody mentions the bot
        self.until(lambda: len(self.answers()) == 2, "the second answer")
        self.assertIn("Brakka took 900 damage", self.prompts[1])
        self.discord.says("Hello all")
        self.discord.says("hi", channel=OTHER, mentions=[APP])
        time.sleep(0.5)
        self.assertEqual(len(self.prompts), 2)
        for _, path, sent in self.discord.calls:
            if path.endswith("/messages") and sent:
                self.assertEqual(sent["allowed_mentions"]["parse"], [])

    def test_a_mention(self):
        self.connect()
        report = self.report()
        self.discord.says(f"<@{APP}> why did Brakka die?", mentions=[APP])
        self.until(lambda: self.answers())
        self.assertEqual(self.answers()[0][0], report)
        self.assertNotIn(str(APP), self.prompts[0])

    def test_a_reply_to_a_report_from_the_webhook(self):
        self.connect()
        old = self.discord.message("Old run", HOOK, files=["old.pdf"], robot=True)
        old["webhook_id"] = str(HOOK)
        self.discord.says("What happened here?", reply_to=old["id"])
        self.until(lambda: (CHANNEL, bot.GONE) in self.discord.sent())

    def test_a_correction(self):
        self.connect()
        report = self.report()
        self.replies = [change()]
        self.discord.says("No, Swipe hits 4 enemies", reply_to=report)
        self.until(lambda: any("Rule change" in t for _, t in self.discord.sent()))
        body = next(b for b in self.discord.called("POST", f"/channels/{report}/messages") if b.get("components"))
        ids = [b["custom_id"] for b in body["components"][0]["components"]]
        self.assertEqual([i.rsplit(":", 1)[0] for i in ids], ["wrr:approve", "wrr:reject"])
        shown = next(m for m in self.discord.messages if "Rule change" in m["content"])
        shown["components"] = body["components"]
        self.restart()    # the buttons still work after it
        self.connect()
        self.discord.clicks(shown, ids[0], ANNA)
        self.until(lambda: self.discord.called("POST", "/callback"))
        said = self.discord.called("POST", "/callback")[0]
        self.assertEqual((said["type"], said["data"]["content"], said["data"]["flags"]), (4, bot.NOT_OWNER, 64))
        swipe = lambda: rules.for_spec(rules.load()[0], "druid", "bear")[0]["values"]["targets"]
        self.assertEqual(swipe(), "3 enemies")
        self.discord.clicks(shown, ids[0], OWNER)
        self.until(lambda: self.discord.called("PATCH", "/@original"))
        edit = self.discord.called("PATCH", "/@original")[0]
        self.assertIn("Approved", edit["content"])
        self.assertEqual(edit["components"], [])
        self.assertEqual(swipe(), "4 enemies")
        self.discord.clicks(shown, ids[1], OWNER)    # too late
        self.until(lambda: self.discord.called("POST", "/click-token"))
        self.assertIn("already approved", self.discord.called("POST", "/click-token")[0]["content"])
        self.assertEqual(swipe(), "4 enemies")

    def test_review(self):
        self.connect()
        self.until(lambda: self.discord.called("PUT", f"/guilds/{GUILD}/commands"))
        self.assertEqual([c["name"] for c in self.discord.called("PUT", "/commands")[0]], ["review", "stats"])
        self.discord.interaction(2, ANNA, {"id": "77", "name": "review", "type": 1, "guild_id": str(GUILD)})
        self.until(lambda: self.discord.called("PATCH", "/@original"))
        self.assertIn("Reviewing your latest run, Test Cavern", self.discord.called("PATCH", "/@original")[0]["content"])
        self.config_["claude_api_key"] = ""
        self.discord.interaction(2, ANNA, {"id": "77", "name": "review", "type": 1, "guild_id": str(GUILD)})
        self.until(lambda: len(self.discord.called("POST", "/callback")) == 2)
        said = self.discord.called("POST", "/callback")[1]["data"]
        self.assertIn("needs a Claude API key", said["content"])
        self.assertEqual(said["flags"], 64)

    def test_stats(self):
        self.connect()
        self.until(lambda: self.discord.called("PUT", "/commands"))
        self.config_["claude_api_key"] = ""    # not needed for this
        self.discord.interaction(2, ANNA, {"id": "78", "name": "stats", "type": 1, "guild_id": str(GUILD)})
        self.until(lambda: self.discord.called("PATCH", "/@original"))
        self.assertEqual(self.discord.called("PATCH", "/@original")[0]["content"], trends.NO_RUNS)
        self.bot.stats = lambda player: f"asked about {player}"
        self.discord.interaction(2, ANNA, {"id": "79", "name": "stats", "type": 1, "guild_id": str(GUILD),
                                           "options": [{"name": "player", "type": 3, "value": "Fenna"}]})
        self.until(lambda: len(self.discord.called("PATCH", "/@original")) == 2)
        self.assertEqual(self.discord.called("PATCH", "/@original")[1]["content"], "asked about Fenna")
        self.discord.interaction(2, ANNA, {"id": "80", "name": "stats", "type": 1, "guild_id": str(GUILD)}, channel_id=str(OTHER),
                                 channel=self.discord.channel(OTHER))
        self.until(lambda: any(c.get("type") == 4 for c in self.discord.called("POST", "/callback")))
        said = [c for c in self.discord.called("POST", "/callback") if c.get("type") == 4][0]["data"]
        self.assertEqual((said["content"], said["flags"]), (f"Use this in <#{CHANNEL}>.", 64))

    def test_review_in_another_channel(self):
        self.connect()
        self.until(lambda: self.discord.called("PUT", "/commands"))
        self.bot.request_review = lambda: self.fail("not from there")
        self.discord.interaction(2, ANNA, {"id": "77", "name": "review", "type": 1, "guild_id": str(GUILD)}, channel_id=str(OTHER),
                                 channel=self.discord.channel(OTHER))
        self.until(lambda: self.discord.called("POST", "/callback"))
        said = self.discord.called("POST", "/callback")[0]["data"]
        self.assertEqual((said["content"], said["flags"]), (f"Use this in <#{CHANNEL}>.", 64))

    def test_a_message_from_another_server(self):
        self.connect()
        self.report()
        m = self.discord.message(f"<@{APP}> why did Brakka die?", mentions=[APP])
        self.discord.dispatch("MESSAGE_CREATE", {**m, "guild_id": str(GUILD + 500)})
        time.sleep(0.5)
        self.assertEqual((self.prompts, self.bot.jobs), ([], []))
        self.discord.says(f"<@{APP}> why did Brakka die?", mentions=[APP])
        self.until(lambda: self.answers())

    def test_who_may_approve(self):
        person = lambda id, state="accepted", role="admin": mock.Mock(
            id=id, membership_state=library.TeamMembershipState[state], role=library.TeamMemberRole[role])
        self.assertEqual(link.owners(mock.Mock(team=None, owner=mock.Mock(id=1))), {1})
        team = mock.Mock(owner_id=1, members=[person(2), person(3, role="developer"), person(4, role="read_only"), person(5, "invited")])
        self.assertEqual(link.owners(mock.Mock(team=team)), {1, 2, 3})

    def test_catching_up(self):
        self.connect()
        report = self.report()
        self.discord.says("Why did Brakka die?", reply_to=report)
        self.until(lambda: self.answers())
        self.restart()
        missed = self.discord.message("One more?", channel=report)
        self.discord.message("Not for the bot")
        self.connect()
        self.until(lambda: len(self.answers()) == 2)
        time.sleep(0.3)
        self.assertEqual((len(self.prompts), len(self.answers())), (2, 2))
        self.assertIn(int(missed["id"]), self.bot.state["handled"])

    def test_the_connection_comes_back(self):
        self.connect()
        states, real = [], self.bot.set_status

        def record(state, *args, **more):    # it can be back within milliseconds, too fast to see from outside
            states.append(state)
            real(state, *args, **more)
        self.bot.set_status = record
        self.discord.drop()
        self.until(lambda: "lost" in states, "noticing it")
        self.until(lambda: "connected" in states[states.index("lost"):] and self.bot.connected, "connecting again")
        self.assertEqual(self.told, [])

    def test_problems_are_not_retried(self):
        for code, says in ((4014, link.NO_INTENT), (4004, link.BAD_TOKEN)):
            self.discord.close_code = code
            self.start()
            self.bot.start()
            self.until(lambda: self.bot.status["state"] == "problem")
            self.assertEqual((self.bot.status["text"], self.told[-1]), (says, says))
            self.discord.calls.clear()
            time.sleep(0.3)
            self.assertEqual(self.discord.calls, [])
            self.assertFalse(self.bot.ready())
            self.bot.stop()

    def test_a_token_discord_does_not_know(self):
        self.discord.fail["GET/users/@me"] = 401
        self.bot.start()
        self.until(lambda: self.bot.status["state"] == "problem")
        self.assertEqual(self.bot.status["text"], link.BAD_TOKEN)

    def test_not_invited_and_missing_permissions(self):
        self.discord.member = False
        self.bot.start()
        self.until(lambda: self.bot.status["state"] == "problem")
        self.assertEqual(self.bot.status["text"], link.NOT_INVITED)
        self.discord.permissions &= ~(1 << 35)
        self.discord.dispatch("GUILD_CREATE", self.discord.guild())
        self.until(lambda: "Create Public Threads" in self.bot.status["text"])
        self.discord.dispatch("GUILD_ROLE_UPDATE", {"guild_id": str(GUILD), "role": {**self.discord.guild()["roles"][0], "permissions": str(NEEDED)}})
        self.until(lambda: self.bot.connected, "noticing the permission")

    def test_posting_a_report_that_fails(self):
        self.connect()
        pdf = self.write(os.path.join(self.dir, "review.pdf"), "%PDF-")
        self.discord.fail["POSTmessages"] = 403
        with self.assertRaises(bot.NotSent):
            self.bot.post_report("Hi", pdf, "n1")
        self.discord.fail["POSTmessages"] = "drop"
        since = time.time()
        with self.assertRaises(bot.Unsure):
            self.bot.post_report("Hi", pdf, "n2")
        self.discord.fail.clear()
        found = self.bot.find_report(pdf, since)
        self.assertIn(str(found["id"]), [m["id"] for m in self.discord.messages if m["attachments"]])
        self.assertIsNone(self.bot.find_report("other.pdf", since))

    def test_nothing_secret_in_the_log(self):
        self.discord.fail["GET/users/@me"] = 500
        self.connect_quietly()
        self.discord.fail.clear()
        self.until(lambda: self.bot.connected)
        self.discord.fail["POSTmessages"] = 403
        with self.assertRaises(bot.NotSent) as e:
            self.bot.post_report("Hi", self.write(os.path.join(self.dir, "review.pdf"), "%PDF-"), "n1")
        text = " ".join(self.log) + str(e.exception) + self.read(bot.status_file(self.data)) + " ".join(self.told)
        for secret in (TOKEN, "very-secret", SECRET, KEY, self.dir):
            self.assertNotIn(secret, text)
        self.assertGreater(len(self.log), 0)

    def connect_quietly(self):
        self.bot.start()
        self.until(lambda: self.discord.called("GET", "/users/@me"))

    def test_everything_is_there(self): self.assertEqual(link.self_check(), library.__version__)


if __name__ == "__main__":
    unittest.main()
