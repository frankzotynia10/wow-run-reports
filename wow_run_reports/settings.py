"""The settings window. It runs as a program of its own, so nothing that goes wrong in it can harm the watcher."""
import os

from . import api, bot, client, config, desktop, service, trends


def current():
    """Returns (settings, what is wrong with the file). A broken file gives the defaults."""
    try:
        return config.load(), ""
    except config.ConfigError as e:
        try:
            return {**config.read(), "discord_webhook_url": ""}, str(e)
        except config.ConfigError:
            return dict(config.DEFAULTS), f"{e} Saving here writes a new one."


def apply(log_dir, webhook, model, sign_in, tell="", token="", key="", per_day="", api_model="", forget=(), database="", server=None):
    """Checks and saves what was filled in. An empty webhook, token, key or database keeps the old one. Returns what is wrong, or "".

    forget: names of settings to empty.
    tell: the data folder of the app that opened the window. With a broken config.json that is not the one in it.
    """
    try:
        data = config.read()
    except config.ConfigError:
        data = dict(config.DEFAULTS)
    folder = log_dir.strip().strip('"').replace("\\", "/")
    if not folder or not os.path.isdir(folder):
        return "That folder doesn't exist."
    data.update(log_dir=folder, claude_model=model.strip(), claude_api_model=api_model.strip() or data["claude_api_model"])
    if webhook.strip():
        if not config.is_webhook(webhook.strip()):
            return "That doesn't look like a Discord webhook URL. It should start with https://discord.com/api/webhooks/"
        data["discord_webhook_url"] = webhook.strip()
    data.update({name: "" for name in forget})
    if token.strip():
        if not config.is_token(token.strip()):
            return "That doesn't look like a bot token. In the Discord Developer Portal, open Bot and click Reset Token to get one."
        data["discord_bot_token"] = token.strip()
    if key.strip():
        if not api.is_key(key.strip()):
            return "That doesn't look like a Claude API key. It should start with sk-ant-api"
        data["claude_api_key"] = key.strip()
    if per_day.strip():
        if not per_day.strip().isascii() or not per_day.strip().isdigit() or int(per_day) > 1000:
            return "Questions per day must be a number from 0 to 1000."
        data["bot_questions_per_day"] = int(per_day)
    if database.strip():
        try:
            trends.parse_url(database)
        except ValueError as e:
            return str(e).replace("database_url", "The database URL") + "."
        data["database_url"] = database.strip()
    if server is not None:
        try:
            server.strip() and client.parse_target(server)
        except ValueError as e:
            return str(e).replace("server must", "The server must") + "."
        data["server"] = server.strip()
    if not data["discord_webhook_url"] and not data["server"]:
        return "Enter your Discord webhook URL."
    try:
        config.save(data)
        desktop.start_at_sign_in(sign_in)
        for folder in {tell, config.default_data(), config.data_dir()}:
            if os.path.isdir(folder):    # otherwise nobody is waiting there
                service.make_request(folder, "reload")
    except config.ConfigError as e:
        return str(e)
    except OSError as e:
        return f"The settings could not be saved ({type(e).__name__})."
    return ""


def bot_state(token, key, status):
    """What the window says about the bot. status: from bot.read_status()."""
    if not token:
        return "Off. With a bot, friends can ask questions about a run and correct the rules."
    if status["state"] == "connected":
        return "Connected." if key else "Connected and posting reviews. Add a Claude API key to let it answer questions."
    return {"problem": status["text"], "lost": "Reconnecting...", "connecting": "Connecting..."}.get(
        status["state"], "Not running. Start the app to connect the bot.")


def invite_link(token, status):
    """The address that adds the bot to a server, or "" without a usable token."""
    app = bot.token_app(token)
    return bot.invite(app, status["guild"] if app == status["app"] else 0) if app else ""


