"""The Discord bot: which messages are for it, the queue of questions, the limits and the rule changes that wait for a yes.

Everything here works without discord.py. link.py is the only part that knows it; it calls hello(), receive() and so on, and
does what this module asks. Three threads meet here: the one of the connection, the one that answers, and the watcher's
when it posts a report. The lock guards what is remembered in bot.json. Nothing here ever raises into the watcher.
"""
import base64
import binascii
import dataclasses
import datetime
import logging
import os
import re
import secrets
import threading
import time

from . import answers, details, history, process, rules, trends, writer

log = logging.getLogger("wrr")
DAY = 86400
MOST_WAITING = 10        # questions in the queue
STARTING = 30            # seconds a report waits for a bot that is still connecting
REMEMBER = 1000          # message ids that were dealt with; more than a day of them
PROPOSALS = 50
MOST_UNSENT = 20         # answers that are kept until Discord takes them
RESEND = 60              # seconds until those are tried again, longer every time
LIMIT = 1900             # characters in one message

# What the bot says. Everything else it posts comes from answers.py.
FAILED = "I couldn't come up with an answer I trust, so I'd rather not guess. Try asking it another way."
GONE = f"I don't have the details of that run. I only keep them for the last {details.KEEP} runs, starting with version 1.1.0."
NO_RUNS = "I don't have any runs to look at yet. Once the next review is posted, ask away."
HELP = "I can help with your dungeon and raid runs. Ask me why someone died, what happened on a pull or who cast what. If a rule in a " \
       "review is wrong, tell me what it should be."
FULL = "I've got a lot of questions waiting. Give me a few minutes, then ask again."
PAUSED = "I'm paused right now. I'll answer when reviews are resumed."
OFF = "Questions are turned off right now."
DECLINED = "Claude declined to answer that. Try asking it another way."
NO_KEY = "I can't answer questions yet. The app needs a Claude API key for that. Whoever runs it can add one in Settings."
NO_CREDIT = "I can't answer questions right now: {}. I'll be back once that's fixed."
NOT_OWNER = "Only the bot's owner can approve or reject rule changes."


def token_app(token):
    """The application id in a bot token, or "". It is the first part of every token."""
    try:
        first = token.split(".")[0]
        found = base64.urlsafe_b64decode(first + "=" * (-len(first) % 4)).decode("ascii")
        return found if re.fullmatch(r"\d{15,22}", found) else ""
    except (binascii.Error, ValueError):
        return ""


# View Channels, Send Messages, Attach Files, Read Message History, Create Public Threads, Send Messages in Threads.
NEEDED = {"view_channel": (10, "View Channel"), "send_messages": (11, "Send Messages"), "attach_files": (15, "Attach Files"),
          "read_message_history": (16, "Read Message History"), "create_public_threads": (35, "Create Public Threads"),
          "send_messages_in_threads": (38, "Send Messages in Threads")}


def invite(app, guild=0):
    bits = sum(1 << bit for bit, _ in NEEDED.values())
    return f"https://discord.com/oauth2/authorize?client_id={app}&scope=bot+applications.commands&permissions={bits}" + \
        (f"&guild_id={guild}" if guild else "")


def status_file(folder): return os.path.join(folder, "bot-status.json")


def read_status(folder):
    """What the running app last said about its bot: {"state", "text", "app", "guild"}."""
    try:
        found = {"state": "off", "text": "", "app": "", "guild": 0} | history.read_json(status_file(folder))
        return found if isinstance(found["text"], str) and re.fullmatch(r"\d*", str(found["app"])) else {**found, "text": "", "app": ""}
    except (OSError, ValueError, TypeError):
        return {"state": "off", "text": "", "app": "", "guild": 0}


class NotSent(Exception):
    """Discord certainly did not take it. Safe to print."""


class Unsure(Exception):
    """It may or may not have arrived. Safe to print."""


@dataclasses.dataclass(frozen=True)
class Message:
    """A Discord message, as far as it matters here."""
    id: int
    author: int
    name: str
    text: str                    # without the mention of the bot
    channel: int                 # the channel or thread it is in
    at: float
    parent: int = 0              # the channel a thread belongs to
    machine: bool = False        # by a bot or a webhook
    mentioned: bool = False
    reply_to: int = 0            # the message it answers
    reply_to_me: bool = False
    reply_to_report: bool = False    # that message has a PDF, from the bot or our webhook
    old_thread: bool = False     # in a thread that the bot made or that is under a report


