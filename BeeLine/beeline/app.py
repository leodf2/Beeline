"""BeeLine window."""
import base64
import os
import queue
import re
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

import cv2

from . import VERSION, classifier, config, macro, patterns, updater, vision, winio
from .config import log

BG = "#fff8e6"
ACCENT = "#f2a900"
DARK = "#3b2f1e"


def to_photo(img_bgr, max_w, max_h):
    h, w = img_bgr.shape[:2]
    k = min(max_w / w, max_h / h, 1.0)
    small = cv2.resize(img_bgr, (max(1, int(w * k)), max(1, int(h * k))), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".png", small)
    return tk.PhotoImage(data=base64.b64encode(buf.tobytes())), k


SHARED_ROUTE = "   - recorded before hive slots (used for every slot)"
OLD_ROUTE = "   - OLD: record again (no camera/arrival check)"


class App:
    def __init__(self):
        self.S = config.Settings()
        macro.HIVE_SLOT = max(1, min(6, int(self.S["hive_slot"])))
        self.lib = vision.Library()
        self.lib.refresh()
        self.events = queue.Queue()
        self.latest_preview = None
        self.bot = macro.Bot(self.S, self.lib, self._status_from_thread, self._preview_from_thread)
        self.recorder = macro.Recorder()
        self.rec_name = None
        self.bag_step = 0
        self.screen = None

        self.root = tk.Tk()
        self.root.title("BeeLine %s" % VERSION)
        self.root.configure(bg=BG)
        self.root.geometry("640x700")
        self.root.minsize(520, 560)
        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        self._style()
        self._build()
        self._build_overlay()

        self.listener = winio.KeyboardListener(self._on_key, self._on_mouse)
        self.listener.start()
        self.root.after(100, self._poll)
        self._first_run_checks()

    # ------------------------------------------------------------ layout
    def _style(self):
        st = ttk.Style(self.root)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure(".", background=BG, foreground=DARK, font=("Segoe UI", 10))
        st.configure("TNotebook", background=BG)
        st.configure("TNotebook.Tab", padding=(14, 6), font=("Segoe UI", 10, "bold"))
        st.map("TNotebook.Tab", background=[("selected", ACCENT)])
        st.configure("Big.TButton", font=("Segoe UI", 12, "bold"), padding=(10, 8))
        st.configure("Title.TLabel", font=("Segoe UI", 16, "bold"))
        st.configure("Hint.TLabel", foreground="#7a6a50", font=("Segoe UI", 9))
        st.configure("TCheckbutton", background=BG)
        st.configure("TRadiobutton", background=BG)
        st.configure("TLabelframe", background=BG)
        st.configure("TLabelframe.Label", background=BG, font=("Segoe UI", 10, "bold"))

    def _build(self):
        nb = ttk.Notebook(self.root)
        nb.pack(fill="both", expand=True, padx=8, pady=8)
        self.nb = nb
        self._tab_home(nb)
        self._tab_fields(nb)
        self._tab_tokens(nb)
        self._tab_settings(nb)
        self._tab_discord(nb)

    def _tab_home(self, nb):
        f = ttk.Frame(nb, padding=12)
        nb.add(f, text="  Home  ")
        ttk.Label(f, text="BeeLine", style="Title.TLabel").pack(anchor="w")
        ttk.Label(f, text="F1 Start   F2 Pause   F3 Stop   (work while Roblox is open)",
                  style="Hint.TLabel").pack(anchor="w", pady=(0, 10))

        row = ttk.Frame(f)
        row.pack(fill="x")
        ttk.Label(row, text="Field:").pack(side="left")
        self.field_var = tk.StringVar(value=self.S["field"])
        self.field_box = ttk.Combobox(row, textvariable=self.field_var, state="readonly", width=24)
        self.field_box.pack(side="left", padx=6)
        self.field_box.bind("<<ComboboxSelected>>", lambda e: self._set("field", self.field_var.get()))
        ttk.Label(row, text="Hive slot:").pack(side="left", padx=(10, 0))
        self.slot_var = tk.StringVar(value=str(macro.HIVE_SLOT))
        slot_box = ttk.Combobox(row, textvariable=self.slot_var, state="readonly", width=3,
                                values=[str(i) for i in range(1, 7)])
        slot_box.pack(side="left", padx=6)
        slot_box.bind("<<ComboboxSelected>>", lambda e: self._set_slot(int(self.slot_var.get())))
        self.tok_var = tk.BooleanVar(value=self.S["collect_tokens"])
        ttk.Checkbutton(row, text="Collect tokens", variable=self.tok_var,
                        command=lambda: self._set("collect_tokens", self.tok_var.get())).pack(side="left", padx=10)

        btns = ttk.Frame(f)
        btns.pack(fill="x", pady=10)
        ttk.Button(btns, text="Start (F1)", style="Big.TButton", command=self.start).pack(side="left", expand=True, fill="x")
        self.pause_btn = ttk.Button(btns, text="Pause (F2)", style="Big.TButton", command=self.pause)
        self.pause_btn.pack(side="left", expand=True, fill="x", padx=6)
        ttk.Button(btns, text="Stop (F3)", style="Big.TButton", command=self.stop).pack(side="left", expand=True, fill="x")

        self.status_var = tk.StringVar(value="Ready.")
        st = tk.Label(f, textvariable=self.status_var, bg="#fff0c2", fg=DARK, anchor="w", justify="left",
                      wraplength=500, font=("Segoe UI", 10), padx=8, pady=6)
        st.pack(fill="x")

        lf = ttk.LabelFrame(f, text="What BeeLine sees (green boxes = tokens)", padding=6)
        lf.pack(fill="both", expand=True, pady=(10, 0))
        self.preview = tk.Label(lf, bg="#222", fg="#bbb", text="The live view shows up here while gathering.")
        self.preview.pack(fill="both", expand=True)
        bottom = ttk.Frame(f)
        bottom.pack(fill="x", pady=(6, 0))
        self.overlay_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(bottom, text="Show status in the corner of the screen", variable=self.overlay_var,
                        command=self._toggle_overlay).pack(side="left")
        ttk.Button(bottom, text="Update BeeLine", command=lambda: self.check_update(quiet=False)).pack(side="right")

    def _tab_fields(self, nb):
        f = ttk.Frame(nb, padding=12)
        nb.add(f, text="  Fields  ")
        self.routes_title = tk.StringVar()
        ttk.Label(f, textvariable=self.routes_title, style="Title.TLabel").pack(anchor="w")
        ttk.Label(f, text="A route is how you walk from your hive to the middle of a field.\n"
                          "You can use the cannon while recording.", style="Hint.TLabel").pack(anchor="w")
        self.route_list = tk.Listbox(f, height=8, font=("Segoe UI", 11), activestyle="none",
                                     selectbackground=ACCENT)
        self.route_list.pack(fill="both", expand=True, pady=8)
        b = ttk.Frame(f)
        b.pack(fill="x")
        ttk.Button(b, text="Record new route", command=self.record_route).pack(side="left")
        ttk.Button(b, text="Record way back", command=self.record_way_back).pack(side="left", padx=(6, 0))
        ttk.Button(b, text="Use selected", command=self._use_selected).pack(side="left", padx=6)
        ttk.Button(b, text="Delete selected", command=self._delete_route).pack(side="left")
        ttk.Button(f, text="Bring in routes from my old BSS Macro", command=self.import_old).pack(anchor="w", pady=10)
        chk = ttk.LabelFrame(f, text="Making routes reliable", padding=8)
        chk.pack(fill="x")
        self.arrive_var = tk.BooleanVar(value=self.S["check_arrival"])
        ttk.Checkbutton(chk, text="Check it really reached the field; if not, reset and try again (up to 2 times)",
                        variable=self.arrive_var, command=lambda: self._set("check_arrival", self.arrive_var.get())).pack(anchor="w")
        ttk.Label(chk, text="Routes recorded with BeeLine 1.6 or newer remember how the start and the field look.\n"
                            "BeeLine turns the camera to match the start, and checks the view at the end.\n"
                            "Tips: turn the camera with , and . or a right-mouse drag (not the arrow keys), keep\n"
                            "the same zoom. Haste makes you walk further, so routes are best done without it.",
                  style="Hint.TLabel", justify="left").pack(anchor="w")
        self._refresh_routes()

    def _tab_tokens(self, nb):
        f = ttk.Frame(nb, padding=12)
        nb.add(f, text="  Tokens  ")
        ttk.Label(f, text="Token detection", style="Title.TLabel").pack(anchor="w")
        ttk.Label(f, text="BeeLine learns what tokens look like from pictures you show it.\n"
                          "1. Stand in your field while tokens are around.\n"
                          "2. Press F7 in Roblox. BeeLine takes a picture and opens it here.\n"
                          "3. LEFT-click each token in the picture.\n"
                          "4. If a flower (or anything else) gets a green box, RIGHT-click it.",
                  style="Hint.TLabel", justify="left").pack(anchor="w", pady=(0, 8))
        b = ttk.Frame(f)
        b.pack(fill="x")
        ttk.Button(b, text="Teach from a screenshot now", command=self.teach).pack(side="left")
        ttk.Button(b, text="Test detection", command=self.test_detection).pack(side="left", padx=6)
        self.review_btn = ttk.Button(b, text="Sort guesses", command=self.open_review)
        self.review_btn.pack(side="left")
        self.count_var = tk.StringVar()
        ttk.Label(f, textvariable=self.count_var).pack(anchor="w", pady=(8, 0))
        self.ai_var = tk.StringVar()
        ttk.Label(f, textvariable=self.ai_var).pack(anchor="w", pady=(0, 8))

        sens = ttk.LabelFrame(f, text="Sensitivity", padding=8)
        sens.pack(fill="x")
        self.sens_var = tk.IntVar(value=self.S["token_sensitivity"])
        tk.Scale(sens, from_=1, to=10, orient="horizontal", variable=self.sens_var, bg=BG, highlightthickness=0,
                 command=lambda v: self._set("token_sensitivity", int(float(v)))).pack(fill="x")
        ttk.Label(sens, text="Lower = only very sure matches.  Higher = catches more, but may chase flowers.",
                  style="Hint.TLabel").pack(anchor="w")
        ttk.Button(f, text="Forget all token pictures", command=self.forget_tokens).pack(anchor="w", pady=10)
        ttk.Button(f, text="Open the pictures folder", command=lambda: os.startfile(config.DATA_DIR)
                   if hasattr(os, "startfile") else None).pack(anchor="w")
        self._refresh_counts()

    def _tab_discord(self, nb):
        f = ttk.Frame(nb, padding=12)
        nb.add(f, text="  Discord  ")
        ttk.Label(f, text="Discord updates", style="Title.TLabel").pack(anchor="w")
        ttk.Label(f, text="BeeLine can post its progress to a Discord channel: started, each round's result\n"
                          "(bag full, tokens grabbed), if it missed the field, and errors, with screenshots.\n\n"
                          "To get a webhook link: in Discord open Server Settings > Integrations > Webhooks >\n"
                          "New Webhook, pick the channel, then Copy Webhook URL and paste it here.",
                  style="Hint.TLabel", justify="left").pack(anchor="w", pady=(0, 8))
        self.hook_var = tk.StringVar(value=self.S["webhook_url"])
        e = ttk.Entry(f, textvariable=self.hook_var, width=70, show="•")
        e.pack(fill="x")
        e.bind("<FocusOut>", lambda ev: self._set("webhook_url", self.hook_var.get().strip()))
        e.bind("<Return>", lambda ev: self._set("webhook_url", self.hook_var.get().strip()))
        self.shot_var = tk.BooleanVar(value=self.S["webhook_screenshots"])
        ttk.Checkbutton(f, text="Include screenshots", variable=self.shot_var,
                        command=lambda: self._set("webhook_screenshots", self.shot_var.get())).pack(anchor="w", pady=6)
        self.report_var = tk.BooleanVar(value=self.S["hourly_reports"])
        ttk.Checkbutton(f, text="Hourly report (time gathering / making honey / travelling, rounds, tokens, chart)",
                        variable=self.report_var,
                        command=lambda: self._set("hourly_reports", self.report_var.get())).pack(anchor="w", pady=(0, 6))
        tb = ttk.Frame(f)
        tb.pack(anchor="w")
        ttk.Button(tb, text="Send a test message", command=self.test_webhook).pack(side="left")
        ttk.Button(tb, text="Send a report now", command=self.report_now).pack(side="left", padx=6)
        ttk.Label(f, text="Keep the link private: anyone who has it can post in that channel.",
                  style="Hint.TLabel").pack(anchor="w", pady=8)

    def test_webhook(self):
        self._set("webhook_url", self.hook_var.get().strip())
        if not self.bot.discord.on:
            messagebox.showinfo("BeeLine", "That doesn't look like a Discord webhook link.\n"
                                           "It should start with https://discord.com/api/webhooks/")
            return
        frame, _ = self._grab_game()
        self.bot.discord.send("Hello from BeeLine! Discord updates are working.", "good", frame)
        self.status("Test message sent. Check your Discord channel.")

    def report_now(self):
        self._set("webhook_url", self.hook_var.get().strip())
        if not self.bot.discord.on:
            messagebox.showinfo("BeeLine", "Paste your Discord webhook link first.")
            return
        title, fields, chart = self.bot.stats.report(period_start=max(self.bot.stats.start, time.time() - 3600))
        self.bot.discord.send("", "info", chart, title=title, fields=fields)
        self.status("Report sent. Check your Discord channel.")

    def _tab_settings(self, nb):
        f = ttk.Frame(nb, padding=12)
        nb.add(f, text="  Settings  ")
        grid = ttk.Frame(f)
        grid.pack(fill="x")
        rows = [
            ("Gather pattern", "pattern", self._pattern_names()),
            ("Your Movement Speed (from Stats)", "move_speed", (10, 80)),
            ("Pattern size (1-10)", "pattern_size", (1, 10)),
            ("Minutes gathering before going home", "gather_minutes", (1, 60)),
            ("Max seconds making honey", "convert_seconds", (10, 900)),
            ("Go home when bag is this % full", "bag_full_percent", (50, 100)),
            ("Seconds to wait after reset", "respawn_seconds", (3, 30)),
            ("Max seconds chasing one token", "token_max_walk_seconds", (1, 10)),
            ("How far tokens may pull you (seconds)", "token_field_radius", (1, 10)),
        ]
        for i, (label, key, rng) in enumerate(rows):
            ttk.Label(grid, text=label).grid(row=i, column=0, sticky="w", pady=4)
            var = tk.StringVar(value=str(self.S[key]))
            if isinstance(rng, list):
                w = ttk.Combobox(grid, textvariable=var, values=rng, state="readonly", width=14)
                w.bind("<<ComboboxSelected>>", lambda e, k=key, v=var: (self._set(k, v.get()), self._show_credit()))
                if key == "pattern":
                    self.pattern_box, self.pattern_var = w, var
            else:
                w = ttk.Spinbox(grid, from_=rng[0], to=rng[1], textvariable=var, width=8,
                                command=lambda k=key, v=var: self._set_num(k, v))
                w.bind("<FocusOut>", lambda e, k=key, v=var: self._set_num(k, v))
                w.bind("<Return>", lambda e, k=key, v=var: self._set_num(k, v))
            w.grid(row=i, column=1, sticky="w", padx=10)
        self.credit_var = tk.StringVar()
        pr = ttk.Frame(f)
        pr.pack(fill="x", pady=(4, 0))
        ttk.Label(pr, textvariable=self.credit_var, style="Hint.TLabel", wraplength=330, justify="left").pack(side="left")
        ttk.Button(pr, text="Import pattern file...", command=self.import_pattern).pack(side="right")
        self._show_credit()
        self.first_var = tk.BooleanVar(value=self.S["convert_first_round"])
        ttk.Checkbutton(f, text="Make honey on the very first round too", variable=self.first_var,
                        command=lambda: self._set("convert_first_round", self.first_var.get())).pack(anchor="w", pady=6)

        bag = ttk.LabelFrame(f, text="Bag full detection (recommended)", padding=8)
        bag.pack(fill="x", pady=6)
        ttk.Label(bag, text="Empty your bag first. In Roblox, put your mouse just inside the RIGHT end of\n"
                            "the pollen bar and press F6. Then the LEFT end, and press F6 again.",
                  style="Hint.TLabel", justify="left").pack(anchor="w")
        self.bag_var = tk.BooleanVar(value=self.S["use_bag_detection"])
        self.bag_label = tk.StringVar()
        ttk.Checkbutton(bag, text="Use bag detection", variable=self.bag_var,
                        command=lambda: self._set("use_bag_detection", self.bag_var.get())).pack(anchor="w")
        ttk.Label(bag, textvariable=self.bag_label).pack(anchor="w")
        self._refresh_bag_label()
        ttk.Label(f, text="Settings and pictures are kept in:\n" + config.DATA_DIR,
                  style="Hint.TLabel", justify="left").pack(anchor="w", pady=10)

    # ------------------------------------------------------------ status overlay
    def _build_overlay(self):
        o = tk.Toplevel(self.root)
        o.overrideredirect(True)
        o.attributes("-topmost", True)
        try:
            o.attributes("-alpha", 0.85)
        except tk.TclError:
            pass
        self.overlay_text = tk.StringVar(value="BeeLine ready")
        tk.Label(o, textvariable=self.overlay_text, bg="#2b2113", fg="#ffd25e", font=("Segoe UI", 10, "bold"),
                 padx=10, pady=4).pack()
        o.update_idletasks()
        o.geometry("+10+%d" % (self.root.winfo_screenheight() - 110))
        self.overlay = o

    def _toggle_overlay(self):
        if self.overlay_var.get():
            self.overlay.deiconify()
        else:
            self.overlay.withdraw()

    # ------------------------------------------------------------ helpers
    def _set(self, key, value):
        self.S[key] = value
        self.S.save()
        if key == "token_sensitivity":
            self.bot.detector.set_sensitivity(value)

    def _set_num(self, key, var):
        try:
            self._set(key, int(float(var.get())))
        except ValueError:
            var.set(str(self.S[key]))

    def status(self, text):
        self.status_var.set(text)
        self.overlay_text.set(text)

    def _status_from_thread(self, text):
        self.events.put(("status", text))

    def _preview_from_thread(self, img):
        self.latest_preview = img

    def _set_slot(self, slot):
        if self.bot.running:
            messagebox.showinfo("BeeLine", "Stop BeeLine first (F3), then change the hive slot.")
            self.slot_var.set(str(macro.HIVE_SLOT))
            return
        macro.HIVE_SLOT = slot
        self._set("hive_slot", slot)
        self._refresh_routes()
        self.status_var.set("Hive slot %d: using the routes recorded for hive %d." % (slot, slot)
                            if self.S["field"] else "Hive slot %d: no routes yet, record one in the Fields tab." % slot)

    def _refresh_routes(self):
        routes = macro.list_routes()
        self.routes_title.set("Your walking routes (hive slot %d)" % macro.HIVE_SLOT)
        self.route_list.delete(0, "end")
        self._route_names = routes
        for r in routes:
            self.route_list.insert("end", r + ("   (in use)" if r == self.S["field"] else "")
                                   + (SHARED_ROUTE if macro.is_shared_route(r) else "")
                                   + ("" if macro.load_snapshot(r, "end") is not None else OLD_ROUTE)
                                   + ("" if macro.has_way_back(r) else "   - no way back yet"))
        self.field_box["values"] = routes
        if self.S["field"] not in routes:
            self._set("field", routes[0] if routes else "")
        self.field_var.set(self.S["field"])

    def _selected_route(self):
        sel = self.route_list.curselection()
        if not sel:
            return None
        return self._route_names[sel[0]]

    def _use_selected(self):
        r = self._selected_route()
        if r:
            self._set("field", r)
            self._refresh_routes()

    def _delete_route(self):
        r = self._selected_route()
        if r and messagebox.askyesno("BeeLine", "Delete the route '%s'?" % r):
            for f in (macro.route_file(r), macro.route_file(r + macro.BACK),
                      macro.snapshot_file(r, "start"), macro.snapshot_file(r, "end")):
                if os.path.exists(f):
                    os.remove(f)
            self._refresh_routes()

    def _refresh_counts(self):
        self.lib.refresh()
        t, n = self.lib.count()
        self.count_var.set("Token pictures learned: %d      'Not a token' pictures: %d" % (t, n))
        ck = self.bot.checker
        self.ai_var.set("AI checker: " + ("learning..." if ck.training else ck.info))
        if hasattr(self, "review_btn") and self.review_btn.winfo_exists():
            self.review_btn.configure(text="Sort guesses (%d)" % len(classifier.review_files()))

    def train_checker(self):
        """Re-train the AI checker in the background with everything taught so far."""
        self.bot.checker.train_async(done=lambda: self.events.put(("trained", None)))
        self._refresh_counts()

    def _refresh_bag_label(self):
        ok = self.S["bag_left"] and self.S["bag_right"]
        if ok and not self.S.get("bag_strip"):
            self.bag_label.set("Set up the old way: press F6 twice again (bag empty) to get the % reading")
        else:
            self.bag_label.set("Set up: yes" if ok else "Set up: not yet")

    def _grab_game(self):
        rect = winio.game_rect()
        if not rect:
            return None, None
        if self.screen is None:
            self.screen = vision.Screen()
        return self.screen.grab(rect), rect

    # ------------------------------------------------------------ actions
    def _pattern_names(self):
        self.pattern_files = patterns.list_patterns()
        return list(self.pattern_files) + list(macro.PATTERNS)

    def _show_credit(self):
        p = self.pattern_files.get(self.S["pattern"])
        if p:
            txt = "%s pattern%s" % (p.name, (" " + p.credit) if p.credit else "")
            if p.field:
                txt += " (made for %s)" % p.field
            self.credit_var.set(txt + ". Uses your Movement Speed to work out distances.")
        else:
            self.credit_var.set("Built-in pattern. 'Pattern size' sets how big it is.")

    def import_pattern(self):
        f = filedialog.askopenfilename(title="Pick a pattern file", filetypes=[("Pattern files", "*.lua"), ("All files", "*.*")])
        if not f:
            return
        try:
            p = patterns.import_pattern(f)
            steps = []
            patterns.Runner(p, self.S["move_speed"], lambda *a: steps.append(a)).run()
        except Exception as e:
            messagebox.showerror("BeeLine", "BeeLine couldn't read that pattern:\n%s" % e)
            return
        self.pattern_box["values"] = self._pattern_names()
        self._set("pattern", p.name)
        self.pattern_var.set(p.name)
        self._show_credit()
        messagebox.showinfo("BeeLine", "Added the pattern '%s'%s and switched to it." %
                            (p.name, (" (" + p.credit + ")") if p.credit else ""))

    def _auto_pick_pattern(self):
        """First time: if a shipped pattern was made for your field, use it."""
        if self.S["pattern_auto_picked"] or self.S["pattern"] in self.pattern_files or not self.S["field"]:
            return
        for p in self.pattern_files.values():
            if p.field and patterns.field_matches(p.field, self.S["field"]):
                self._set("pattern", p.name)
                self.pattern_var.set(p.name)
                self._show_credit()
                self.status("Using the %s pattern for %s (%s). You can change it in Settings."
                            % (p.name, self.S["field"], p.credit))
                break
        self._set("pattern_auto_picked", True)

    def check_update(self, quiet=True):
        """Look for a newer BeeLine zip in Downloads and install it with one click."""
        if self.bot.running or self.recorder.active:
            if not quiet:
                messagebox.showinfo("BeeLine", "Stop the macro first (F3), then update.")
            return
        found = updater.find_update()
        if not found and self.S["online_updates"] and self.S["update_repo"]:
            # nothing in Downloads: ask GitHub in the background so the window doesn't freeze
            def ask():
                ver = updater.online_version(self.S["update_repo"])
                self.events.put(("online", (ver, quiet)))
            threading.Thread(target=ask, daemon=True).start()
            return
        if not found:
            if not quiet:
                self._no_update_msg()
            return
        path, ver = found
        if messagebox.askyesno("BeeLine update", "BeeLine %s is in your %s folder.\n\nUpdate now? "
                               "Your routes, settings and token pictures are kept, and BeeLine restarts."
                               % (ver, os.path.basename(os.path.dirname(path)))):
            self._install(path)

    def _no_update_msg(self):
        messagebox.showinfo("BeeLine", "You have the newest BeeLine (%s).\n\n"
                            "You can also download a new BeeLine.zip into your Downloads folder "
                            "(no need to unzip it) and click Update again." % VERSION)

    def _online_result(self, ver, quiet):
        if not ver:
            if not quiet:
                self._no_update_msg()
            return
        if self.bot.running or not messagebox.askyesno(
                "BeeLine update", "BeeLine %s is available online.\n\nDownload and update now? "
                "Your routes, settings and token pictures are kept, and BeeLine restarts." % ver):
            return
        self.status("Downloading BeeLine %s..." % ver)

        def get():
            try:
                self.events.put(("downloaded", updater.download(self.S["update_repo"])))
            except Exception as e:
                self.events.put(("downloaded", e))
        threading.Thread(target=get, daemon=True).start()

    def _install(self, path):
        if isinstance(path, Exception):
            messagebox.showerror("BeeLine", "The download didn't work:\n%s" % path)
            return
        try:
            updater.apply_update(path)
        except Exception as e:
            log("update failed: %s" % e)
            messagebox.showerror("BeeLine", "The update didn't work:\n%s\n\nYou can still unzip it by hand." % e)
            return
        updater.restart()
        self.quit()

    def _first_run_checks(self):
        if not self.bot.checker.ready and self.lib.count()[0] >= classifier.MIN_YES:
            self.train_checker()
        self._auto_pick_pattern()
        self.root.after(1500, self.check_update)
        if not macro.list_routes():
            old = macro.find_old_routes()
            if old and messagebox.askyesno(
                    "BeeLine", "I found routes from your old BSS Macro. Bring them in so you don't have to record again?"):
                n = macro.import_routes(old)
                self._refresh_routes()
                self.status("Brought in %d route(s). Pick your field on the Home tab." % n)
                self._auto_pick_pattern()

    def start(self):
        if self.recorder.active:
            return
        if self.bot.running:
            return
        if not self.S["field"]:
            messagebox.showinfo("BeeLine", "Record a route first (Fields tab), or bring in your old routes.")
            return
        self.bot.start()

    def pause(self):
        self.bot.toggle_pause()
        self.pause_btn.configure(text="Resume (F2)" if self.bot.paused else "Pause (F2)")

    def stop(self):
        if self.recorder.active:
            self.finish_recording()
        self.bot.stop()
        self.pause_btn.configure(text="Pause (F2)")

    def import_old(self):
        old = macro.find_old_routes()
        if not old:
            d = filedialog.askdirectory(title="Pick the 'paths' folder inside your old BSS Macro folder")
            if not d:
                return
            old = [d]
        n = macro.import_routes(old)
        self._refresh_routes()
        messagebox.showinfo("BeeLine", "Brought in %d route(s)." % n if n else
                            "No new routes found there (they may already be here).")

    def record_way_back(self):
        """BeeLine walks to the field first, then you walk back to your hive while it records."""
        field = self._selected_route() or self.S["field"]
        if self.bot.running or self.recorder.active:
            return
        if not field or not os.path.exists(macro.route_file(field)):
            messagebox.showinfo("BeeLine", "Record the route TO the field first.")
            return
        if not winio.find_game():
            messagebox.showinfo("BeeLine", "Open Bee Swarm Simulator first.")
            return
        if not messagebox.askokcancel(
                "Record the way back", "BeeLine will reset you and walk to %s by itself.\n\n"
                "When it stops and says RECORDING, walk back to your HIVE (stand on the pad where\n"
                "the E 'Make Honey' button shows up), then press F5.\n\n"
                "From then on BeeLine walks home with your pollen instead of resetting." % field):
            return
        self.rec_name = field + macro.BACK
        self.status("Walking to %s... hands off for a moment" % field)

        def go():
            try:
                self.bot.walk_to_field_only(field)
            except Exception as e:
                self.events.put(("status", "Couldn't walk to the field: %s" % e))
                return
            self.recorder.begin()
            self.events.put(("status", "RECORDING the way back. Walk to your hive pad, then press F5."))
        threading.Thread(target=go, daemon=True).start()

    def record_route(self):
        if self.bot.running:
            return
        if not winio.find_game():
            messagebox.showinfo("BeeLine", "Open Bee Swarm Simulator first.")
            return
        name = simpledialog.askstring("Record a route", "Name of the field (for example Pine Tree):",
                                      parent=self.root)
        if not name or not name.strip():
            return
        if not messagebox.askokcancel(
                "Record a route",
                "When you click OK, BeeLine switches to Roblox and resets your character.\n\n"
                "When you appear at your hive, walk to the MIDDLE of the field with W A S D "
                "(Space to jump, E for the cannon). You can turn the camera with , and . or by dragging with the right mouse button.\n\nWhen you get there, press F5."):
            return
        self.rec_name = name.strip()
        self.status("Resetting... get ready to walk!")

        def go():
            winio.activate_game()
            for k in winio.ROUTE_KEYS:
                winio.key_up(k)
            winio.tap("esc")
            time.sleep(0.7)
            winio.tap("r")
            time.sleep(0.7)
            winio.tap("enter")
            time.sleep(float(self.S["respawn_seconds"]))
            # wait until the game picture is still, then remember how the start looks
            # (BeeLine turns the camera to match this before walking the route)
            try:
                scr, rect = vision.Screen(), winio.game_rect()
                prev, calm, end = scr.grab(rect), 0, time.time() + 6
                while time.time() < end and calm < 2:
                    time.sleep(0.3)
                    cur = scr.grab(rect)
                    calm = calm + 1 if vision.frame_change(prev, cur) < 2.5 else 0
                    prev = cur
                macro.save_snapshot(self.rec_name, "start", prev)
            except Exception as e:
                log("start picture not saved: %s" % e)
            self.recorder.begin()
            self.events.put(("status", "RECORDING '%s'. Walk to the middle of the field, then press F5." % self.rec_name))
        threading.Thread(target=go, daemon=True).start()

    def finish_recording(self):
        events = self.recorder.end()
        if not any(d is None or d for _t, d, _k in events):
            self.status("Nothing was recorded. Try again from the Fields tab.")
            return
        macro.save_route(self.rec_name, events)
        if self.rec_name.endswith(macro.BACK):
            self._refresh_routes()
            self.status("Saved the way back from %s. BeeLine will walk home with your pollen now."
                        % self.rec_name[:-len(macro.BACK)])
            return
        frame, _rect = self._grab_game()
        if frame is not None:
            macro.save_snapshot(self.rec_name, "end", frame)   # used to check it really got there
        self._set("field", self.rec_name)
        self._refresh_routes()
        self.status("Saved route '%s'. Press F1 to start farming!" % self.rec_name)

    def bag_point(self):
        frame, rect = self._grab_game()
        if frame is None:
            return
        mx, my = winio.cursor_pos()
        x, y = mx - rect[0], my - rect[1]
        if not (0 <= x < rect[2] and 0 <= y < rect[3]):
            self.status("Put the mouse over the pollen bar in Roblox, then press F6.")
            return
        b, g, r = (int(v) for v in frame[y, x])
        spot = [x / rect[2], y / rect[3], [r, g, b]]
        if self.bag_step == 0:
            self._set("bag_right", spot)
            self.bag_step = 1
            self.status("Got the RIGHT end. Now the LEFT end of the pollen bar, then F6 again.")
        else:
            self._set("bag_left", spot)
            # remember what the whole EMPTY bar looks like, so BeeLine can read it as a %
            from . import bagmeter
            pts = bagmeter.points(self.S["bag_left"], self.S["bag_right"], rect[2], rect[3])
            self._set("bag_strip", bagmeter.sample(frame, pts))
            self._set("use_bag_detection", True)
            self.bag_var.set(True)
            self.bag_step = 0
            self.status("Bag detection is set up and ON. BeeLine now reads the bar as a %.")
        self._refresh_bag_label()

    def teach(self):
        frame, rect = self._grab_game()
        if frame is None:
            messagebox.showinfo("BeeLine", "Open Bee Swarm Simulator first.")
            return
        TeachWindow(self, frame)

    def test_detection(self):
        frame, rect = self._grab_game()
        if frame is None:
            messagebox.showinfo("BeeLine", "Open Bee Swarm Simulator first.")
            return
        TeachWindow(self, frame)

    def open_review(self):
        if not classifier.review_files():
            messagebox.showinfo("BeeLine", "No guesses collected yet.\n\nTeach 2-3 tokens with F7, then let BeeLine farm "
                                "for a while. It saves what it thinks might be tokens, and you can sort them here "
                                "in one go.")
            return
        ReviewWindow(self)

    def forget_tokens(self):
        if messagebox.askyesno("BeeLine", "Forget all token pictures?"):
            vision.Library.forget_all()
            self.bot.checker.reset()
            self._refresh_counts()

    # ------------------------------------------------------------ hotkeys & polling
    def _on_key(self, name, down):
        """Runs on the keyboard thread: keep it tiny."""
        if self.recorder.active and name in winio.ROUTE_KEYS:
            self.recorder.on_key(name, down)
        if down and name in ("F1", "F2", "F3", "F5", "F6", "F7"):
            self.events.put(("key", name))

    def _on_mouse(self, kind, dx, dy):
        """Runs on the input thread: only used while recording a route."""
        if self.recorder.active:
            self.recorder.on_mouse(kind, dx, dy)

    def _poll(self):
        try:
            while True:
                kind, val = self.events.get_nowait()
                if kind == "status":
                    self.status(val)
                elif kind == "key":
                    self._hotkey(val)
                elif kind == "trained":
                    self._refresh_counts()
                elif kind == "online":
                    self._online_result(*val)
                elif kind == "downloaded":
                    self._install(val)
        except queue.Empty:
            pass
        if not self.bot.running and self.pause_btn.cget("text") != "Pause (F2)":
            self.pause_btn.configure(text="Pause (F2)")
        img, self.latest_preview = self.latest_preview, None
        if img is not None:
            photo, _ = to_photo(img, 500, 280)
            self.preview.configure(image=photo, text="")
            self.preview.image = photo
        self.root.after(100, self._poll)

    def _hotkey(self, name):
        if name == "F1":
            self.start()
        elif name == "F2":
            self.pause()
        elif name == "F3":
            self.stop()
        elif not winio.game_is_focused():
            return
        elif name == "F5" and self.recorder.active:
            self.finish_recording()
        elif name == "F6" and not self.bot.running:
            self.bag_point()
        elif name == "F7" and not self.bot.running:
            self.teach()
            self.root.deiconify()
            self.root.lift()

    def quit(self):
        self.bot.stop()
        self.bot.release_all()
        self.listener.stop()
        self.root.destroy()

    def run(self):
        self.root.mainloop()