def window(smoke=False, tell=""):
    """smoke: only build the window and close it again, to see that tkinter works in the installed app."""
    import tkinter
    import webbrowser
    from tkinter import filedialog, ttk

    data, problem = current()
    root = tkinter.Tk()
    root.title("WoW run reports settings")
    root.resizable(False, False)
    try:
        root.iconbitmap(os.path.join(config.ROOT, "wow_run_reports", "brand", "app.ico"))
    except tkinter.TclError:    # only Windows takes .ico files
        pass
    frame = ttk.Frame(root, padding=16)
    frame.grid()
    folder, webhook, token, per_day, key, api_model, model, database, server = (tkinter.StringVar(root, v) for v in (
        data["log_dir"], "", "", str(data["bot_questions_per_day"]), "", data["claude_api_model"],
        data["claude_model"], "", data["server"]))
    forget = set()
    sign_in = tkinter.BooleanVar(root, desktop.starts_at_sign_in())
    message = tkinter.StringVar(root, problem)

    def field(row, label, variable, note, **more):
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", padx=(0, 12))
        entry = ttk.Entry(frame, textvariable=variable, width=58, **more)
        entry.grid(row=row, column=1, sticky="ew")
        below = ttk.Label(frame, text=note, foreground="#5d6268", wraplength=430)
        below.grid(row=row + 1, column=1, sticky="w", pady=(0, 10))
        return entry, below

    def hidden(row, label, variable, name, note):
        """A field that never shows what is saved, with a button to remove that."""
        saved = bool(data[name])
        below = field(row, label, variable, "Saved. Leave this blank to keep it." if saved else note, show="\u2022")[1]

        def remove():
            forget.add(name)
            variable.set("")
            below["text"] = "Click Save to remove it."
            button.state(["disabled"])
        button = ttk.Button(frame, text="Remove", command=remove)
        if saved:
            button.grid(row=row, column=2, padx=(8, 0))

    def browse():
        chosen = filedialog.askdirectory(parent=root, initialdir=folder.get(), title="Combat log folder")
        if chosen:
            folder.set(chosen)

    def save(event=None):
        wrong = apply(folder.get(), webhook.get(), model.get(), sign_in.get(), tell, token.get(), key.get(), per_day.get(),
                      api_model.get(), forget, database.get(), server.get())
        message.set(wrong)
        if not wrong:
            root.destroy()

    def status(): return bot.read_status(tell or data.get("data_dir") or config.default_data())

    def show_state():
        state.set("Bot status: " + bot_state(data["discord_bot_token"], data["claude_api_key"], status()))
        root.after(2000, show_state)

    def invite():
        link = invite_link(token.get().strip() or data["discord_bot_token"], status())
        if link:
            webbrowser.open(link)
        else:
            message.set("Paste your bot token first, then click Invite bot.")

    field(0, "Combat log folder", folder, "The Logs folder in your WoW Forever install.")[0].focus()
    ttk.Button(frame, text="Browse...", command=browse).grid(row=0, column=2, padx=(8, 0))
    field(2, "Discord webhook URL", webhook, "Saved. Leave this blank to keep it." if data["discord_webhook_url"]
          else "In Discord: Edit Channel > Integrations > Webhooks.", show="\u2022")
    hidden(4, "Bot token", token, "discord_bot_token", "Optional. In the Discord Developer Portal: your app > Bot > Reset Token.")
    state = tkinter.StringVar(root)
    ttk.Label(frame, textvariable=state, wraplength=430).grid(row=6, column=1, sticky="w", pady=(0, 10))
    ttk.Button(frame, text="Invite bot", command=invite).grid(row=6, column=2, padx=(8, 0), pady=(0, 10), sticky="n")
    field(7, "Bot questions per day", per_day, "The bot stops answering after this many and starts again at midnight.")
    hidden(9, "Claude API key (for the bot)", key, "claude_api_key", "Reviews use your Claude login. Questions in Discord use this key. "
           "Create one at platform.claude.com and set a spend limit there.")
    field(11, "Bot model", api_model, "The Claude model for questions in Discord. Sonnet costs about half as much as Opus.")
    field(13, "Review model", model, "The Claude model for reviews. Leave blank for the default, or type opus, sonnet or haiku.")
    hidden(15, "Database", database, "database_url", "Optional. Where the history of all runs is kept. Blank keeps it in a "
           "file on this PC. For PostgreSQL: postgresql://user:password@host:5432/database")
    field(17, "Server", server, "Optional. If the reviews are made on a server: user@server:/folder for the combat logs. "
          "This PC then only copies its logs there and shows how the server is doing. The settings above are not used.")
    if config.FROZEN:
        ttk.Checkbutton(frame, text="Start when I sign in to Windows", variable=sign_in).grid(row=19, column=1, sticky="w")
    ttk.Label(frame, textvariable=message, wraplength=440).grid(row=20, column=0, columnspan=3, sticky="w", pady=10)
    buttons = ttk.Frame(frame)
    buttons.grid(row=21, column=0, columnspan=3, sticky="e")
    ttk.Button(buttons, text="Save", command=save).grid(row=0, column=0, padx=8)
    ttk.Button(buttons, text="Cancel", command=root.destroy).grid(row=0, column=1)
    root.bind("<Return>", save)
    root.bind("<Escape>", lambda event: root.destroy())
    show_state()
    if smoke:
        root.update()
        root.destroy()
        return
    root.lift()
    root.mainloop()
