"""The tray app. Controller holds all the logic and knows nothing about the screen; run() ties it to a real icon."""
import dataclasses
import logging
import os
import threading
import time

from . import __version__, bot, client, config, desktop, history, process, rules, service, settings, update

log = logging.getLogger("wrr")
TITLE = "WoW run reports"
TRY_AGAIN = 300          # seconds before a watcher that crashed is started again
DAY, HOUR = 86400, 3600
INSTALLING = 600         # how long the installer gets to stop us before it counts as failed


@dataclasses.dataclass(frozen=True)
class View:
    """Everything the icon and the menu show."""
    state: str           # "watching", "writing", "problem" or "paused"; with a server "connected", "warning" or "offline"
    headline: str
    last: str
    paused: bool
    update: str          # text of the update menu item
    can_update: bool
    bot: str             # one line about the Discord bot

    @property
    def tooltip(self): return f"{TITLE}: {self.headline}"[:127]


class Controller:
    def __init__(self, lock, notify, make_service=service.Service, now=time.time, launch=desktop.launch, make_bot=bot.Bot):
        self.lock, self.notify, self.make_service, self.make_bot = lock, notify, make_service, make_bot
        self.make_client = client.Client
        self.bot_problem = ""                # why there is no bot, although there should be one
        self.now, self.launch = now, launch
        self.dir = os.path.dirname(lock.path)
        self.service = self.bot = None
        self.gate = service.Gate()
        self.crash = self.told_crash = self.setting_problem = ""
        self.quitting = threading.Event()
        self.nudge = threading.Event()       # ends the wait after a crash
        self.thread = threading.Thread(target=self._work, name="watcher", daemon=True)
        self.window = None                   # the process of the settings window
        self.updating = ""                   # what an update is doing right now
        self.update_lock = threading.Lock()
        self.update_file = os.path.join(self.dir, "update.json")
        self.update_info = self._read_update_info()

    # the watcher's thread

    def _work(self):
        service.clear_request(self.dir, "stop")    # left over from before; who waits for us to stop asks again
        while not self.quitting.is_set():
            try:
                if not self._watch_once():
                    self.quitting.set()
            except BaseException as e:    # whatever it is, the icon has to show it
                self.crash = service.describe(e)
                log.error("the watcher stopped unexpectedly: %s", self.crash)
                if self.crash != self.told_crash:    # once is enough if it keeps happening
                    self.told_crash = self.crash
                    self.notify("Something went wrong. Trying again in five minutes.")
                self._wait_after_crash()

    def _watch_once(self):
        """Returns True if it should be started again, with the settings as they are then."""
        try:
            found = config.load()
            self.setting_problem = "" if found["discord_webhook_url"] or found["server"] else \
                "no Discord webhook is set, open Settings"
        except config.ConfigError as e:
            log.error("settings: %s", e)
            self.setting_problem = str(e).rstrip(".") + "; open Settings"
            return self._wait_for_settings()
        self._use_folder(found["data_dir"])
        # With a server in the settings, the reviews are made there: this PC copies its logs and shows how the server is doing.
        make = self.make_client if found["server"] else self.make_service
        self.service = make(found, toast=self.notify, gate=self.gate)
        if self.quitting.is_set():    # quit() may have come before there was a service to stop
            return False
        self.crash = ""
        if not found["server"]:
            self._start_bot(found)
        try:
            return self.service.watch(self._restart)
        finally:
            self._stop_bot()

    def _start_bot(self, found):
        """The bot is an extra. Whatever is wrong with it, the reviews go on and the webhook posts them."""
        self.bot_problem = ""
        try:
            os.path.exists(bot.status_file(self.dir)) and os.remove(bot.status_file(self.dir))
            if found["discord_bot_token"] and found["discord_webhook_url"]:
                self.bot = self.make_bot(found, self.dir, self.gate, self.notify, paused=lambda: service.is_paused(self.dir),
                                         request_review=self.review_from_discord)
                self.bot.start()
                self.service.bot = self.bot
        except Exception as e:
            self.bot, self.bot_problem = None, "The bot couldn't start. Open the log for details."
            log.error("bot: %s", service.describe(e))

    def _stop_bot(self):
        found, self.bot = self.bot, None
        if found:
            try:
                found.stop()
            except Exception as e:
                log.error("bot: %s", service.describe(e))

    def _restart(self):
        """Only happens when running from source, after a git pull."""
        self._stop_bot()    # or two of them would answer
        self.lock.release()
        self.launch("tray")

    def _use_folder(self, folder):
        """The data folder in config.json can change while the program runs, and the lock belongs to the folder."""
        if os.path.abspath(folder) == os.path.abspath(self.dir):
            return
        lock = service.Lock(folder)
        if not lock.take():
            raise RuntimeError("another watcher uses this data folder")
        self.lock.release()
        self.lock, self.dir = lock, folder

    def _wait_for_settings(self):
        while not self._told_to_stop():
            if service.clear_request(self.dir, "reload"):
                return True
            self.quitting.wait(1)
        return False

    def _wait_after_crash(self):
        end = self.now() + TRY_AGAIN
        while self.now() < end and not self.nudge.is_set():
            if self._told_to_stop():
                self.quitting.set()
                return
            self.nudge.wait(1)
        self.nudge.clear()

    def _told_to_stop(self):
        return self.quitting.is_set() or service.clear_request(self.dir, "stop")

    # what the icon and the menu show

    def view(self):
        s, entry = self.service, self.gate.current
        paused = service.is_paused(self.dir)
        problem = self._problem(s)
        if self.crash or not self.thread.is_alive() and not self.quitting.is_set():
            state, headline = "problem", problem
        elif self.quitting.is_set():
            state, headline = "paused", "stopping"
        elif entry:
            state, headline = "writing", f"writing the review for {service.plain(entry['name'])}"
        elif self.remote() and not problem:
            state, headline = s.link if not paused else ("paused", "paused, logs are not copied")
            return View(state, headline, s.last, paused, *self._update_item(entry), s.server_last or "Server: no news yet")
        elif problem:
            state, headline = "problem", problem
        elif paused:
            state, headline = "paused", "paused, new runs are saved for later"
        else:
            state, headline = "watching", "watching for finished runs"
        return View(state, headline, self._last(s), paused, *self._update_item(entry), self._bot_line())

    def remote(self): return isinstance(self.service, client.Client)

    def _problem(self, s):
        if self.crash:
            return f"stopped unexpectedly ({self.crash}), restarting soon"
        if not self.thread.is_alive():
            return "not running, quit and reopen the app"
        if self.setting_problem:
            return self.setting_problem
        if s and s.folder_missing:
            return "can't open the combat log folder"
        if s and s.trouble:
            return f"unexpected error ({s.trouble}), see the log"
        late = next((q for q in list(s.state["queue"]) if q["told"]), None) if s else None
        return f"the review for {service.plain(late['name'])} is late, see the log" if late else ""

    def _last(self, s):
        last = s and s.state.get("last")
        if not last:
            return "Last review: none yet"
        at = time.strftime("%b %d %H:%M", time.localtime(last["at"]))
        return f"Last review: {last['what']}, {service.plain(last['name'])}, {at}"

    def _bot_line(self):
        found = self.bot
        if not found:
            return "Discord bot: needs attention" if self.bot_problem else "Discord bot: off"
        if found.connected and not found.has_key:
            return "Discord bot: only posting reviews"
        return "Discord bot: " + {"connected": "connected", "problem": "needs attention", "lost": "reconnecting"}.get(
            found.status["state"], "connecting")

    def _update_item(self, writing):
        if not config.FROZEN:
            return "Updates: run git pull", False
        if self.updating:
            return self.updating, False
        version = self._available()
        if version and writing:
            return f"Update available: {version} (after this review)", False
        return (f"Update available: {version}, install now" if version else "Check for updates"), True

    def menu(self, view):
        """[(text, action or None)], with None for a line between items. The first one is also what a click does."""
        if self.remote():
            return [
                (view.headline[:1].upper() + view.headline[1:], self.say_status), None,
                ("Copy logs now", self.review), (view.last, None), ("On the server: " + view.bot, None), None,
                ("Settings", self.open_settings), ("Log", self.open_log), None,
                ("Resume" if view.paused else "Pause", self.toggle_pause),
                (view.update, self.update_clicked if view.can_update else None), None,
                (f"Quit {TITLE} {__version__}", self.quit)]
        return [
            (view.headline[:1].upper() + view.headline[1:], self.say_status), None,
            ("Review latest run now", self.review), (view.last, None), (view.bot, self.say_bot), None,
            ("Settings", self.open_settings), ("Rules folder", self.open_rules), ("Log", self.open_log), None,
            ("Resume" if view.paused else "Pause", self.toggle_pause),
            (view.update, self.update_clicked if view.can_update else None), None,
            (f"Quit {TITLE} {__version__}", self.quit)]

    # what the menu items do. They run on the icon's own thread, so none of them may take long.

    def say_status(self):
        view = self.view()
        self.notify(f"{view.headline[:1].upper()}{view.headline[1:]}.\n{view.last}")

    def say_bot(self):
        found = self.bot
        if not found:
            self.notify(self.bot_problem or "The Discord bot is off. To let friends ask questions about a run, add a bot token in Settings.")
        elif found.status["state"] == "problem":
            self.notify(found.status["text"])
        elif found.connected and not found.has_key:
            self.notify("The Discord bot is connected and posts your reviews. To let it answer questions, add a Claude API key in Settings.")
        elif found.connected:
            self.notify("The Discord bot is connected. Reply to a review or mention the bot to ask about a run.")
        else:
            self.notify("The Discord bot isn't connected right now. It keeps trying. Reviews are posted either way.")

    def review(self):
        service.make_request(self.dir, "run-now")
        self.nudge.set()

    def review_from_discord(self): service.make_request(self.dir, "run-now-discord")

    def open_settings(self):
        if not self.window or self.window.poll() is not None:
            self.window = self.launch("settings", "--tell", self.dir)

    def open_rules(self):
        rules.prepare_own()
        desktop.open_path(rules.OWN)

    def open_log(self): desktop.open_path(os.path.join(self.dir, "wrr.log"))

    def toggle_pause(self):
        on = not service.is_paused(self.dir)
        service.set_paused(self.dir, on)
        log.info("paused" if on else "resumed")

    def quit(self):
        self.quitting.set()
        self.nudge.set()
        if self.service:
            self.service.stopping.set()

    def close(self):
        """Waits for the watcher to finish what cannot be cut short, such as a message that is on its way to Discord."""
        self.quit()
        self.thread.join(180)
        if self.window and self.window.poll() is None:
            process.stop(self.window)

    # updates

    def _read_update_info(self):
        """checked = when we last asked; version = a newer one, or ""; told = the version the user was told about;
        installing = the version whose installer was started, or ""."""
        info = {"checked": 0, "version": "", "told": "", "installing": ""}
        try:
            found = history.read_json(self.update_file)
            found = info | found
            if type(found["checked"]) in (int, float) and all(isinstance(found[k], str) for k in info if k != "checked"):
                info = found
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return info

    def _available(self):
        found = update.number(self.update_info["version"])
        return self.update_info["version"] if found and found > update.number(__version__) else ""

    def update_due(self):
        age = self.now() - self.update_info["checked"]
        return config.FROZEN and not self.updating and not 0 <= age < DAY

    def check_update(self, by_hand=False):
        """Returns False if GitHub could not be asked. Only says so when the user wanted to know."""
        if not self.update_lock.acquire(blocking=False):
            return False
        try:
            self.updating = "Checking for updates..."
            info = dict(self.update_info)
            try:
                info.update(version=update.newer(), checked=self.now())
                failure = ""
            except update.UpdateError as e:
                failure = str(e)
                log.info("no update check: %s", e)
                info["checked"] = self.now() - DAY + HOUR    # try again in an hour
            version = info["version"]
            if by_hand and failure:
                self.notify(f"Could not check for updates: {failure}.")
            elif by_hand and not version:
                self.notify(f"You're up to date (version {__version__}).")
            elif version and (by_hand or info["told"] != version):
                self.notify(f"Version {version} is available. Right-click the tray icon to install it.")
                info["told"] = version
            self._save_update_info(info)
            return not failure
        finally:
            self.updating = ""
            self.update_lock.release()

    def _save_update_info(self, info):
        self.update_info = info
        try:
            history.write_json(self.update_file, info)
        except OSError as e:
            log.warning("what is known about updates could not be saved (%s)", type(e).__name__)

    def tell_failed_update(self):
        """An installer that breaks off puts the old version back and starts it. Nobody saw that happen."""
        version = self.update_info["installing"]
        if not version or self.updating:
            return
        self._save_update_info(self.update_info | {"installing": ""})
        if update.number(version) and update.number(version) > update.number(__version__):
            log.error("the update to %s broke off", version)
            self.notify(f"The update to {version} failed. You're still on {__version__}. "
                        "Right-click the tray icon to try again.")

    def update_clicked(self):
        job = self.install_update if self._available() else lambda: self.check_update(by_hand=True)
        threading.Thread(target=job, name="update", daemon=True).start()

    def install_update(self):
        """The installer stops this program. If that does not happen, everything goes on as before."""
        if not self.update_lock.acquire(blocking=False):
            return
        try:
            version = self._available()
            self.updating = f"Downloading {version}..."
            installer = update.download(version, self._update_folder())
            self.gate.hold(True)
            self.updating = f"Installing {version} after this review..."
            while self.gate.current and not self.quitting.is_set():
                self.quitting.wait(1)
            if self.quitting.is_set():
                return
            log.info("installing version %s", version)
            self.updating = f"Installing {version}..."
            self._save_update_info(self.update_info | {"installing": version})
            running, end = update.start(installer), self.now() + INSTALLING
            while running.poll() is None and self.now() < end:
                if self.quitting.wait(1):
                    return
            if self.quitting.wait(5):    # an installer that is done has stopped us, or has failed
                return
            raise update.UpdateError("the installer did not finish")
        except update.UpdateError as e:
            log.warning("update: %s", e)
            self._save_update_info(self.update_info | {"installing": ""})
            self.notify(f"The update failed: {e}. You're still on the current version.")
        except Exception as e:
            log.error("update: %s", service.describe(e))
            self._save_update_info(self.update_info | {"installing": ""})
            self.notify("The update failed. You're still on the current version.")
        finally:
            self.gate.hold(False)
            self.updating = ""
            self.update_lock.release()

    def _update_folder(self): return os.path.join(config.HOME, "updates")

    def tidy(self):
        """Removes the installer of the last update. It may still be running; then the next start does it."""
        update.clear(self._update_folder())