@dataclasses.dataclass
class Job:
    message: Message
    run: str
    direct: bool                 # they asked the bot, and did not just talk in the thread
    tries: int = 0


class Bot:
    def __init__(self, config, folder, gate, notify=lambda text: None, make_link=None, ask=None, now=time.time,
                 paused=lambda: False, request_review=lambda: None):
        """ask: stands in for writer.Claude in tests. request_review: asks the watcher for a review on behalf of Discord."""
        self.config, self.folder, self.gate, self.notify = config, folder, gate, notify
        self.ask, self.now, self.paused, self.request_review = ask, now, paused, request_review
        self.store = details.Store(folder)
        self.lock = threading.RLock()
        self.file = os.path.join(folder, "bot.json")
        self.state = self._read()
        self.jobs, self.waiting = [], set()      # waiting: ids of the messages in jobs
        self.more = False                        # catch_up() had more than fits in the queue
        self.told_full = self.told_paused = False
        self.resend_at, self.resend_wait = 0, RESEND    # when to try the answers again that could not be posted
        self.stopping = threading.Event()
        self.status = {"state": "connecting", "text": "connecting", "app": token_app(config["discord_bot_token"]), "guild": 0}
        self.channel, self.owners = 0, frozenset()
        self.began = time.monotonic()
        self.reviewed = threading.Event()        # the watcher looked for a run after /review
        self.review_result = "none", ""
        if make_link is None:
            from . import link
            make_link = link.Link
        self.link = make_link(self)
        self.thread = threading.Thread(target=self._work, name="bot answers", daemon=True)

    # bot.json: since = questions from before this are not for us; handled = message ids that were dealt with;
    #           asked = the questions of today; proposals = rule changes, by id; told_gone = threads that were told;
    #           trouble = {"kind", "at"}: people were told that the Claude API can't be used, and it hasn't worked since;
    #           unsent = answers that Discord did not take yet, see _post(). A part is taken out before it is sent.

    def _read(self):
        fresh = {"since": self.now(), "handled": [], "asked": {"day": "", "ids": [], "told": False}, "proposals": {},
                 "told_gone": [], "trouble": {}, "unsent": []}
        try:
            state = history.read_json(self.file)
            if not _all_answers(state.setdefault("unsent", [])):
                log.warning("answers in bot.json that were not posted yet are damaged; they are left out")
                state["unsent"] = []
            if type(state["since"]) in (int, float) and all(type(state[k]) is type(fresh[k]) for k in fresh if k != "since") \
                    and state["asked"].keys() == fresh["asked"].keys():
                return state
            log.warning("bot.json is damaged; starting again from now")
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            log.warning("bot.json can't be used; starting again from now")
        try:    # right away, or questions asked before the first answer would not count after a restart
            history.write_json(self.file, fresh)
        except OSError:
            pass
        return fresh

    def _save(self): history.write_json(self.file, self.state)

    # starting and stopping

    def start(self):
        if self.has_key and self.state["trouble"].get("kind") == "nokey":
            self._works()
        self._publish()
        self.thread.start()
        self.link.start()

    def stop(self):
        """Never takes long. What was not answered is found again by catch_up() after the next start."""
        self.stopping.set()
        self.link.stop()
        if self.thread.ident:
            self.thread.join(10)
        self.status = {**self.status, "state": "off", "text": ""}
        self._publish()

    # what link.py reports. Called from its thread.

    def set_status(self, state, text, app="", guild=0):
        """state: "connecting", "connected", "lost" or "problem". text: what to do about it, for a problem."""
        if self.stopping.is_set():
            return
        new = {"state": state, "text": text, "app": app or self.status["app"], "guild": guild or self.status["guild"]}
        if new == self.status:
            return
        old, self.status = self.status, new
        log.info("bot: %s", text)
        if state == "problem" and text != old["text"]:
            self.notify(text)
        elif state == "connected" and old["state"] == "problem":
            self.notify("The Discord bot is connected now.")
        self._publish()

    def _publish(self):
        try:
            history.write_json(status_file(self.folder), self.status)
        except OSError:
            pass

    @property
    def connected(self): return self.status["state"] == "connected" and not self.stopping.is_set()

    def hello(self, channel, owners, app, guild):
        """The connection is up and the channel can be used."""
        self.channel, self.owners = channel, frozenset(owners)
        self.resend_at, self.resend_wait = 0, RESEND
        self.set_status("connected", "connected", app, guild)

    # which messages are for the bot

    def route(self, m):
        """Returns (what, run id, direct). what: "ask", "gone", "none" (there are no runs yet), or "" for not our business."""
        nothing = "", "", False
        if m.machine or not any(c.isalnum() for c in m.text) and not m.mentioned:
            return nothing
        if self.channel not in (m.channel, m.parent):
            return nothing
        runs = self.store.runs()
        if m.parent == self.channel:    # a thread has the id of the message it was made from
            run = next((r for r, (messages, threads) in runs.items() if m.channel in messages + threads), None)
            if run:
                return "ask", run, m.mentioned or m.reply_to_me
            return ("gone", "", m.mentioned) if m.old_thread else nothing
        if m.reply_to:
            run = next((r for r, (messages, _) in runs.items() if m.reply_to in messages), None)
            if run:
                return "ask", run, True
            if m.reply_to_report:
                return "gone", "", True
        if m.mentioned:
            return ("ask", next(iter(runs)), True) if runs else ("none", "", True)
        return nothing

    def receive(self, m, late=False):
        """A message, straight from Discord or, when late, from catch_up(). Returns False if there is no room for it."""
        with self.lock:
            if self.stopping.is_set() or m.id in self.waiting or m.id in self.state["handled"]:
                return True
            what, run, direct = self.route(m)
            if not what:
                return True
            if what == "gone" and not direct:    # people talk on in the thread of an old run; saying it once is enough
                if m.channel in self.state["told_gone"]:
                    return True
                self.state["told_gone"] = self.state["told_gone"][-100:] + [m.channel]
            if what != "ask":
                self._handled(m.id)
                self.link.notice(m, GONE if what == "gone" else NO_RUNS)
                return True
            if len(self.jobs) >= MOST_WAITING:
                if late:
                    return False
                self._handled(m.id)
                if not self.told_full:
                    self.told_full = True
                    self.link.notice(m, FULL)
                return True
            self.jobs.append(Job(m, run, direct))
            self.waiting.add(m.id)
            if self.paused() and not self.told_paused:
                self.told_paused = True
                self.link.notice(m, PAUSED)
            return True

    def catch_up_from(self):
        """The time from which messages may have been missed."""
        return max(self.state["since"], self.now() - DAY)

    def catch_up(self, messages):
        """Everything said since then, after connecting. What was dealt with is known by its id."""
        self.more = False
        for m in sorted(messages, key=lambda m: m.id):
            if m.at >= self.catch_up_from() and not self.receive(m, late=True):
                self.more = True    # asked for again once the queue is empty
                return

    def _handled(self, id):
        with self.lock:
            self.waiting.discard(id)
            if id not in self.state["handled"]:
                self.state["handled"] = (self.state["handled"] + [id])[-REMEMBER:]
                self._save()

    # answering. Reports go first: a question waits for a report, and is cut short and asked again when one starts.

    def _free(self): return self.gate.free() and not self.paused()

    def _work(self):
        while not self.stopping.wait(0.3):
            try:
                if not self.paused():
                    self.told_paused = False
                self._resend()
                if not self.jobs:
                    self.told_full = False
                    if self.more and self.connected:
                        self.more = False
                        self.link.look_back()
                elif self.connected and self._free():
                    job = self.jobs[0]
                    if self._do(job):
                        self._handled(job.message.id)
                        self.jobs.remove(job)
            except Exception as e:
                log.error("bot: unexpected error: %s", _where(e))
                self.stopping.wait(5)
                if self.jobs and self.jobs[0].tries > 2:
                    job = self.jobs.pop(0)
                    self.waiting.discard(job.message.id)
                    self.state["handled"].append(job.message.id)    # also when the disk is full

    def _do(self, job):
        """Returns False if the question has to wait and be taken up again."""
        m = job.message
        if self.now() - m.at > DAY:    # it waited through a long pause
            return True
        if not self.has_key:
            return self._post(job, m.channel, NO_KEY) if self.tell_trouble("nokey") else True
        detail = self.store.load(job.run)
        if not detail:
            return self._post(job, m.channel, GONE)
        allowed, last = self._count(m.id)
        if not allowed:
            if last:
                self._post(job, m.channel, last)
            return True
        job.tries += 1
        try:
            place = self._place(m, detail)
            with self.link.typing(place):
                kind, found = self._ask(job, detail)
        except process.Interrupted:
            job.tries -= 1
            log.info("bot: a question waits until the report is done")
            return False
        except (NotSent, Unsure) as e:
            log.warning("bot: %s", e)
            self.stopping.wait(5)
            return job.tries > 2
        except writer.WriterError as e:
            log.warning("bot: %s", e)
            if e.kind == "refused":
                return self._post(job, place, DECLINED)
            if e.kind not in writer.LASTING:
                return self._post(job, place, f"I can't answer right now: {e}. Try again in a bit.")
            if not self.tell_trouble(e.kind):
                return True
            self.notify(f"The bot can't answer questions: {e}. Check the API key in Settings and your account at platform.claude.com.")
            return self._post(job, place, NO_CREDIT.format(e))
        self._works()
        if kind == "other":
            return self._post(job, place, HELP) if job.direct else True
        buttons = ""
        if kind == "change":
            buttons, found = self._propose(found, m)
        text = found if buttons else FAILED if kind == "failed" else plain(found)
        return self._post(job, place, text, buttons, keep=True)

    def _place(self, m, detail):
        """The thread the answer goes in."""
        if m.parent:
            return m.channel
        name = f"{detail['dungeon']}, {detail['short_date']}"[:100]
        if detail["messages"]:
            report = m.reply_to if m.reply_to in detail["messages"] else detail["messages"][-1]
            try:
                return self.link.thread(report, name)
            except NotSent as e:    # someone deleted the report
                log.warning("bot: no thread under the report: %s", e)
        thread = self.link.thread(m.id, name)
        self.store.add_thread(detail["run_id"], thread)
        return thread

    def _ask(self, job, detail):
        m, said, context = job.message, "", []
        if m.parent:
            earlier = self.link.context(m.channel, m.id)
            context = [(x.name, x.text) for x in earlier]
            said = "\n".join(x.text for x in earlier if x.author == m.author)
        log.info("bot: answering a question about run %s", job.run)
        claude = self.ask or writer.Claude("discord")    # never the owner's own login for what other people ask
        try:
            return answers.ask(detail, m.text or "What can you tell me about this run?", m.name, self.config, claude, said, context,
                               lambda text: log.info("bot: %s", text), lambda: self.stopping.is_set() or not self._free())
        finally:
            if not self.ask and claude.usage.calls:
                log.info("bot: Claude API: %s", claude.usage)

    def _post(self, job, channel, text, buttons="", keep=False):
        """Marks the question as dealt with before anything goes out, so no crash can make the bot say it twice.

        keep: this answer cost something. When Discord certainly did not take it, it waits in bot.json for _resend().
        """
        m = job.message
        parts = [{"channel": channel, "text": part, "reply_to": m.id if channel == m.channel else 0, "buttons": ""} for part in split(text)]
        parts[-1]["buttons"] = buttons
        if channel not in (m.channel, m.id):    # it is in a thread that may be far up in the channel
            parts.append({"channel": m.channel, "text": f"I answered in <#{channel}>.", "reply_to": m.id, "buttons": ""})
        answer = {"at": m.at, "parts": parts}
        with self.lock:
            if keep:
                self.state["unsent"] = self.state["unsent"][1 - MOST_UNSENT:] + [answer]
            self._handled(m.id)
        for wait in (2, 10, None):
            if self._send(answer, keep) or wait is None or self.stopping.wait(wait):
                break
        return True

    def _send(self, answer, keep=True):
        """Posts what is left of an answer. Returns False if that did not work and can safely be tried again."""
        while answer["parts"]:
            part, *rest = answer["parts"]
            try:
                self._left(answer, rest, keep)    # first, because from here on nobody can tell whether it arrived
            except OSError as e:
                log.warning("bot: an answer waits, bot.json can't be written (%s)", type(e).__name__)
                self._left(answer, [part, *rest], keep, save=False)
                return False
            try:
                self.link.send(part["channel"], part["text"], part["reply_to"], part["buttons"])
            except Unsure as e:
                log.warning("bot: an answer may not have arrived: %s", e)
            except NotSent as e:
                log.warning("bot: an answer could not be posted: %s", e)
                self._left(answer, [part, *rest], keep)
                return False
        return True

    def _left(self, answer, parts, keep, save=True):
        with self.lock:
            answer["parts"] = parts
            if keep:
                self.state["unsent"] = [a for a in self.state["unsent"] if a is not answer] + [answer] * bool(parts)
                if save:
                    self._save()

    def _resend(self):
        """Tries the answers again that Discord did not take. After a day nobody needs them anymore."""
        if not self.state["unsent"] or not self.connected or self.paused() or self.now() < self.resend_at:
            return
        self.resend_at, self.resend_wait = self.now() + self.resend_wait, min(2 * self.resend_wait, 3600)
        with self.lock:
            self.state["unsent"] = [a for a in self.state["unsent"] if self.now() - a["at"] <= DAY]
            self._save()
        for answer in list(self.state["unsent"]):
            if self.stopping.is_set():
                return
            self._send(answer)

    # trouble with the Claude API that lasts: said once, not for every question

    @property
    def has_key(self): return bool(self.config["claude_api_key"])

    def tell_trouble(self, kind):
        """Should people be told about this? Trouble that lasts is only news once a day. Also for the watcher."""
        if kind not in writer.LASTING:
            return True
        with self.lock:
            known = self.state["trouble"]
            if known.get("kind") == kind and self.now() - known.get("at", 0) < DAY:
                return False
            self.state["trouble"] = {"kind": kind, "at": self.now()}
            self._save()
            return True

    def _works(self):
        with self.lock:
            if self.state["trouble"]:
                self.state["trouble"] = {}
                self._save()

    # the limit for a day

    def _count(self, id):
        """Returns (may it be answered, what to say if not). A question that is taken up again counts once."""
        most, today = self.config["bot_questions_per_day"], datetime.datetime.fromtimestamp(self.now()).date().isoformat()
        with self.lock:
            asked = self.state["asked"]
            if asked["day"] != today:
                asked = self.state["asked"] = {"day": today, "ids": [], "told": False}
            if id in asked["ids"]:
                return True, ""
            if len(asked["ids"]) < most:
                asked["ids"].append(id)
                self._save()
                return True, ""
            told, asked["told"] = asked["told"], True
            self._save()
            return False, "" if told else "That's all the questions I can take today. I'll be back after midnight." if most else OFF

    # rule changes

    def _propose(self, change, m):
        """Returns (id for the buttons, text)."""
        id = secrets.token_hex(8)
        text = proposal_text(change)
        with self.lock:
            kept = list(self.state["proposals"].items())[-(PROPOSALS - 1):]
            self.state["proposals"] = dict(kept) | {id: {**change, "text": text, "status": "pending", "at": self.now()}}
            self._save()
        log.info("bot: proposed a change to rule %s", change["rule"]["id"])
        return id, text

    def decide(self, id, approve, user):
        """A click on a button. Returns (new text of the message or None, what to tell only the one who clicked or "")."""
        if user not in self.owners:
            return None, NOT_OWNER
        with self.lock:
            p = self.state["proposals"].get(id)
            if not p:
                return None, "This one is too old. Tell me again what the rule should be."
            if p["status"] != "pending":
                return f"{p['text']}\n\n{OUTCOME[p['status']]}", f"This change was already {p['status']}." \
                    if p["status"] != "outdated" else "This change is out of date."
            if approve:
                now, _ = rules.find(p["rule"]["id"])
                if now == p["rule"]:    # the app stopped after writing it, before remembering that
                    status = "approved"
                elif now != p["before"]:
                    status = "outdated"
                else:
                    try:
                        rules.put(p["rule"], p["scope"])
                    except rules.RuleError as e:
                        return None, f"I couldn't save the rule: {e}."
                    except OSError as e:
                        return None, f"I couldn't save the rule ({type(e).__name__}). Check that the rules folder isn't read-only."
                    status = "approved"
            else:
                status = "rejected"
            p["status"] = status
            self._save()
        log.info("bot: the change to rule %s was %s", p["rule"]["id"], status)
        return f"{p['text']}\n\n{OUTCOME[status]}", ""

    # the watcher's side

    def ready(self):
        """Can it post a report now? A bot that just started gets a moment."""
        while self.status["state"] == "connecting" and time.monotonic() - self.began < STARTING and not self.stopping.wait(0.1):
            pass
        return self.connected

    def stuck(self):
        """Is it offline until someone changes something?"""
        return self.status["state"] == "problem"

    def post_report(self, text, file, nonce):
        """Returns {"id", "channel"}. Raises NotSent or Unsure."""
        return self.link.send_report(text, file, nonce)

    def find_report(self, file, since):
        """Looks for a report that may have been posted, by its file name. Returns the same, or None. Raises NotSent or Unsure."""
        known = {id for messages, _ in self.store.runs().values() for id in messages}
        return self.link.find_report(os.path.basename(file), since, known)

    # /stats

    def stats(self, player=""):
        """Numbers over many runs. They come from the history, not from Claude, so this needs no API key and counts for nothing."""
        try:
            return trends.stats(trends.Archive(self.folder, self.config["database_url"]), self.now(), player)
        except Exception as e:
            log.warning("bot: /stats failed: %s", e if isinstance(e, trends.Unreachable) else _where(e))
            return "I couldn't read the run history just now. Try again in a minute."

    # /review

    def no_review(self):
        """Why /review can't be used right now, or ""."""
        if not self.has_key:
            return "I can't start a review yet. The app needs a Claude API key for that. Whoever runs it can add one in Settings."
        if not self.config["bot_questions_per_day"]:
            return "Questions and /review are turned off right now."
        return "Reviews are paused right now. Try again when they're resumed." if self.paused() else ""

    def review(self, id):
        """Asks the watcher for a review of the latest run. Returns what to answer."""
        allowed, last = self._count(id)
        if not allowed:
            return last or "I've reached my limit for today. Try again after midnight."
        self.reviewed.clear()
        self.request_review()
        if not self.reviewed.wait(8):    # the watcher is busy
            return "Got it. I'm finishing another review first, then I'll start on your latest run."
        what, name = self.review_result
        if what == "none":
            return "I couldn't find a dungeon or raid run in the combat logs."
        if what == "waiting":
            return f"The review of your latest run, {name}, is already on its way."
        text = f"Reviewing your latest run, {name}. It'll be here in a few minutes."
        if self.state["trouble"].get("kind", "nokey") != "nokey":
            text += " Heads up: the Claude API wasn't working last time. If the review doesn't show up, that's why."
        return text

    def review_found(self, what, name):
        """The watcher looked. what: "queued", "waiting" (it was going to review that run anyway) or "none"."""
        self.review_result = what, name
        self.reviewed.set()


