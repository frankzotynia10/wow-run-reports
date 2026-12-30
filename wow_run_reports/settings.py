"""The settings window. It runs as a program of its own, so nothing that goes wrong in it can harm the watcher."""
import os

from . import config, desktop, service


def current():
    """Returns (settings, what is wrong with the file). A broken file gives the defaults."""
    try:
        return config.load(), ""
    except config.ConfigError as e:
        try:
            return {**config.read(), "discord_webhook_url": ""}, str(e)
        except config.ConfigError:
            return dict(config.DEFAULTS), f"{e} Saving here writes a new one."


def apply(log_dir, webhook, model, sign_in, tell=""):
    """Checks and saves what was filled in. An empty webhook keeps the old one. Returns what is wrong, or "".

    tell: the data folder of the app that opened the window. With a broken config.json that is not the one in it.
    """
    try:
        data = config.read()
    except config.ConfigError:
        data = dict(config.DEFAULTS)
    folder = log_dir.strip().strip('"').replace("\\", "/")
    if not folder or not os.path.isdir(folder):
        return "That folder doesn't exist."
    data.update(log_dir=folder, claude_model=model.strip())
    if webhook.strip():
        if not config.is_webhook(webhook.strip()):
            return "That doesn't look like a Discord webhook URL. It should start with https://discord.com/api/webhooks/"
        data["discord_webhook_url"] = webhook.strip()
    if not data["discord_webhook_url"]:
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


def window(smoke=False, tell=""):
    """smoke: only build the window and close it again, to see that tkinter works in the installed app."""
    import tkinter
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
    folder, webhook, model = (tkinter.StringVar(root, v) for v in (data["log_dir"], "", data["claude_model"]))
    sign_in = tkinter.BooleanVar(root, desktop.starts_at_sign_in())
    message = tkinter.StringVar(root, problem)

    def field(row, label, variable, note, **more):
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", padx=(0, 12))
        entry = ttk.Entry(frame, textvariable=variable, width=58, **more)
        entry.grid(row=row, column=1, sticky="ew")
        ttk.Label(frame, text=note, foreground="#5d6268").grid(row=row + 1, column=1, sticky="w", pady=(0, 10))
        return entry

    def browse():
        chosen = filedialog.askdirectory(parent=root, initialdir=folder.get(), title="Combat log folder")
        if chosen:
            folder.set(chosen)

    def save(event=None):
        wrong = apply(folder.get(), webhook.get(), model.get(), sign_in.get(), tell)
        message.set(wrong)
        if not wrong:
            root.destroy()

    field(0, "Combat log folder", folder, "The Logs folder in your WoW Forever install.").focus()
    ttk.Button(frame, text="Browse...", command=browse).grid(row=0, column=2, padx=(8, 0))
    field(2, "Discord webhook", webhook, "A webhook is saved. Leave this blank to keep it." if data["discord_webhook_url"]
          else "In Discord: Edit Channel > Integrations > Webhooks.", show="\u2022")
    field(4, "Claude model", model, "Leave blank to use Claude Code's default.")
    if config.FROZEN:
        ttk.Checkbutton(frame, text="Start when I sign in to Windows", variable=sign_in).grid(row=6, column=1, sticky="w")
    ttk.Label(frame, textvariable=message, wraplength=440).grid(row=7, column=0, columnspan=3, sticky="w", pady=10)
    buttons = ttk.Frame(frame)
    buttons.grid(row=8, column=0, columnspan=3, sticky="e")
    ttk.Button(buttons, text="Save", command=save).grid(row=0, column=0, padx=8)
    ttk.Button(buttons, text="Cancel", command=root.destroy).grid(row=0, column=1)
    root.bind("<Return>", save)
    root.bind("<Escape>", lambda event: root.destroy())
    if smoke:
        root.update()
        root.destroy()
        return
    root.lift()
    root.mainloop()