def run(lock):
    """Shows the icon until the user quits or another program asks us to stop."""
    import pystray

    from . import icons

    pictures = {state: icons.draw(state) for state in ("watching", "writing", "problem", "paused", "connected", "warning", "offline")}
    icon = pystray.Icon("wow-run-reports", pictures["watching"], TITLE)

    def notify(text):
        log.info("notification: %s", text)
        try:
            icon.notify(text[:250], TITLE)
        except Exception as e:    # no icon yet, or no notification area
            log.warning("the notification could not be shown (%s)", type(e).__name__)

    controller = Controller(lock, notify)

    def item(entry):
        if entry is None:
            return pystray.Menu.SEPARATOR
        text, action = entry
        # An & would underline the next letter.
        return pystray.MenuItem(text.replace("&", "&&"), (lambda icon, item: guarded(action)) if action else None,
                                enabled=action is not None, default=action == controller.say_status)

    def guarded(action):
        try:
            action()
        except Exception as e:
            log.error("menu: %s", service.describe(e))
            notify("That didn't work. Open the log for details.")

    def refresh(shown):
        """Brings the icon up to date and returns what it shows now."""
        view = controller.view()
        if view != shown:
            icon.menu = pystray.Menu(*map(item, controller.menu(view)))
            icon.title = view.tooltip
            if not shown or view.state != shown.state:
                icon.icon = pictures[view.state]
        if not icon.visible:    # at sign-in the notification area may not be there yet, so this can take a few tries
            icon.visible = True
        return view

    def keep_fresh(icon):
        shown, failed, again = None, "", 24
        controller.thread.start()
        controller.tidy()
        while not controller.quitting.is_set():
            try:
                shown, failed = refresh(shown), ""
                controller.tell_failed_update()
            except Exception as e:
                if failed != service.describe(e):
                    failed = service.describe(e)
                    log.warning("the icon could not be updated: %s", failed)
            if again and desktop.WINDOWS:
                # Windows can be too busy at sign-in to take the icon, and pystray does not notice. Adding it once
                # more does nothing if it is already there.
                again -= 1
                if again % 5 == 0:
                    icon._show()
            if controller.update_due():
                threading.Thread(target=controller.check_update, name="update check", daemon=True).start()
            controller.quitting.wait(1)
        try:
            refresh(shown)
        except Exception:
            pass
        controller.close()
        icon.stop()

    icon.run(setup=keep_fresh)
    controller.close()    # also when the icon ended by itself