class ReviewWindow:
    """Sort lots of collected guesses quickly: click the wrong ones, then one button for the rest."""

    COLS, ROWS, THUMB = 10, 5, 72

    def __init__(self, app):
        self.app = app
        self.sorted = 0
        w = self.win = tk.Toplevel(app.root)
        w.title("Sort guesses - BeeLine")
        w.configure(bg=BG)
        w.bind("<Destroy>", lambda e: self._closed() if e.widget is w else None)
        tk.Label(w, text="These are things BeeLine thought might be tokens while farming.\n"
                         "Click a picture once = NOT a token (red).  Twice = token (green).  "
                         "Then press a button below for all the rest.",
                 bg=BG, justify="left", font=("Segoe UI", 10)).pack(anchor="w", padx=8, pady=6)
        self.grid = tk.Frame(w, bg=BG)
        self.grid.pack(padx=8)
        bar = tk.Frame(w, bg=BG)
        bar.pack(fill="x", padx=8, pady=8)
        tk.Button(bar, text="The rest ARE tokens  >", bg="#c9f2c9", font=("Segoe UI", 10, "bold"),
                  command=lambda: self._commit(True)).pack(side="left")
        tk.Button(bar, text="The rest are NOT tokens  >", bg="#f6c6c6", font=("Segoe UI", 10, "bold"),
                  command=lambda: self._commit(False)).pack(side="left", padx=8)
        tk.Button(bar, text="Done", bg=ACCENT, font=("Segoe UI", 10, "bold"), command=w.destroy).pack(side="right")
        self.left_var = tk.StringVar()
        tk.Label(bar, textvariable=self.left_var, bg=BG).pack(side="right", padx=10)
        self._page()

    def _page(self):
        for c in self.grid.winfo_children():
            c.destroy()
        files = classifier.review_files()
        self.left_var.set("%d left to sort" % len(files))
        self.items = []
        if not files:
            tk.Label(self.grid, text="All sorted! Press Done and the AI checker will learn from it.",
                     bg=BG, font=("Segoe UI", 11, "bold")).pack(pady=30)
            return
        # most likely tokens first, so whole pages tend to be all-yes or all-no
        files.sort(key=lambda f: -int(re.findall(r"_(\d+)\.png$", f)[0]) if re.findall(r"_(\d+)\.png$", f) else 0)
        for i, f in enumerate(files[:self.COLS * self.ROWS]):
            img = cv2.imread(f, cv2.IMREAD_COLOR)
            if img is None:
                continue
            big = cv2.resize(img, (self.THUMB, self.THUMB), interpolation=cv2.INTER_NEAREST)
            photo, _ = to_photo(big, self.THUMB, self.THUMB)
            lbl = tk.Label(self.grid, image=photo, bd=4, relief="flat", bg=BG, cursor="hand2")
            lbl.image = photo
            lbl.grid(row=i // self.COLS, column=i % self.COLS, padx=2, pady=2)
            item = {"file": f, "state": None, "label": lbl}
            lbl.bind("<Button-1>", lambda e, it=item: self._toggle(it))
            self.items.append(item)

    def _toggle(self, it):
        it["state"] = {None: False, False: True, True: None}[it["state"]]
        it["label"].configure(bg={None: BG, False: "#e53935", True: "#2e7d32"}[it["state"]])

    def _commit(self, rest_are_tokens):
        for it in self.items:
            yes = rest_are_tokens if it["state"] is None else it["state"]
            classifier.sort_reviewed(it["file"], yes)
            self.sorted += 1
        self._page()
        self.app._refresh_counts()

    def _closed(self):
        if self.sorted:
            self.app.train_checker()


class TeachWindow:
    """Shows a screenshot. BeeLine boxes what it thinks are tokens; you confirm or correct.

    Green box  = BeeLine is sure it's a token.
    Yellow box = BeeLine's guess. Left-click = yes it's a token, right-click = no.
    Click anywhere else to add a token it missed.
    """

    MAYBE = 0.12     # yellow guesses go this far below the normal match bar

    def __init__(self, app, frame):
        self.app = app
        self.frame = frame
        self.size = int(app.S["token_capture_size"]) * frame.shape[0] // 1080 or 40
        self.boxes = []          # (canvas_id, Detection, sure)
        self.busy = False
        self.again = False
        self.negs_saved = False
        self.clicked = []
        self.changed = False
        w = self.win = tk.Toplevel(app.root)
        w.bind("<Destroy>", lambda e: self._closed() if e.widget is w else None)
        w.title("Teach BeeLine")
        w.configure(bg=BG)
        w.attributes("-topmost", True)
        top = tk.Frame(w, bg=BG)
        top.pack(fill="x", padx=8, pady=6)
        self.mode = tk.StringVar(value="token")
        for text, val in (("Teaching tokens", "token"), ("Click my character", "me")):
            tk.Radiobutton(top, text=text, value=val, variable=self.mode, bg=BG,
                           font=("Segoe UI", 10, "bold")).pack(side="left", padx=4)
        tk.Button(top, text="Done", command=w.destroy, bg=ACCENT, font=("Segoe UI", 10, "bold")).pack(side="right")
        self.yes_btn = tk.Button(top, text="All yellow ones are tokens", command=self._accept_all)
        self.yes_btn.pack(side="right", padx=6)
        tk.Label(w, text="Green = sure token.  Yellow = BeeLine's guess: LEFT-click if it's a token, RIGHT-click if not.\n"
                         "Missed a token? LEFT-click it.  Something wrong boxed in green? RIGHT-click it.  "
                         "Mouse wheel = circle size.", bg=BG, justify="left").pack(anchor="w", padx=8)
        self.msg = tk.StringVar(value="Looking for tokens...")
        tk.Label(w, textvariable=self.msg, bg=BG, fg="#a05a00", font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=8)
        self.canvas = tk.Canvas(w, highlightthickness=0, cursor="tcross")
        self.canvas.pack(padx=8, pady=8)
        # the picture is prepared once; boxes are drawn on top, so clicks feel instant
        self.photo, self.k = to_photo(frame, 1100, 650)
        self.canvas.configure(width=self.photo.width(), height=self.photo.height())
        self.canvas.create_image(0, 0, image=self.photo, anchor="nw")
        self.ring = self.canvas.create_oval(0, 0, 0, 0, outline="#ff3b3b", width=2)
        self.canvas.bind("<Motion>", self._motion)
        self.canvas.bind("<Button-1>", lambda e: self._click(e, False))
        self.canvas.bind("<Button-3>", lambda e: self._click(e, True))
        self.canvas.bind("<MouseWheel>", self._wheel)
        self.canvas.bind("<Button-4>", lambda e: self._wheel(e, 120))
        self.canvas.bind("<Button-5>", lambda e: self._wheel(e, -120))
        self._draw_player()
        self.refresh()

    # ---- detection runs in the background so the window never freezes
    def refresh(self):
        if self.busy:
            self.again = True
            return
        self.busy = True
        det = self.app.bot.detector
        det.set_sensitivity(self.app.S["token_sensitivity"])
        sure = det.threshold

        def work():
            self.app.lib.refresh()
            dets = det.detect(self.frame, threshold=sure - self.MAYBE, use_checker=False) if self.app.lib.tokens else []
            if self.app.lib.tokens and not self.negs_saved:
                # look-alikes that scored below even the yellow guesses: in a field these are flowers
                self.negs_saved = True
                low = det.detect(self.frame, threshold=sure - self.MAYBE - 0.15, use_checker=False, guards=False)
                low = [d for d in low if d.score < sure - self.MAYBE]
                avoid = [(d.x, d.y) for d in dets] + self.clicked
                classifier.save_hard_negatives(self.frame, low, avoid, vision.INNER)
                classifier.save_auto_negatives(self.frame, self.size, avoid + [(d.x, d.y) for d in low], count=10)
            try:
                self.win.after(0, lambda: self._show(dets, sure))
            except (tk.TclError, RuntimeError):
                pass
        threading.Thread(target=work, daemon=True).start()

    def _show(self, dets, sure):
        self.busy = False
        if not self.win.winfo_exists():
            return
        for cid, _d, _s in self.boxes:
            self.canvas.delete(cid)
        self.boxes = []
        k = self.k
        for d in dets:
            ok = d.score >= sure and (d.ai is None or d.ai > 0)
            cid = self.canvas.create_rectangle((d.x - d.w) * k, (d.y - d.h) * k, (d.x + d.w) * k, (d.y + d.h) * k,
                                               outline="#00e600" if ok else "#ffd000", width=2)
            self.boxes.append((cid, d, ok))
        n_sure = sum(1 for b in self.boxes if b[2])
        n_maybe = len(self.boxes) - n_sure
        if not self.app.lib.tokens:
            self.msg.set("No tokens learned yet: LEFT-click the middle of a token to start.")
        else:
            self.msg.set("Sure: %d   Guesses to check: %d" % (n_sure, n_maybe))
        self.yes_btn.configure(state="normal" if n_maybe else "disabled")
        self.canvas.tag_raise(self.ring)
        if self.again:
            self.again = False
            self.refresh()

    def _draw_player(self):
        self.canvas.delete("player")
        H, W = self.frame.shape[:2]
        px, py = self.app.bot.detector.player_spot
        x, y = px * W * self.k, py * H * self.k
        self.canvas.create_line(x - 10, y, x + 10, y, fill="#00b4ff", width=2, tags="player")
        self.canvas.create_line(x, y - 10, x, y + 10, fill="#00b4ff", width=2, tags="player")

    # ---- mouse
    def _motion(self, e):
        r = self.size * self.k / 2
        self.canvas.coords(self.ring, e.x - r, e.y - r, e.x + r, e.y + r)

    def _wheel(self, e, delta=None):
        d = delta if delta is not None else e.delta
        self.size = max(12, min(200, self.size + (4 if d > 0 else -4)))
        self._motion(e)

    def _box_at(self, x, y):
        for b in self.boxes:
            d = b[1]
            if abs(x - d.x) <= d.w and abs(y - d.y) <= d.h:
                return b
        return None

    def _closed(self):
        if self.changed:
            self.app.train_checker()     # learn from this session's answers

    def _save(self, x, y, size, positive):
        self.changed = True
        self.clicked.append((int(x), int(y)))
        H = self.frame.shape[0]
        path = vision.Library.save_picture(self.frame, x, y, size, H, positive=positive)
        if path:
            self.app.lib.add_file(path, positive)

    def _mark(self, box, text, colour):
        cid, d, _ok = box
        self.canvas.itemconfigure(cid, outline=colour, dash=(3, 2))
        self.canvas.create_text(d.x * self.k, (d.y - d.h) * self.k - 8, text=text, fill=colour,
                                font=("Segoe UI", 11, "bold"))
        self.boxes.remove(box)

    def _click(self, e, negative):
        x, y = e.x / self.k, e.y / self.k
        H, W = self.frame.shape[:2]
        if self.mode.get() == "me" and not negative:
            self.app.bot.detector.player_spot = (x / W, y / H)
            self.app._set("player_spot", [x / W, y / H])
            self._draw_player()
            self.msg.set("Got it, that's where you stand. Switch back to 'Teaching tokens' to carry on.")
            return
        box = self._box_at(x, y)
        if box is not None:
            d = box[1]
            if negative:
                self._save(d.x, d.y, d.h / vision.INNER, False)
                self._mark(box, "X", "#ff3b3b")
                self.msg.set("OK, BeeLine will ignore things like that.")
            else:
                if not box[2]:      # a guess you confirmed: learn from it
                    self._save(d.x, d.y, d.h / vision.INNER, True)
                self._mark(box, "OK", "#00e600")
                self.msg.set("Thanks! Keep going, or click Done.")
        else:
            self._save(x, y, self.size, not negative)
            self.app._set("token_capture_size", int(self.size * 1080 / H))
            r = self.size * self.k / 2
            self.canvas.create_oval(e.x - r, e.y - r, e.x + r, e.y + r,
                                    outline="#ff3b3b" if negative else "#00e600", width=2, dash=(3, 2))
            self.msg.set("Saved. Looking again with what it just learned...")
        self.app._refresh_counts()
        self.refresh()

    def _accept_all(self):
        for box in [b for b in self.boxes if not b[2]]:
            d = box[1]
            self._save(d.x, d.y, d.h / vision.INNER, True)
            self._mark(box, "OK", "#00e600")
        self.app._refresh_counts()
        self.refresh()


def main():
    log("BeeLine starting, data in " + config.DATA_DIR)
    app = App()
    spot = app.S.get("player_spot")
    if spot:
        app.bot.detector.player_spot = tuple(spot)
    app.run()
