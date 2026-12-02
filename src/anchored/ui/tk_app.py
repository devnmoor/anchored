"""Desktop interface (Tk): setup form, a small always-on-top status card, a full-screen alert
over a blurred view of your screen, break timer, and an end-of-session summary."""

from __future__ import annotations

import queue
import random
import sys
import tkinter as tk
import tkinter.font as tkfont
from tkinter import messagebox, ttk
from typing import Any

from anchored.platforms import Platform
from anchored.report import fmt_clock, fmt_latency, fmt_span
from anchored.runner import Runner
from anchored.settings import Settings
from anchored.social import new_room_code
from anchored.styles import STYLES
from anchored.ui import CONTEXTS, PRIORITIES, SetupResult, match_app

# Palette: warm paper + deep teal for the app, deep navy for the alert.
PAPER = "#F6F4EF"
CARD = "#FFFFFF"
INK = "#1E2A32"
MUTED = "#5F6B73"
LINE = "#E4E0D8"
ACCENT = "#2F6F68"
ACCENT_HOVER = "#255952"
GOOD = "#2E7D4F"
WARN = "#9A6412"
NAVY = "#0E1B24"
NAVY_CARD = "#15262F"
NAVY_INK = "#F3F1EA"
NAVY_MUTED = "#A9B4B8"
TEAL_LIGHT = "#7CC4B8"

BREAK_TIPS = [
    "Stand up and stretch your back and shoulders.",
    "Refill your water.",
    "Look at something far away for a minute.",
    "Step outside or open a window.",
    "Take five slow breaths.",
]


def _pick_family(root: tk.Misc) -> str:
    available = set(tkfont.families(root))
    for fam in ("SF Pro Text", "Helvetica Neue", "Segoe UI", "Inter", "Cantarell", "DejaVu Sans"):
        if fam in available:
            return fam
    return tkfont.nametofont("TkDefaultFont").actual("family")