OUTCOME = {"approved": "**Approved.** The new rule applies from the next review.",
           "rejected": "**Rejected.** The rule stays as it is.",
           "outdated": "**Out of date.** The rule changed after this was suggested, so nothing was saved. Tell me again what it should be."}


def proposal_text(change):
    """The old and the new rule in plain words. Everything that is saved is shown."""
    def show(rule):
        text = [plain(rule["text"])]
        if rule["spells"]:
            text.append(f"Spells: {plain(', '.join(rule['spells']))}")
        if rule["values"]:
            text.append("Numbers: " + plain(", ".join(f"{name.replace('-', ' ')} {value}" for name, value in rule["values"].items())))
        text.append("Status: " + ("confirmed" if rule["status"] == "confirmed" else "not confirmed, so reviews will only raise it as a question"))
        return "\n".join(f"> {line}" for line in text)

    old, new = change["before"], change["rule"]
    text = f"**Rule change: {new['id']}**\n" if old else f"**New rule: {new['id']}**\nFor: {change['scope'].replace('-', ' ')}\n"
    end = f"Suggested:\n{show(new)}\nThe bot's owner can approve or reject this."
    if old:    # its text comes from a file, so it can have any length. Cut, because the buttons need all of it in one message.
        shown, room = show(old), LIMIT - len(text) - len(end) - max(map(len, OUTCOME.values())) - 20
        text += f"Now:\n{shown if len(shown) <= room else shown[:room].rstrip(chr(92)) + '...'}\n"
    return text + end


def plain(text):
    """Text for a Discord message by someone else: Markdown shows as it was typed, and links are left out."""
    text = answers.LINK.sub("(link)", " ".join(text.split()))
    return re.sub(r"([\\*_`~|<>\[\]]|^[#-])", r"\\\1", text)


def _all_answers(found):
    shape = {"channel": int, "text": str, "reply_to": int, "buttons": str}
    return isinstance(found, list) and all(
        isinstance(a, dict) and type(a.get("at")) in (int, float) and isinstance(a.get("parts"), list) and all(
            isinstance(p, dict) and p.keys() == shape.keys() and all(type(p[k]) is t for k, t in shape.items()) for p in a["parts"])
        for a in found)


def split(text, limit=LIMIT):
    """Parts that fit in a message, cut between sentences or words where possible."""
    parts = []
    while len(text) > limit:
        cut = max(text.rfind(". ", 0, limit), text.rfind("\n", 0, limit))
        cut = cut + 1 if cut > limit // 3 else text.rfind(" ", 0, limit)
        cut = cut if cut > 0 else limit
        parts.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    return parts + [text] if text else parts


def _where(error):
    from . import service
    return service.describe(error)
