"""
OneMic Studio - Modern 1-Click GUI
Graphical interface built with CustomTkinter for mixing desktop apps into microphone.
All audio & process operations run asynchronously so the UI never freezes.
"""

import os
import queue
import threading
import customtkinter as ctk
import sounddevice as sd
from audio_engine import AudioEngine
from session_detector import AudioSessionDetector

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("dark-blue")


class OneMicApp(ctk.CTk):
    def __init__(self):
        super().__init__()

        self.title("OneMic Studio - 1-Click Audio & Mic Share")
        self.geometry("620x700")
        self.minsize(560, 640)
        self.configure(fg_color="#0d1117")

        ico_path = os.path.join(os.path.dirname(__file__), "onemic.ico")
        if os.path.exists(ico_path):
            try:
                self.iconbitmap(ico_path)
            except Exception:
                pass

        self._closing = False
        self._stop_event = threading.Event()
        self._levels_after_id = None

        # Track toggle states and cached process info
        self.active_app_switches = {}  # key -> switch widget
        self.active_app_sliders = {}   # key -> slider widget
        self.card_badges = {}          # key -> (badge_label, default_text)
        self.desired_toggles = set()   # keys currently toggled ON by user
        self._cached_apps = {}
        self._last_other_signature = None

        # Background task queue for instant non-blocking toggles
        self._task_queue = queue.Queue()

        # Initialize audio engine
        self.engine = AudioEngine()
        try:
            self.engine.start()
            self.engine_status = "Online"
        except Exception as e:
            self.engine_status = f"Error: {e}"
            print(f"Engine start error: {e}")

        # Build UI (pack bottom footer first so Listen Myself & Full Output are ALWAYS visible)
        self._build_header()
        self._build_setup_banner()
        self._build_mic_card()
        self._build_quick_cards()
        self._build_monitor_footer()
        self._build_other_apps_section()

        # Start background threads (worker + scanner)
        self._worker_thread = threading.Thread(target=self._task_worker, daemon=True)
        self._worker_thread.start()

        self._scanner_thread = threading.Thread(target=self._background_scanner, daemon=True)
        self._scanner_thread.start()

        # Start smooth 60fps-style VU meter update loop
        self._update_levels_loop()

        self.protocol("WM_DELETE_WINDOW", self.on_close)

    def _build_header(self):
        header_frame = ctk.CTkFrame(self, fg_color="transparent")
        header_frame.pack(fill="x", padx=18, pady=(10, 2))

        title_box = ctk.CTkFrame(header_frame, fg_color="transparent")
        title_box.pack(side="left")

        ctk.CTkLabel(
            title_box,
            text="🎙️ OneMic Studio",
            font=ctk.CTkFont(size=20, weight="bold"),
            text_color="#ffffff"
        ).pack(anchor="w")

        ctk.CTkLabel(
            title_box,
            text="Share Discord, Chrome & Game Audio directly into your Mic",
            font=ctk.CTkFont(size=11),
            text_color="#8b949e"
        ).pack(anchor="w")

        badge_color = "#00e676" if "Online" in self.engine_status else "#ff5252"
        ctk.CTkLabel(
            header_frame,
            text=f"● {self.engine_status}",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=badge_color,
            fg_color="#1f242c",
            corner_radius=12,
            padx=12,
            pady=4
        ).pack(side="right", pady=4)

    def _build_setup_banner(self):
        banner = ctk.CTkFrame(self, fg_color="#161b22", border_color="#30363d", border_width=1, corner_radius=8)
        banner.pack(fill="x", padx=18, pady=4)

        info_text = (
            "👉 Game / Valorant Input Mic: \"CABLE Output (VB-Audio Virtual Cable)\"\n"
            "     Toggle any app ON below so teammates hear it along with your mic!"
        )
        ctk.CTkLabel(
            banner,
            text=info_text,
            font=ctk.CTkFont(size=11),
            text_color="#58a6ff",
            justify="left"
        ).pack(padx=12, pady=6, anchor="w")

    def _build_mic_card(self):
        card = ctk.CTkFrame(self, fg_color="#161b22", border_color="#30363d", border_width=1, corner_radius=8)
        card.pack(fill="x", padx=18, pady=4)

        header = ctk.CTkFrame(card, fg_color="transparent")
        header.pack(fill="x", padx=12, pady=(8, 2))

        ctk.CTkLabel(
            header,
            text="🎤 Real Microphone (Your Voice)",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color="#ffffff"
        ).pack(side="left")

        self.mute_btn = ctk.CTkButton(
            header,
            text="Mute Mic",
            width=84,
            height=24,
            fg_color="#21262d",
            hover_color="#30363d",
            command=self._toggle_mic_mute
        )
        self.mute_btn.pack(side="right")

        devices = sd.query_devices()
        input_devs = [f"{i}: {d['name'][:36]}" for i, d in enumerate(devices) if d['max_input_channels'] > 0]
        cur_dev_name = "Default Mic"
        if self.engine.mic_device_index is not None and 0 <= self.engine.mic_device_index < len(devices):
            cur_dev_name = f"{self.engine.mic_device_index}: {devices[self.engine.mic_device_index]['name'][:36]}"

        dev_row = ctk.CTkFrame(card, fg_color="transparent")
        dev_row.pack(fill="x", padx=12, pady=2)
        ctk.CTkLabel(dev_row, text="Device:", font=ctk.CTkFont(size=11), text_color="#8b949e").pack(side="left")
        self.dev_dropdown = ctk.CTkOptionMenu(
            dev_row,
            values=input_devs if input_devs else ["No Mic Found"],
            width=370,
            height=24,
            command=self._change_mic_device
        )
        self.dev_dropdown.set(cur_dev_name)
        self.dev_dropdown.pack(side="right")

        meter_row = ctk.CTkFrame(card, fg_color="transparent")
        meter_row.pack(fill="x", padx=12, pady=(4, 8))

        self.mic_meter = ctk.CTkProgressBar(meter_row, width=160, height=8, progress_color="#00e676")
        self.mic_meter.set(0.0)
        self.mic_meter.pack(side="left", padx=(0, 10))

        self.mic_vol_label = ctk.CTkLabel(meter_row, text="Vol: 100%", width=64, font=ctk.CTkFont(size=11))
        self.mic_vol_label.pack(side="left")

        self.mic_slider = ctk.CTkSlider(
            meter_row,
            from_=0.0,
            to=2.0,
            number_of_steps=40,
            command=self._on_mic_volume
        )
        self.mic_slider.set(1.0)
        self.mic_slider.pack(side="right", fill="x", expand=True)

    def _build_quick_cards(self):
        container = ctk.CTkFrame(self, fg_color="transparent")
        container.pack(fill="x", padx=18, pady=2)

        self.discord_card = self._create_toggle_card(
            container,
            icon="🎧",
            title="Discord Voice Chat",
            badge="VC Friends",
            desc="Mix your Discord call so your Valorant teammates can hear your friends.",
            key="discord",
            default_vol=0.8
        )
        self.discord_card.pack(fill="x", pady=3)

        self.chrome_card = self._create_toggle_card(
            container,
            icon="🌐",
            title="Google Chrome (Tabs / Music)",
            badge="YouTube / Song",
            desc="Share songs, YouTube videos, or tab audio directly through your mic.",
            key="chrome",
            default_vol=0.7
        )
        self.chrome_card.pack(fill="x", pady=3)

        self.desktop_card = self._create_toggle_card(
            container,
            icon="🖥️",
            title="Master Desktop Audio",
            badge="All System Sound",
            desc="Stream all computer sound coming through your headphones into your mic.",
            key="desktop",
            default_vol=0.6
        )
        self.desktop_card.pack(fill="x", pady=3)

    def _create_toggle_card(self, parent, icon, title, badge, desc, key, default_vol=0.8):
        card = ctk.CTkFrame(parent, fg_color="#161b22", border_color="#30363d", border_width=1, corner_radius=8)

        top_row = ctk.CTkFrame(card, fg_color="transparent")
        top_row.pack(fill="x", padx=12, pady=(6, 1))

        ctk.CTkLabel(
            top_row,
            text=f"{icon}  {title}",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color="#ffffff"
        ).pack(side="left")

        badge_lbl = ctk.CTkLabel(
            top_row,
            text=badge,
            font=ctk.CTkFont(size=10, weight="bold"),
            text_color="#00d2ff",
            fg_color="#1b2838",
            corner_radius=6,
            padx=8,
            pady=2
        )
        badge_lbl.pack(side="left", padx=10)
        self.card_badges[key] = (badge_lbl, badge)

        switch = ctk.CTkSwitch(
            top_row,
            text="",
            width=46,
            progress_color="#00e676",
            command=lambda k=key: self._on_toggle_switch(k)
        )
        switch.pack(side="right")
        self.active_app_switches[key] = switch

        ctk.CTkLabel(
            card,
            text=desc,
            font=ctk.CTkFont(size=11),
            text_color="#8b949e",
            justify="left"
        ).pack(anchor="w", padx=12, pady=1)

        vol_row = ctk.CTkFrame(card, fg_color="transparent")
        vol_row.pack(fill="x", padx=12, pady=(2, 6))

        vol_lbl = ctk.CTkLabel(
            vol_row,
            text=f"Volume: {int(default_vol * 100)}%",
            width=85,
            font=ctk.CTkFont(size=11),
            text_color="#c9d1d9"
        )
        vol_lbl.pack(side="left")

        slider = ctk.CTkSlider(
            vol_row,
            from_=0.0,
            to=1.5,
            number_of_steps=30,
            command=lambda val, k=key, l=vol_lbl: self._on_app_volume(k, val, l)
        )
        slider.set(default_vol)
        slider.pack(side="right", fill="x", expand=True, padx=(10, 0))
        self.active_app_sliders[key] = slider

        return card

    def _build_other_apps_section(self):
        section = ctk.CTkFrame(self, fg_color="#161b22", border_color="#30363d", border_width=1, corner_radius=8)
        section.pack(fill="both", expand=True, padx=18, pady=4)

        header = ctk.CTkFrame(section, fg_color="transparent")
        header.pack(fill="x", padx=12, pady=(6, 2))

        ctk.CTkLabel(
            header,
            text="📱 Other Active Audio Apps",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#ffffff"
        ).pack(side="left")

        ctk.CTkButton(
            header,
            text="🔄 Refresh",
            width=70,
            height=22,
            font=ctk.CTkFont(size=11),
            fg_color="#21262d",
            hover_color="#30363d",
            command=self._request_refresh
        ).pack(side="right")

        self.apps_scroll = ctk.CTkScrollableFrame(
            section,
            fg_color="transparent",
            height=55
        )
        self.apps_scroll.pack(fill="both", expand=True, padx=8, pady=(2, 4))

        ctk.CTkLabel(
            self.apps_scroll,
            text="Scanning audio apps...",
            font=ctk.CTkFont(size=11),
            text_color="#8b949e"
        ).pack(pady=6)

    def _build_monitor_footer(self):
        footer = ctk.CTkFrame(self, fg_color="#161b22", border_color="#00d2ff", border_width=1, corner_radius=8)
        footer.pack(side="bottom", fill="x", padx=18, pady=(4, 10))

        row = ctk.CTkFrame(footer, fg_color="transparent")
        row.pack(fill="x", padx=12, pady=8)

        left_box = ctk.CTkFrame(row, fg_color="transparent")
        left_box.pack(side="left")

        ctk.CTkLabel(
            left_box,
            text="Combined Mic Output:",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color="#8b949e"
        ).pack(anchor="w")

        self.out_meter = ctk.CTkProgressBar(left_box, width=170, height=8, progress_color="#00d2ff")
        self.out_meter.set(0.0)
        self.out_meter.pack(anchor="w", pady=(3, 0))

        toggles_box = ctk.CTkFrame(row, fg_color="transparent")
        toggles_box.pack(side="right")

        self.listen_self_switch = ctk.CTkSwitch(
            toggles_box,
            text="🎙️ Listen Myself (Confirm Mic)",
            font=ctk.CTkFont(size=12, weight="bold"),
            progress_color="#00e676",
            command=self._on_listen_self_toggle
        )
        self.listen_self_switch.pack(anchor="e", pady=(0, 4))

        self.monitor_switch = ctk.CTkSwitch(
            toggles_box,
            text="🎧 Listen Full Output (Mic + Apps)",
            font=ctk.CTkFont(size=12, weight="bold"),
            progress_color="#00d2ff",
            command=self._on_monitor_toggle
        )
        self.monitor_switch.pack(anchor="e")

        self.footer_frame = footer

    def _set_badge(self, key, text, color="#00d2ff", bg="#1b2838"):
        if self._closing or key not in self.card_badges:
            return
        lbl, _ = self.card_badges[key]
        lbl.configure(text=text, text_color=color, fg_color=bg)

    def _on_toggle_switch(self, key):
        switch = self.active_app_switches.get(key)
        if not switch:
            return
        is_on = switch.get() == 1
        vol = self.active_app_sliders[key].get() if key in self.active_app_sliders else 0.8

        if is_on:
            self.desired_toggles.add(key)
            if key in self.card_badges:
                self._set_badge(key, "⏳ Connecting...", color="#ffd54f", bg="#2c2614")
        else:
            self.desired_toggles.discard(key)
            if key in self.card_badges:
                _, default_badge = self.card_badges[key]
                self._set_badge(key, default_badge, color="#00d2ff", bg="#1b2838")

        # Never block the UI thread — enqueue for immediate background execution
        self._task_queue.put(("toggle", key, is_on, vol))

    def _task_worker(self):
        """Executes audio attach/detach/device changes off the UI thread."""
        while not self._stop_event.is_set():
            try:
                task = self._task_queue.get(timeout=0.2)
            except queue.Empty:
                continue

            if self._stop_event.is_set():
                break

            kind = task[0]
            try:
                if kind == "toggle":
                    _, key, is_on, vol = task
                    self._handle_toggle_async(key, is_on, vol)
                elif kind == "mic_device":
                    _, dev_idx = task
                    self.engine.restart_mic(dev_idx)
                elif kind == "monitor":
                    _, mode, enabled = task
                    if mode == "full":
                        self.engine.toggle_monitor(enabled)
                    elif mode == "self":
                        self.engine.toggle_listen_self(enabled)
                elif kind == "refresh":
                    self._scan_once()
            except Exception as e:
                print(f"Worker task error ({kind}): {e}")

    def _handle_toggle_async(self, key, is_on, vol):
        if key == "desktop":
            ok = self.engine.toggle_desktop(is_on, volume=vol)
            if not self._closing:
                if is_on and ok:
                    self.after(0, lambda: self._set_badge("desktop", "● Live Sharing", color="#00e676", bg="#112b1e"))
                elif is_on:
                    self.after(0, lambda: self._set_badge("desktop", "⚠ Loopback Unavailable", color="#ff5252", bg="#2c1517"))
            return

        if key in ("discord", "chrome"):
            if not is_on:
                self.engine.detach_group(key)
                return

            cached = self._cached_apps.get(key)
            pids = cached["pids"] if cached and cached.get("pids") else (
                AudioSessionDetector.get_discord_candidates() if key == "discord"
                else AudioSessionDetector.get_chrome_candidates()
            )
            if not pids:
                if not self._closing:
                    app_name = "Discord" if key == "discord" else "Chrome"
                    self.after(0, lambda: self._set_badge(key, f"⏳ Waiting for {app_name}...", color="#ffd54f", bg="#2c2614"))
                return

            attached_any = False
            for pid in pids:
                if self.engine.attach_app(pid, volume=vol, group_key=key):
                    attached_any = True

            # Verify user didn't flip it OFF while connecting
            if key not in self.desired_toggles:
                self.engine.detach_group(key)
                return

            if not self._closing:
                if attached_any:
                    self.after(0, lambda: self._set_badge(key, "● Live Sharing", color="#00e676", bg="#112b1e"))
                else:
                    self.after(0, lambda: self._set_badge(key, "⚠ Failed to attach", color="#ff5252", bg="#2c1517"))
            return

        if key.startswith("pid_"):
            pid = int(key.split("_")[1])
            if is_on:
                self.engine.attach_app(pid, volume=vol, group_key=key)
            else:
                self.engine.detach_app(pid)

    def _on_app_volume(self, key, val, label):
        pct = int(val * 100)
        label.configure(text=f"Volume: {pct}%")
        if key == "desktop":
            self.engine.desktop_volume = val
        else:
            self.engine.set_group_volume(key, val)

    def _on_mic_volume(self, val):
        pct = int(val * 100)
        self.mic_vol_label.configure(text=f"Vol: {pct}%")
        self.engine.set_mic_volume(val)

    def _toggle_mic_mute(self):
        new_state = not self.engine.mic_muted
        self.engine.set_mic_muted(new_state)
        if new_state:
            self.mute_btn.configure(text="MUTED", fg_color="#da3633", hover_color="#b62324")
        else:
            self.mute_btn.configure(text="Mute Mic", fg_color="#21262d", hover_color="#30363d")

    def _change_mic_device(self, val):
        try:
            dev_idx = int(val.split(":")[0])
            self._task_queue.put(("mic_device", dev_idx))
        except Exception as e:
            print(f"Error changing mic device: {e}")

    def _on_monitor_toggle(self):
        is_on = self.monitor_switch.get() == 1
        self._task_queue.put(("monitor", "full", is_on))

    def _on_listen_self_toggle(self):
        is_on = self.listen_self_switch.get() == 1
        self._task_queue.put(("monitor", "self", is_on))

    def _request_refresh(self):
        self._task_queue.put(("refresh",))

    def _scan_once(self):
        """Runs completely in background thread: scans apps & auto-attaches newly opened Chrome/Discord."""
        apps = AudioSessionDetector.get_grouped_apps()
        self._cached_apps = apps

        # If user toggled Discord or Chrome ON before opening it (or its root PID changed), attach it automatically
        for key in ("discord", "chrome"):
            if key in self.desired_toggles and key in apps:
                target_pids = set(apps[key]["pids"])
                current_pids = set(self.engine.get_group_pids(key))
                missing = target_pids - current_pids
                if missing:
                    vol = self.engine.group_volumes.get(key, 0.8 if key == "discord" else 0.7)
                    attached_any = False
                    for pid in missing:
                        if self.engine.attach_app(pid, volume=vol, group_key=key):
                            attached_any = True
                    if attached_any and not self._closing:
                        self.after(0, lambda k=key: self._set_badge(k, "● Live Sharing", color="#00e676", bg="#112b1e"))

        # Build signature of other apps so UI only rebuilds if the list actually changed
        other_items = []
        for k, info in apps.items():
            if k in ("discord", "chrome"):
                continue
            pids = info.get("pids", [])
            primary_pid = pids[0] if pids else None
            if primary_pid is not None:
                other_items.append((k, info.get("icon", "📱"), info.get("name", "Unknown"), primary_pid))

        sig = tuple(other_items)
        if sig != self._last_other_signature and not self._closing:
            self._last_other_signature = sig
            self.after(0, lambda items=other_items: self._render_other_apps(items))

    def _background_scanner(self):
        """Polls audio apps every 3 seconds off the main UI thread."""
        while not self._stop_event.is_set():
            try:
                self._scan_once()
            except Exception as e:
                print(f"Scanner error: {e}")
            self._stop_event.wait(3.0)

    def _render_other_apps(self, other_items):
        if self._closing:
            return
        for child in self.apps_scroll.winfo_children():
            child.destroy()

        if not other_items:
            ctk.CTkLabel(
                self.apps_scroll,
                text="No other third-party audio apps playing right now.",
                font=ctk.CTkFont(size=11),
                text_color="#8b949e"
            ).pack(pady=10)
            return

        for _, icon, name, primary_pid in other_items:
            pid_key = f"pid_{primary_pid}"
            row = ctk.CTkFrame(self.apps_scroll, fg_color="#21262d", corner_radius=6)
            row.pack(fill="x", pady=2, padx=4)

            ctk.CTkLabel(
                row,
                text=f"{icon} {name}",
                font=ctk.CTkFont(size=12, weight="bold"),
                text_color="#ffffff"
            ).pack(side="left", padx=10, pady=4)

            sw = ctk.CTkSwitch(
                row,
                text="",
                width=40,
                progress_color="#00e676",
                command=lambda pk=pid_key: self._on_toggle_switch(pk)
            )
            sw.pack(side="right", padx=10)
            if self.engine.is_app_attached(primary_pid):
                sw.select()
            self.active_app_switches[pid_key] = sw

    def _update_levels_loop(self):
        """Smoothly updates VU meters without blocking."""
        if self._closing:
            return
        if self.engine.is_running:
            self.mic_meter.set(self.engine.mic_level)
            self.out_meter.set(self.engine.output_level)
        self._levels_after_id = self.after(50, self._update_levels_loop)

    def on_close(self):
        """Instant, deadlock-free shutdown when clicking top-right X."""
        if self._closing:
            return
        self._closing = True
        self._stop_event.set()

        if self._levels_after_id is not None:
            try:
                self.after_cancel(self._levels_after_id)
            except Exception:
                pass

        # Hide window immediately so closing feels instant
        try:
            self.withdraw()
        except Exception:
            pass

        # Stop audio engine on a short-timeout background thread so UI never hangs
        stop_done = threading.Event()

        def _cleanup():
            try:
                self.engine.stop()
            except Exception:
                pass
            finally:
                stop_done.set()

        t = threading.Thread(target=_cleanup, daemon=True)
        t.start()
        stop_done.wait(timeout=1.2)

        try:
            self.quit()
            self.destroy()
        except Exception:
            pass

        import sys
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:
            pass

        os._exit(0)


if __name__ == "__main__":
    app = OneMicApp()
    app.mainloop()