class AnchoredTk:
    def __init__(
        self,
        settings: Settings,
        platform: Platform,
        *,
        demo: bool = False,
        gaze_available: bool = False,
        ai_status: str = "",
        ask_api_key: bool = False,
        problems: list[str] | None = None,
    ) -> None:
        self.settings = settings
        self.platform = platform
        self.demo = demo
        self.gaze_available = gaze_available
        self.ai_status = ai_status
        self.ask_api_key = ask_api_key
        self.problems = problems or []
        self.root = tk.Tk()
        self.root.title("Anchored")
        self.root.configure(bg=PAPER)
        self.family = _pick_family(self.root)
        self._styles()
        self.result: SetupResult | None = None
        self.runner: Runner | None = None
        self.summary: dict[str, Any] | None = None
        self._images: list[Any] = []
        self.alert_win: tk.Toplevel | None = None
        self.alert_data: dict[str, Any] | None = None
        self.break_win: tk.Toplevel | None = None
        self.back_win: tk.Toplevel | None = None
        self._alert_ready = False

    # --- look and feel -----------------------------------------------------------------------

    def f(self, size: int, weight: str = "normal") -> tuple[str, int, str]:
        return (self.family, size, weight)

    def _styles(self) -> None:
        st = ttk.Style(self.root)
        st.theme_use("clam")
        st.configure(".", background=PAPER, foreground=INK, font=self.f(11))
        st.configure("TLabel", background=PAPER, foreground=INK)
        st.configure("Muted.TLabel", foreground=MUTED, font=self.f(10))
        st.configure("Title.TLabel", font=self.f(20, "bold"))
        st.configure("Field.TLabel", font=self.f(11, "bold"))
        st.configure("TCheckbutton", background=PAPER)
        st.configure("TRadiobutton", background=PAPER)
        st.configure("TLabelframe", background=PAPER, bordercolor=LINE)
        st.configure("TLabelframe.Label", background=PAPER, foreground=MUTED, font=self.f(10, "bold"))
        st.configure("TEntry", fieldbackground=CARD, bordercolor=LINE, padding=6)
        st.configure("TCombobox", fieldbackground=CARD, bordercolor=LINE, padding=5)
        st.configure("TSpinbox", fieldbackground=CARD, bordercolor=LINE, padding=5)
        st.configure(
            "Primary.TButton",
            background=ACCENT,
            foreground="white",
            bordercolor=ACCENT,
            focuscolor=ACCENT,
            padding=(18, 10),
            font=self.f(12, "bold"),
        )
        st.map(
            "Primary.TButton",
            background=[("disabled", "#9FB9B5"), ("active", ACCENT_HOVER)],
            foreground=[("disabled", "#EEF3F2")],
        )
        st.configure(
            "Secondary.TButton",
            background=CARD,
            foreground=INK,
            bordercolor=LINE,
            padding=(14, 8),
            font=self.f(11),
        )
        st.map("Secondary.TButton", background=[("active", "#EFEDE7")], foreground=[("disabled", "#A0A7AB")])
        st.configure(
            "Ghost.TButton",
            background=NAVY_CARD,
            foreground=NAVY_INK,
            bordercolor="#3A4C55",
            padding=(16, 10),
            font=self.f(12),
        )
        st.map("Ghost.TButton", background=[("active", "#1E3440")], foreground=[("disabled", "#5E6D73")])

    def _center(self, win: tk.Misc, w: int, h: int) -> None:
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        win.geometry(f"{w}x{h}+{(sw - w) // 2}+{(sh - h) // 3}")

    # --- setup --------------------------------------------------------------------------------

    def setup(self, prefill: dict[str, Any]) -> SetupResult | None:
        root = self.root
        outer = ttk.Frame(root, padding=(28, 22, 28, 18))
        outer.pack(fill="both", expand=True)
        self._setup_frame = outer
        # Footer first, so the button is always visible whatever the window height.
        footer = ttk.Frame(outer)
        footer.pack(side="bottom", fill="x", pady=(10, 0))
        frame = ttk.Frame(outer)
        frame.pack(side="top", fill="both", expand=True)
        frame.columnconfigure(0, weight=1)
        frame.columnconfigure(1, weight=1)
        r = 0

        def grid(widget: tk.Widget, row: int, col: int = 0, span: int = 2, **kw: Any) -> None:
            widget.grid(row=row, column=col, columnspan=span, sticky=kw.pop("sticky", "ew"), **kw)

        def label(text: str, row: int, col: int = 0, span: int = 2, hint: str = "") -> None:
            box = ttk.Frame(frame)
            ttk.Label(box, text=text, style="Field.TLabel").pack(side="left")
            if hint:
                ttk.Label(box, text="  " + hint, style="Muted.TLabel").pack(side="left")
            grid(box, row, col, span, pady=(10, 3))

        grid(ttk.Label(frame, text="Anchored", style="Title.TLabel"), r)
        r += 1
        grid(
            ttk.Label(
                frame,
                text="Set what you're doing. If you drift, Anchored hands you back where you left off.",
                style="Muted.TLabel",
                wraplength=480,
            ),
            r,
            pady=(0, 4),
        )
        r += 1

        goal = tk.StringVar(value=prefill.get("goal") or "")
        label("What are you working on?", r, hint="e.g. finishing the lit review section")
        r += 1
        goal_entry = ttk.Entry(frame, textvariable=goal)
        grid(goal_entry, r)
        r += 1

        min_minutes = self.settings.min_session_minutes
        minutes = tk.StringVar(value=str(int(prefill.get("minutes") or max(25, min_minutes))))
        priority = tk.StringVar(value=prefill.get("priority") or "medium")
        label("Minutes of focus", r, 0, 1, hint=f"min {min_minutes:g}")
        label("How urgent?", r, 1, 1)
        r += 1
        grid(
            ttk.Spinbox(frame, from_=min_minutes, to=480, increment=5, textvariable=minutes, width=8),
            r,
            0,
            1,
            sticky="w",
        )
        radios = ttk.Frame(frame)
        for p in PRIORITIES:
            ttk.Radiobutton(radios, text=p.capitalize(), value=p, variable=priority).pack(
                side="left", padx=(0, 12)
            )
        grid(radios, r, 1, 1, sticky="w")
        r += 1

        open_apps = self.platform.open_apps()
        apps = prefill.get("apps") or []
        main_app = tk.StringVar(value=(match_app(apps[0], open_apps) or apps[0]) if apps else "")
        label("Which app should you be in?", r, hint="must be open now")
        r += 1
        row = ttk.Frame(frame)
        combo = ttk.Combobox(row, textvariable=main_app, values=open_apps)
        combo.pack(side="left", fill="x", expand=True)

        def refresh() -> None:
            combo["values"] = self.platform.open_apps()

        ttk.Button(row, text="Refresh", style="Secondary.TButton", command=refresh).pack(
            side="left", padx=(8, 0)
        )
        grid(row, r)
        r += 1
        extras = tk.StringVar(value=", ".join(apps[1:]))
        label("Also counts as focus", r, hint="optional, comma-separated: Terminal, Preview")
        r += 1
        grid(ttk.Entry(frame, textvariable=extras), r)
        r += 1

        context = tk.StringVar(value=prefill.get("context") or "")
        label("What's it for?", r)
        r += 1
        grid(ttk.Combobox(frame, textvariable=context, values=CONTEXTS), r)
        r += 1

        extras_box = ttk.Labelframe(frame, text="EXTRAS", padding=(12, 6, 12, 10))
        grid(extras_box, r, pady=(14, 0))
        r += 1
        extras_box.columnconfigure(1, weight=1)
        lock = tk.BooleanVar(value=bool(prefill.get("focus_lock")))
        ttk.Checkbutton(
            extras_box,
            text=f"Focus lock: bring me back automatically after {self.settings.lock_grace_seconds:g}s away",
            variable=lock,
        ).grid(row=0, column=0, columnspan=4, sticky="w")
        gaze = tk.BooleanVar(value=bool(prefill.get("gaze")) and self.gaze_available)
        gaze_text = "Webcam presence: notice when I step away from the screen"
        if not self.gaze_available:
            gaze_text += " (pip install 'anchored[gaze]')"
        gaze_cb = ttk.Checkbutton(extras_box, text=gaze_text, variable=gaze)
        gaze_cb.grid(row=1, column=0, columnspan=4, sticky="w", pady=(4, 0))
        if not self.gaze_available:
            gaze_cb.state(["disabled"])
        room = tk.StringVar(value=prefill.get("room") or "")
        name = tk.StringVar(value=prefill.get("name") or self.settings.display_name)
        ttk.Label(extras_box, text="Shared room").grid(row=2, column=0, sticky="w", pady=(10, 0))
        room_entry = ttk.Entry(extras_box, textvariable=room, width=11)
        room_entry.grid(row=2, column=1, sticky="ew", padx=(8, 6), pady=(10, 0))
        new_btn = ttk.Button(
            extras_box, text="New room", style="Secondary.TButton", command=lambda: room.set(new_room_code())
        )
        new_btn.grid(row=2, column=2, columnspan=2, sticky="ew", pady=(10, 0))
        ttk.Label(extras_box, text="Your name").grid(row=3, column=0, sticky="w", pady=(6, 0))
        name_entry = ttk.Entry(extras_box, textvariable=name)
        name_entry.grid(row=3, column=1, columnspan=3, sticky="ew", padx=(8, 0), pady=(6, 0))
        if not self.settings.server_url:
            for w in (room_entry, new_btn, name_entry):
                w.state(["disabled"])
            ttk.Label(
                extras_box,
                text="Set ANCHORED_SERVER_URL to focus alongside friends.",
                style="Muted.TLabel",
            ).grid(row=4, column=0, columnspan=4, sticky="w", pady=(4, 0))

        api_key = tk.StringVar()
        if self.ask_api_key:
            label("OpenAI API key", r, hint="optional, for screen-aware messages; saved on this computer")
            r += 1
            grid(ttk.Entry(frame, textvariable=api_key, show="\u2022"), r)
            r += 1
        status_lines = list(self.problems)
        if self.ai_status and not self.ask_api_key:
            status_lines.append(self.ai_status)
        for line in status_lines:
            colour = WARN if line in self.problems or line.startswith("AI messages off") else MUTED
            grid(
                tk.Label(
                    frame, text=line, fg=colour, bg=PAPER, font=self.f(10), wraplength=480, justify="left"
                ),
                r,
                sticky="w",
                pady=(8, 0),
            )
            r += 1

        error = tk.StringVar()
        tk.Label(
            footer,
            textvariable=error,
            fg=WARN,
            bg=PAPER,
            font=self.f(10, "bold"),
            wraplength=300,
            justify="left",
        ).pack(side="left", anchor="w")

        def start() -> None:
            g = goal.get().strip()
            if not g:
                error.set("Tell Anchored what you're working on.")
                return
            try:
                m = float(minutes.get())
            except ValueError:
                error.set("Minutes must be a number.")
                return
            if m < min_minutes:
                error.set(f"You need to anchor in for at least {min_minutes:g} minutes.")
                return
            current_apps = self.platform.open_apps()
            main = match_app(main_app.get(), current_apps)
            if not main:
                error.set(f"'{main_app.get()}' isn't open right now. Pick an open app.")
                return
            extra = [match_app(a, current_apps) or a.strip() for a in extras.get().split(",") if a.strip()]
            self.result = SetupResult(
                goal=g,
                minutes=m,
                main_app=main,
                extra_apps=extra,
                priority=priority.get(),
                task_context=context.get().strip(),
                focus_lock=lock.get(),
                gaze=gaze.get(),
                room=room.get().strip().upper() if self.settings.server_url else "",
                display_name=name.get().strip(),
                api_key=api_key.get().strip(),
            )
            root.quit()

        ttk.Button(footer, text="Anchor in", style="Primary.TButton", command=start).pack(side="right")
        root.bind("<Return>", lambda _e: start())
        root.protocol("WM_DELETE_WINDOW", root.quit)
        root.update_idletasks()
        w = max(560, outer.winfo_reqwidth())
        h = min(outer.winfo_reqheight() + 8, root.winfo_screenheight() - 80)
        self._center(root, w, h)
        goal_entry.focus_set()
        root.mainloop()
        root.unbind("<Return>")
        return self.result

    # --- session ------------------------------------------------------------------------------

    def run_session(self, runner: Runner) -> dict[str, Any] | None:
        self.runner = runner
        root = self.root
        self._setup_frame.destroy()
        root.minsize(1, 1)
        w, h = 330, 236 if not self.demo else 282
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        root.geometry(f"{w}x{h}+{sw - w - 24}+{sh - h - 72}")
        root.attributes("-topmost", True)
        root.title("Anchored")
        self._build_status()
        root.protocol("WM_DELETE_WINDOW", self._confirm_end)
        runner.start()
        root.after(100, self._poll)
        root.after(250, self._refresh)
        root.mainloop()
        return self.summary

    def _build_status(self) -> None:
        card = tk.Frame(self.root, bg=CARD, highlightbackground=LINE, highlightthickness=1, padx=16, pady=12)
        card.pack(fill="both", expand=True, padx=8, pady=8)
        self.s_goal = tk.Label(card, bg=CARD, fg=MUTED, font=self.f(10), anchor="w")
        self.s_goal.pack(fill="x")
        self.s_time = tk.Label(card, bg=CARD, fg=INK, font=self.f(30, "bold"), anchor="w")
        self.s_time.pack(fill="x")
        row = tk.Frame(card, bg=CARD)
        row.pack(fill="x")
        self.s_dot = tk.Canvas(row, width=10, height=10, bg=CARD, highlightthickness=0)
        self.s_dot.pack(side="left", padx=(0, 6))
        self.s_state = tk.Label(row, bg=CARD, fg=INK, font=self.f(11, "bold"), anchor="w")
        self.s_state.pack(side="left", fill="x")
        self.s_meta = tk.Label(card, bg=CARD, fg=MUTED, font=self.f(10), anchor="w", justify="left")
        self.s_meta.pack(fill="x", pady=(2, 0))
        self.s_notice = tk.Label(
            card, bg=CARD, fg=WARN, font=self.f(9), anchor="w", wraplength=290, justify="left"
        )
        self.s_notice.pack(fill="x")
        buttons = tk.Frame(card, bg=CARD)
        buttons.pack(fill="x", side="bottom", pady=(6, 0))
        self.s_break = ttk.Button(buttons, text="Break", style="Secondary.TButton", command=self._take_break)
        self.s_break.pack(side="left")
        ttk.Button(buttons, text="End", style="Secondary.TButton", command=self._confirm_end).pack(
            side="right"
        )
        if self.demo:
            demo = tk.Frame(card, bg=CARD)
            demo.pack(fill="x", side="bottom", pady=(6, 0))
            tk.Label(demo, text="Demo: frontmost app", bg=CARD, fg=MUTED, font=self.f(9)).pack(side="left")
            var = tk.StringVar(value=self.platform.active_app().name if self.platform.active_app() else "")
            box = ttk.Combobox(
                demo, textvariable=var, values=self.platform.open_apps(), width=14, state="readonly"
            )
            box.pack(side="right")
            box.bind("<<ComboboxSelected>>", lambda _e: self.platform.set_active(var.get()))  # type: ignore[attr-defined]
            self.demo_var = var

    def _refresh(self) -> None:
        if self.runner is None or self.summary is not None:
            return
        snap = self.runner.snapshot()
        goal = snap["goal"]
        self.s_goal.config(text=(goal if len(goal) <= 42 else goal[:41] + "…"))
        self.s_time.config(text=fmt_clock(snap["remaining_seconds"]))
        state = snap["state"]
        app = snap.get("current_app") or "another app"
        label, colour = {
            "focused": (f"Focused in {snap['main_app']}", GOOD),
            "distracted": (f"Away {fmt_clock(snap['distracted_seconds'])} · {app}", WARN),
            "alert": ("Pulling your work back up", WARN),
            "recovering": (f"Heading back to {snap['main_app']}", WARN),
            "break": (f"Break · {fmt_clock(snap['break_remaining_seconds'] or 0)} left", ACCENT),
            "finished": ("Done", GOOD),
        }[state]
        if state == "distracted" and snap.get("present") is False:
            label = f"Away from the screen {fmt_clock(snap['distracted_seconds'])}"
        self.s_state.config(text=label)
        self.s_dot.delete("all")
        self.s_dot.create_oval(1, 1, 9, 9, fill=colour, outline=colour)
        meta = [
            f"{snap['distractions']} distraction{'s' if snap['distractions'] != 1 else ''}",
            f"{snap['break_bank_seconds'] / 60:.0f} min break banked",
        ]
        text = " · ".join(meta)
        if snap.get("room"):
            text += f"\nRoom {snap['room']}: {snap['peers_focused']} of {snap['peers_total']} others focused"
        self.s_meta.config(text=text)
        can_break = snap["break_offer_seconds"] is not None and state in (
            "focused",
            "distracted",
            "recovering",
        )
        self.s_break.state(["!disabled"] if can_break else ["disabled"])
        if can_break:
            self.s_break.config(text=f"Take {fmt_span(snap['break_offer_seconds'])} break")
        else:
            self.s_break.config(text="Break")
        if self.demo and state != "break":
            active = self.platform.active_app()
            if active and self.demo_var.get() != active.name:
                self.demo_var.set(active.name)
        self.root.after(250, self._refresh)

    def _poll(self) -> None:
        assert self.runner is not None
        try:
            while True:
                kind, data = self.runner.ui.get_nowait()
                getattr(self, f"_on_{kind}", lambda _d: None)(data)
        except queue.Empty:
            pass
        if self.summary is None:
            self.root.after(100, self._poll)

    # --- runner events ------------------------------------------------------------------------

    def _on_notice(self, data: dict[str, Any]) -> None:
        self.s_notice.config(text=data["text"])

    def _on_alert_open(self, data: dict[str, Any]) -> None:
        self._close_alert()
        self.alert_data = data
        win = tk.Toplevel(self.root, bg=NAVY)
        self.alert_win = win
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        if sys.platform == "darwin":
            win.geometry(f"{sw}x{sh}+0+0")
        else:
            win.attributes("-fullscreen", True)
        win.attributes("-topmost", True)
        win.protocol("WM_DELETE_WINDOW", lambda: None)
        canvas = tk.Canvas(win, bg=NAVY, highlightthickness=0)
        canvas.pack(fill="both", expand=True)
        if data.get("backdrop"):
            try:
                from PIL import Image, ImageEnhance, ImageFilter, ImageTk

                img = Image.open(data["backdrop"]).convert("RGB").resize((sw, sh))
                img = img.filter(ImageFilter.GaussianBlur(18))
                img = ImageEnhance.Brightness(img).enhance(0.32)
                photo = ImageTk.PhotoImage(img, master=win)
                self._images.append(photo)
                canvas.create_image(0, 0, anchor="nw", image=photo)
            except Exception:
                pass
        width = min(780, int(sw * 0.7))
        card = tk.Frame(
            canvas, bg=NAVY_CARD, padx=48, pady=40, highlightthickness=1, highlightbackground="#2A3E48"
        )
        canvas.create_window(sw // 2, sh // 2, window=card, width=width)
        tk.Label(card, text="ANCHORED", bg=NAVY_CARD, fg=TEAL_LIGHT, font=self.f(10, "bold")).pack(anchor="w")
        tk.Label(
            card,
            text="Let's pick up where you left off.",
            bg=NAVY_CARD,
            fg=NAVY_INK,
            font=self.f(24, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(6, 2))
        tk.Label(
            card,
            text=f"{data['goal']}  ·  {fmt_clock(data['remaining_seconds'])} of focus left",
            bg=NAVY_CARD,
            fg=NAVY_MUTED,
            font=self.f(12),
            anchor="w",
            wraplength=width - 96,
            justify="left",
        ).pack(fill="x")
        self.alert_msg = tk.Label(
            card,
            text="Pulling your work back up",
            bg=NAVY_CARD,
            fg=NAVY_MUTED,
            font=self.f(17),
            wraplength=width - 96,
            justify="left",
            anchor="w",
        )
        self.alert_msg.pack(fill="x", pady=(24, 28))
        buttons = tk.Frame(card, bg=NAVY_CARD)
        buttons.pack(fill="x")
        self.alert_go = ttk.Button(
            buttons,
            text=f"Back to {data['main_app']}",
            style="Primary.TButton",
            command=lambda: self._dismiss("continue"),
        )
        self.alert_go.pack(side="left")
        offer = data.get("break_offer_seconds")
        self.alert_break = None
        if offer:
            banked = data.get("break_bank_seconds", 0) >= 60
            text = f"Take a {fmt_span(offer)} break" if banked else f"Take a {fmt_span(offer)} reset"
            self.alert_break = ttk.Button(
                buttons, text=text, style="Ghost.TButton", command=lambda: self._dismiss("break")
            )
            self.alert_break.pack(side="left", padx=(12, 0))
        for b in (self.alert_go, self.alert_break):
            if b is not None:
                b.state(["disabled"])
        win.bind(
            "<Return>", lambda _e: self._dismiss("continue") if self.alert_go.instate(["!disabled"]) else None
        )
        activate_self = getattr(self.platform, "activate_self", None)
        if activate_self is not None:
            activate_self()
        win.lift()
        win.focus_force()
        self._animate_dots(0)

    def _animate_dots(self, n: int) -> None:
        if self.alert_win is None or self._alert_ready:
            return
        self.alert_msg.config(text="Pulling your work back up" + "." * (n % 4))
        self.root.after(400, lambda: self._animate_dots(n + 1))

    def _on_alert_message(self, data: dict[str, Any]) -> None:
        if (
            self.alert_win is None
            or self.alert_data is None
            or data["alert_id"] != self.alert_data["alert_id"]
        ):
            return
        self._alert_ready = True
        self.alert_msg.config(text=data["text"], fg=NAVY_INK)
        delay = int(self.alert_data.get("min_display_seconds", 5) * 1000)

        alert_id = data["alert_id"]

        def enable() -> None:
            if self.alert_win is not None and self.alert_data and self.alert_data["alert_id"] == alert_id:
                for b in (self.alert_go, self.alert_break):
                    if b is not None:
                        b.state(["!disabled"])
                self.alert_go.focus_set()

        self.root.after(delay, enable)

    def _dismiss(self, choice: str) -> None:
        if self.runner is None or self.alert_data is None:
            return
        alert_id = self.alert_data["alert_id"]
        self._close_alert()
        self.runner.dismiss_alert(alert_id, choice)

    def _close_alert(self) -> None:
        self._alert_ready = False
        if self.alert_win is not None:
            self.alert_win.destroy()
        self.alert_win = None
        self.alert_data = None
        self._images.clear()

    def _on_alert_close(self, data: dict[str, Any]) -> None:
        if self.alert_data and self.alert_data["alert_id"] == data.get("alert_id"):
            self._close_alert()

    def _take_break(self) -> None:
        if self.runner is not None and not self.runner.take_break():
            self.s_notice.config(text="No break banked yet: you earn 1 minute for every 5 focused.")

    def _on_break_start(self, data: dict[str, Any]) -> None:
        self._close_break()
        win = tk.Toplevel(self.root, bg=PAPER)
        self.break_win = win
        win.title("Break")
        win.attributes("-topmost", True)
        self._center(win, 380, 230)
        win.protocol("WM_DELETE_WINDOW", self._end_break)
        tk.Label(win, text="Break", bg=PAPER, fg=MUTED, font=self.f(11, "bold")).pack(pady=(22, 0))
        self.break_clock = tk.Label(win, bg=PAPER, fg=INK, font=self.f(34, "bold"))
        self.break_clock.pack()
        tk.Label(
            win, text=random.choice(BREAK_TIPS), bg=PAPER, fg=MUTED, font=self.f(11), wraplength=320
        ).pack(pady=(2, 12))
        ttk.Button(win, text="I'm back", style="Secondary.TButton", command=self._end_break).pack()
        self._tick_break()

    def _tick_break(self) -> None:
        if self.break_win is None or self.runner is None:
            return
        remaining = self.runner.snapshot().get("break_remaining_seconds")
        if remaining is None:
            return
        self.break_clock.config(text=fmt_clock(remaining))
        self.root.after(500, self._tick_break)

    def _end_break(self) -> None:
        if self.runner is not None:
            self.runner.end_break()

    def _close_break(self) -> None:
        if self.break_win is not None:
            self.break_win.destroy()
        self.break_win = None

    def _on_break_end(self, data: dict[str, Any]) -> None:
        self._close_break()
        if self.back_win is not None:
            self.back_win.destroy()
        win = tk.Toplevel(self.root, bg=PAPER)
        self.back_win = win
        win.title("Anchored")
        win.attributes("-topmost", True)
        self._center(win, 420, 190)
        tk.Label(win, text="Break's over.", bg=PAPER, fg=INK, font=self.f(18, "bold")).pack(pady=(26, 2))
        tk.Label(
            win,
            text=f"Back to “{self.runner.plan.goal if self.runner else ''}”.",
            bg=PAPER,
            fg=MUTED,
            font=self.f(11),
            wraplength=360,
        ).pack(pady=(0, 14))

        def go() -> None:
            self._close_back()
            if self.runner is not None:
                self.runner.back_to_work()

        ttk.Button(win, text=f"Back to {data['main_app']}", style="Primary.TButton", command=go).pack()
        win.protocol("WM_DELETE_WINDOW", self._close_back)
        win.focus_force()

    def _close_back(self) -> None:
        if self.back_win is not None:
            self.back_win.destroy()
        self.back_win = None

    def _on_returned(self, data: dict[str, Any]) -> None:
        self._close_back()
        if data["after"] == "alert":
            self.s_notice.config(text=f"Back in {fmt_latency(data['latency'])}. Nice.", fg=GOOD)
            self.root.after(8000, lambda: self.s_notice.config(text="", fg=WARN))

    def _confirm_end(self) -> None:
        if self.runner is None:
            return
        if messagebox.askyesno("End session?", "End this Anchored session now?", parent=self.root):
            self.runner.end_session()

    def _on_finished(self, data: dict[str, Any]) -> None:
        self.summary = data
        self._close_alert()
        self._close_break()
        self._close_back()
        self._show_summary(data)

    # --- summary ------------------------------------------------------------------------------

    def _show_summary(self, data: dict[str, Any]) -> None:
        root = self.root
        for child in root.winfo_children():
            child.destroy()
        root.attributes("-topmost", False)
        self._center(root, 520, 600)
        frame = tk.Frame(root, bg=PAPER, padx=28, pady=24)
        frame.pack(fill="both", expand=True)
        title = "Session complete" if data["completed"] else "Session ended"
        tk.Label(frame, text=title, bg=PAPER, fg=INK, font=self.f(22, "bold")).pack(anchor="w")
        tk.Label(
            frame,
            text=(
                f"{data['focused_minutes']:.0f} of {data['planned_minutes']:.0f} focus minutes "
                f"on “{data['goal']}”"
            ),
            bg=PAPER,
            fg=MUTED,
            font=self.f(11),
            wraplength=460,
            justify="left",
        ).pack(anchor="w", pady=(2, 16))

        tiles = tk.Frame(frame, bg=PAPER)
        tiles.pack(fill="x")
        progress = data.get("progress") or {}
        values = [
            ("Distractions", str(data["distractions"])),
            ("Alerts", str(data["alerts"])),
            ("Median return", fmt_latency(data["median_return_latency"])),
            ("Day streak", str(progress.get("streak_days", 0))),
        ]
        for i, (label, value) in enumerate(values):
            tile = tk.Frame(tiles, bg=CARD, highlightbackground=LINE, highlightthickness=1, padx=12, pady=10)
            tile.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 8, 0))
            tiles.columnconfigure(i, weight=1)
            tk.Label(tile, text=value, bg=CARD, fg=INK, font=self.f(18, "bold")).pack(anchor="w")
            tk.Label(tile, text=label, bg=CARD, fg=MUTED, font=self.f(9)).pack(anchor="w")

        tk.Label(
            frame, text="What Anchored is learning about you", bg=PAPER, fg=INK, font=self.f(13, "bold")
        ).pack(anchor="w", pady=(22, 0))
        tk.Label(
            frame,
            text="How quickly each message style tends to bring you back (higher is better).",
            bg=PAPER,
            fg=MUTED,
            font=self.f(10),
            wraplength=460,
            justify="left",
        ).pack(anchor="w", pady=(0, 8))
        rows = [r for r in data.get("styles", []) if r["estimate"] == r["estimate"]]
        canvas = tk.Canvas(frame, bg=PAPER, highlightthickness=0, height=32 * max(1, len(rows)) + 4)
        canvas.pack(fill="x")
        canvas.update_idletasks()
        label_w, value_w = 110, 120
        total_w = max(300, canvas.winfo_width())
        bar_max = total_w - label_w - value_w
        for i, r in enumerate(rows):
            y = 4 + i * 32
            canvas.create_text(0, y + 11, text=r["style"], anchor="w", fill=INK, font=self.f(11))
            canvas.create_rectangle(label_w, y + 2, label_w + bar_max, y + 20, fill="#ECE9E2", outline="")
            n = r["alerts"]
            if n:
                w = max(2, bar_max * r["estimate"])
                canvas.create_rectangle(label_w, y + 2, label_w + w, y + 20, fill=ACCENT, outline="")
                value = f"{r['estimate']:.2f} · {n} alert{'s' if n != 1 else ''}"
            else:
                value = "not tried yet"
            canvas.create_text(
                label_w + bar_max + 8, y + 11, text=value, anchor="w", fill=MUTED, font=self.f(10)
            )
        fav = data.get("favourite_style")
        if fav:
            tk.Label(
                frame,
                text=f"Working best so far: {fav}. {STYLES[fav].summary}.",
                bg=PAPER,
                fg=INK,
                font=self.f(11),
                wraplength=460,
                justify="left",
            ).pack(anchor="w", pady=(10, 0))
        if progress.get("early_median_latency") is not None:
            tk.Label(
                frame,
                text=(
                    f"Median return across all sessions: {fmt_latency(progress['early_median_latency'])} "
                    f"in your first alerts, {fmt_latency(progress['recent_median_latency'])} lately."
                ),
                bg=PAPER,
                fg=MUTED,
                font=self.f(10),
                wraplength=460,
                justify="left",
            ).pack(anchor="w", pady=(4, 0))
        ttk.Button(frame, text="Close", style="Primary.TButton", command=root.quit).pack(
            anchor="e", pady=(18, 0)
        )
        root.protocol("WM_DELETE_WINDOW", root.quit)
        root.update_idletasks()
        self._center(root, 520, min(frame.winfo_reqheight() + 4, root.winfo_screenheight() - 80))

    def destroy(self) -> None:
        try:
            self.root.destroy()
        except tk.TclError:
            pass
