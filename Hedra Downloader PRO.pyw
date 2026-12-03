import customtkinter as ctk
import threading
import os
import shutil
import subprocess
import sys
import platform
import time
import json
import urllib.request
import io
import re
import hashlib
import tkinter as tk
from tkinter import messagebox
import webbrowser
import uuid
import concurrent.futures

from config import (
    APP_VERSION, APP_AUTHOR, FFMPEG_DIR, BASE_DIR, VID_DIR, AUD_DIR,
    DATA_DIR, HISTORY_FILE, ARCHIVE_FILE, SETTINGS_FILE, QUEUE_FILE,
    THUMBS_DIR, ICONS_DIR, YTDLP_BIN_DIR, YTDLP_BIN_NAME, YTDLP_BIN_PATH,
    YTDLP_RELEASE_URL, QUALITY_HEIGHT_MAP, VIDEO_QUALITY_MAP,
    AUDIO_BITRATE_MAP, AUDIO_QUALITY_MAP, SUBTITLE_LANG_MAP, SUBTITLE_MODES,
    COOKIE_BROWSERS, SUPPORTED_SITES, TAB_NAMES, PALETTES,
    build_video_format_selector, format_duration, format_seconds_to_time,
    format_size, parse_timestamp, parse_rate_limit,
)
from storage import (
    load_history, save_history_entry, load_settings,
    open_folder, open_file_direct, show_in_explorer,
    get_media_duration_seconds, find_downloaded_file,
)
from engine import (
    ensure_ytdlp_binary, download_ytdlp_release,
    _ACTIVE_YTDLP_PROCS, _ACTIVE_PROCS_LOCK,
    _terminate_proc_tree, kill_active_job_children,
    build_ytdlp_cmd, run_ytdlp_json,
    is_within_resolution, extract_size_from_info,
    normalize_media_url, detect_url_type, extract_better_metadata,
)

threading.Thread(target=ensure_ytdlp_binary, daemon=True).start()

# Optional PIL for thumbnail preview
try:
    from PIL import Image, ImageTk
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False

# Optional windnd for Drag and Drop
try:
    import windnd
    WINDND_AVAILABLE = True
except ImportError:
    WINDND_AVAILABLE = False

def check_deps():
    if getattr(sys, 'frozen', False):
        return
    def _install_background():
        to_install = []
        try:
            import mutagen
        except ImportError:
            to_install.append("mutagen")
        try:
            import windnd
        except ImportError:
            if platform.system() == "Windows":
                to_install.append("windnd")
        if to_install:
            subprocess.run([sys.executable, "-m", "pip", "install"] + to_install,
                           capture_output=True,
                           creationflags=0x08000000 if os.name == 'nt' else 0)
    threading.Thread(target=_install_background, daemon=True).start()
check_deps()

def _clean_thumb_cache():
    """Background cleanup to cap on-disk thumbnail directory at 100MB."""
    try:
        if not os.path.isdir(THUMBS_DIR): return
        files = [os.path.join(THUMBS_DIR, f) for f in os.listdir(THUMBS_DIR) if os.path.isfile(os.path.join(THUMBS_DIR, f))]
        total_size = sum(os.path.getsize(f) for f in files)
        max_bytes = 100 * 1024 * 1024
        if total_size > max_bytes:
            files.sort(key=os.path.getmtime)
            for f in files:
                try:
                    total_size -= os.path.getsize(f)
                    os.remove(f)
                except Exception: pass
                if total_size <= max_bytes * 0.7: break
    except Exception:
        pass
threading.Thread(target=_clean_thumb_cache, daemon=True).start()

# ==========================================
#  COLOR PALETTES (loaded from config.py)
# ==========================================
_ACTIVE_PALETTE = "Default"

def _load_palette_tokens(name):
    """Push palette values into global color vars (called before UI is built)."""
    global COL_CHECK, COL_CHECKH, COL_DL, COL_DLH, COL_DARK, COL_PANEL
    global COL_TEXT, COL_MUTED, COL_ACCENT, COL_SUCCESS, COL_WARN, COL_ERR
    global COL_FOOTER, _ACTIVE_PALETTE
    p = PALETTES.get(name, PALETTES["Default"])
    _ACTIVE_PALETTE = name
    COL_CHECK   = p["COL_CHECK"]
    COL_CHECKH  = p["COL_CHECKH"]
    COL_DL      = p["COL_DL"]
    COL_DLH     = p["COL_DLH"]
    COL_DARK    = p["COL_DARK"]
    COL_PANEL   = p["COL_PANEL"]
    COL_TEXT    = p["COL_TEXT"]
    COL_MUTED   = p["COL_MUTED"]
    COL_ACCENT  = p["COL_ACCENT"]
    COL_SUCCESS = p["COL_SUCCESS"]
    COL_WARN    = p["COL_WARN"]
    COL_ERR     = p["COL_ERR"]
    COL_FOOTER  = p["COL_FOOTER"]
    if ctk.get_appearance_mode().lower() != p["appearance"].lower():
        ctk.set_appearance_mode(p["appearance"])

# Apply default palette tokens at startup (overridden below if saved)
_load_palette_tokens("Default")

# ── Load saved palette BEFORE any UI is built ──────────────────────
try:
    if os.path.exists(SETTINGS_FILE):
        with open(SETTINGS_FILE, "r", encoding="utf-8") as _f:
            _early = json.load(_f)
        saved_p = _early.get("palette") or _early.get("theme_mode")
        if saved_p == "light": saved_p = "Light"
        if saved_p == "dark": saved_p = "Default"
        if saved_p in PALETTES:
            _load_palette_tokens(saved_p)
except Exception:
    pass

ctk.set_default_color_theme("blue")

# ==========================================
#  FONT TOKENS  (palette-independent)
# ==========================================
LABEL_FONT  = ("Segoe UI", 13, "bold")
ENTRY_FONT  = ("Segoe UI", 14)
BTN_MAIN    = ("Segoe UI", 15, "bold")
BTN_SUB     = ("Segoe UI", 13)
MONO_FONT   = ("Consolas", 12)

app = ctk.CTk()
app.configure(fg_color=COL_DARK)
app.geometry("950x700")
app.minsize(800, 600)
app.title(f"Hedra Downloader PRO {APP_VERSION}")

# Window Icon
_icon_path = os.path.join(os.path.dirname(os.path.abspath(__file__)) if '__file__' in globals() else os.getcwd(), "icon.ico")
if hasattr(sys, '_MEIPASS'):
    _meipass_ico = os.path.join(sys._MEIPASS, "icon.ico")
    if os.path.isfile(_meipass_ico):
        _icon_path = _meipass_ico
if os.path.isfile(_icon_path):
    try:
        app.iconbitmap(_icon_path)
    except Exception:
        pass

# ==========================================
#  GLOBAL STATE
# ==========================================
cancel_event        = threading.Event()
MANAGED_BUTTONS     = []
_tab_status         = {name: ("Ready.", COL_MUTED) for name in TAB_NAMES}
_session_dl_count   = 0
_pulse_running      = False   # indeterminate progress animation flag
_pal_cards_dict     = {}

# ==========================================
#  THEME REGISTRY & LIVE RECOLOR ENGINE
# ==========================================
THEME_REGISTRY = {
    "panels": [],           # CTkFrame cards & options
    "dark_containers": [],  # CTkScrollableFrame containers
    "text_labels": [],      # Primary text labels
    "muted_labels": [],     # Secondary text labels & section labels
    "accent_labels": [],    # Accent colored labels
    "check_btns": [],       # Utility & preset buttons
    "dl_btns": [],          # Main download action buttons
    "dividers": [],         # Divider lines
    "textboxes": [],        # Batch URL textboxes
    "info_textboxes": [],   # Info & metadata textboxes
    "entries": [],          # Entry rows
}

def reg_widget(widget, category):
    """Register widget for instantaneous live recoloring."""
    if category in THEME_REGISTRY:
        THEME_REGISTRY[category].append(widget)
    return widget

def recolor_ui_live(name):
    """Recolor every widget in-memory across the entire application instantly."""
    _load_palette_tokens(name)

    # 1. Update Root, Navigation & Footers
    try:
        app.configure(fg_color=COL_DARK)
    except Exception:
        pass
    try:
        tabview.configure(
            fg_color=COL_DARK,
            segmented_button_fg_color=COL_PANEL,
            segmented_button_unselected_color=COL_PANEL,
            segmented_button_unselected_hover_color=COL_CHECK,
            segmented_button_selected_color=COL_DL,
            segmented_button_selected_hover_color=COL_DLH,
            text_color=COL_TEXT,
        )
    except Exception:
        pass
    try:
        tabview._segmented_button.configure(
            text_color=COL_TEXT,
            unselected_color=COL_PANEL,
            unselected_hover_color=COL_CHECK,
            selected_color=COL_DL,
            selected_hover_color=COL_DLH
        )
    except Exception:
        pass

    # Recursively recolor common interactive CTk controls
    def _walk_recolor(parent):
        try:
            children = parent.winfo_children()
        except Exception:
            return
        for w in children:
            try:
                if isinstance(w, ctk.CTkOptionMenu):
                    w.configure(fg_color=COL_CHECK, button_color=COL_DL, button_hover_color=COL_DLH,
                                text_color=COL_TEXT, dropdown_fg_color=COL_PANEL,
                                dropdown_hover_color=COL_CHECK, dropdown_text_color=COL_TEXT)
                elif isinstance(w, ctk.CTkCheckBox):
                    w.configure(fg_color=COL_DL, hover_color=COL_DLH, border_color=COL_MUTED, text_color=COL_TEXT)
                elif isinstance(w, ctk.CTkSlider):
                    w.configure(button_color=COL_ACCENT, button_hover_color=COL_DLH, progress_color=COL_DL, fg_color=COL_CHECK)
                elif isinstance(w, ctk.CTkEntry):
                    w.configure(fg_color=COL_DARK, border_color=COL_CHECK, text_color=COL_TEXT)
                elif isinstance(w, ctk.CTkScrollableFrame):
                    w.configure(scrollbar_button_color=COL_CHECK, scrollbar_button_hover_color=COL_DL)
            except Exception:
                pass
            _walk_recolor(w)

    _walk_recolor(app)

    try:
        footer.configure(fg_color=COL_FOOTER)
        progress_bar.configure(fg_color=COL_PANEL, progress_color=COL_ACCENT)
        pct_label.configure(fg_color=COL_FOOTER, text_color=COL_ACCENT)
        status_label.configure(text_color=COL_MUTED)
        dl_counter_label.configure(text_color=COL_MUTED)
        btn_queue.configure(fg_color=COL_ACCENT)
    except Exception:
        pass

    # 2. Update Registered UI Components
    for w in list(THEME_REGISTRY["panels"]):
        try:
            if w.winfo_exists(): w.configure(fg_color=COL_PANEL)
        except Exception: pass

    for w in list(THEME_REGISTRY["dark_containers"]):
        try:
            if w.winfo_exists(): w.configure(fg_color=COL_DARK)
        except Exception: pass

    for w in list(THEME_REGISTRY["text_labels"]):
        try:
            if w.winfo_exists(): w.configure(text_color=COL_TEXT)
        except Exception: pass

    for w in list(THEME_REGISTRY["muted_labels"]):
        try:
            if w.winfo_exists(): w.configure(text_color=COL_MUTED)
        except Exception: pass

    for w in list(THEME_REGISTRY["accent_labels"]):
        try:
            if w.winfo_exists(): w.configure(text_color=COL_ACCENT)
        except Exception: pass

    for w in list(THEME_REGISTRY["check_btns"]):
        try:
            if w.winfo_exists(): w.configure(fg_color=COL_CHECK, hover_color=COL_CHECKH, text_color=COL_TEXT)
        except Exception: pass

    for w in list(THEME_REGISTRY["dl_btns"]):
        try:
            if w.winfo_exists(): w.configure(fg_color=COL_DL, hover_color=COL_DLH)
        except Exception: pass

    for w in list(THEME_REGISTRY["dividers"]):
        try:
            if w.winfo_exists(): w.configure(fg_color=COL_CHECK)
        except Exception: pass

    for w in list(THEME_REGISTRY["textboxes"]):
        try:
            if w.winfo_exists(): w.configure(fg_color=COL_DARK, text_color=COL_TEXT)
        except Exception: pass

    for w in list(THEME_REGISTRY["info_textboxes"]):
        try:
            if w.winfo_exists(): w.configure(fg_color=COL_DARK, text_color=COL_ACCENT)
        except Exception: pass

    for w in list(THEME_REGISTRY["entries"]):
        try:
            if w.winfo_exists(): w.configure(text_color=COL_TEXT)
        except Exception: pass

    # 3. Dynamic Lists / Cards Refresh
    try:
        refresh_history_tab()
    except Exception:
        pass
    try:
        refresh_queue_tab()
    except Exception:
        pass

    # 4. Update Settings Tab Theme Card Highlights
    for pname, pcard in _pal_cards_dict.items():
        try:
            pcard.configure(border_width=2 if pname == name else 0)
        except Exception:
            pass

    set_status(f"✔ Theme switched to {name} live.", COL_SUCCESS, "Settings")

# ==========================================
#  ARABIC / ANY-LAYOUT PASTE FIX
# ==========================================
def _global_paste_handler(event):
    if event.keycode != 86:
        return
    widget = event.widget
    try:
        text = app.clipboard_get()
        if hasattr(widget, 'delete') and hasattr(widget, 'insert'):
            try:
                widget.delete("sel.first", "sel.last")
            except Exception:
                pass
            try:
                idx = widget.index("insert")
                widget.insert(idx, text)
            except Exception:
                widget.insert("end", text)
            return "break"
    except Exception:
        pass

def _install_paste_fix():
    app.bind_all("<Control-KeyPress>", _global_paste_handler, add="+")
    app.bind_all("<Control-KeyPress-v>", lambda e: None)
    app.bind_all("<Control-KeyPress-V>", lambda e: None)

# ==========================================
#  INDETERMINATE PROGRESS PULSE
#  Shows animated bar while fetching metadata
# ==========================================
def _start_pulse():
    global _pulse_running
    _pulse_running = True
    _pulse_step(0, 1)

def _pulse_step(val, direction):
    if not _pulse_running:
        return
    progress_bar.set(val)
    new_val = val + direction * 0.015
    if new_val >= 1.0:
        new_val, direction = 1.0, -1
    elif new_val <= 0.0:
        new_val, direction = 0.0, 1
    app.after(16, lambda: _pulse_step(new_val, direction))

def _stop_pulse():
    global _pulse_running
    _pulse_running = False
    progress_bar.set(0)
    pct_label.configure(text=" 0% ")

# ==========================================
#  PERSISTENT SETTINGS (UI serializer)
# ==========================================
def save_settings():
    """Serialize all Settings-tab controls to disk."""
    try:
        data = {
            "cookie_browser": global_cookie_var.get(),
            "cookie_file":    global_cookie_file_var.get(),
            "max_downloads":  global_max_downloads_var.get(),
            "ratelimit":      global_ratelimit_entry.get(),
            "retries":        global_retries_var.get(),
            "concurrent":     global_concurrent_var.get(),
            "archive":        global_archive_var.get(),
            "sponsorblock":   global_sponsorblock_var.get(),
            "embed_metadata": global_metadata_var.get(),
            "subtitle_mode":  global_sub_mode_var.get(),
            "notify_toast":   global_notify_toast_var.get(),
            "notify_sound":   global_notify_sound_var.get(),
            "proxy":          global_proxy_entry.get(),
            "palette":        _ACTIVE_PALETTE,
        }
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception:
        pass

# ==========================================
#  NOTIFIERS & UI HELPERS
# ==========================================
def send_notification(title, message):
    """Dispatch subtle sound chime and native Windows desktop toast notification."""
    # 1. Chime
    try:
        if 'global_notify_sound_var' in globals() and global_notify_sound_var.get():
            import winsound
            winsound.MessageBeep(winsound.MB_ICONASTERISK)
    except Exception:
        pass
    # 2. Toast
    try:
        if 'global_notify_toast_var' in globals() and global_notify_toast_var.get() and platform.system() == "Windows":
            def _toast():
                try:
                    ps_cmd = (
                        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null; "
                        "$template = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02); "
                        "$textNodes = $template.GetElementsByTagName('text'); "
                        "$textNodes.Item(0).AppendChild($template.CreateTextNode($args[0])) > $null; "
                        "$textNodes.Item(1).AppendChild($template.CreateTextNode($args[1])) > $null; "
                        "$toast = [Windows.UI.Notifications.ToastNotification]::new($template); "
                        "$notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('Hedra Downloader'); "
                        "$notifier.Show($toast)"
                    )
                    cmd = ['powershell', '-NoProfile', '-NonInteractive', '-WindowStyle', 'Hidden', '-Command', ps_cmd, str(title), str(message)]
                    subprocess.run(cmd, capture_output=True, creationflags=0x08000000 if os.name == 'nt' else 0)
                except Exception:
                    pass
            threading.Thread(target=_toast, daemon=True).start()
    except Exception:
        pass

# ==========================================
#  HELPERS
# ==========================================
def get_audio_bitrate(q_var):
    return AUDIO_BITRATE_MAP.get(q_var.get(), 256)

# ==========================================
#  CLIPBOARD PASTE HELPERS
# ==========================================
def bind_url_change_clear(entry, info_box, stale_banner=None, trimmer=None):
    def on_change(event):
        if event.keysym in ["Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R", "Up", "Down", "Left", "Right", "Tab"]: return
        text = info_box.get("1.0", "end").strip()
        if text and text not in ["—", "Analyzing…  please wait."]:
            update_info_box(info_box, "—", COL_MUTED)
            if stale_banner: stale_banner.configure(text="")
            if trimmer: trimmer.reset()
    entry.bind("<KeyRelease>", on_change)

vid_trimmer = None
aud_trimmer = None

def bind_text_change_clear(textbox, info_box, stale_banner=None):
    def on_change(event):
        if event.keysym in ["Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R", "Up", "Down", "Left", "Right", "Tab"]: return
        text = info_box.get("1.0", "end").strip()
        if text and text not in ["—", "Analyzing…  please wait."]:
            update_info_box(info_box, "—", COL_MUTED)
            if stale_banner: stale_banner.configure(text="")
    textbox.bind("<KeyRelease>", on_change)

def attach_auto_check(vars_list, entry_widget, check_action):
    timer_ref = [None]
    def _on_change(*_):
        try:
            val = entry_widget.get().strip()
        except TypeError:
            val = entry_widget.get("1.0", "end").strip()
        if val:
            if timer_ref[0] is not None:
                try: app.after_cancel(timer_ref[0])
                except Exception: pass
            timer_ref[0] = app.after(180, check_action)
    for v in vars_list:
        v.trace_add("write", _on_change)

_last_analyzed_meta = {}

def get_info_details(info_box, fallback_hint):
    if info_box in _last_analyzed_meta:
        meta = _last_analyzed_meta[info_box]
        title = meta.get("title") or fallback_hint
        size = meta.get("size") or "Unknown"
        return title, size
    text = info_box.get("1.0", "end").strip()
    title = fallback_hint
    size = "Unknown"
    if text and text not in ["—", "Analyzing…  please wait."]:
        for line in text.split("\n"):
            if line.startswith("Title:"):
                title = line.replace("Title:", "").strip()
            elif line.startswith("Size:"):
                size = line.replace("Size:", "").strip()
            elif line.startswith("Total:"):
                size = line.split("   (")[0].replace("Total:", "").strip()
    return title, size

def paste_from_clipboard(entry_widget):
    try:
        text = app.clipboard_get()
        entry_widget.delete(0, "end")
        entry_widget.insert(0, text.strip())
    except Exception:
        pass

def paste_to_textbox(textbox_widget):
    try:
        text = app.clipboard_get()
        textbox_widget.configure(state="normal")
        textbox_widget.delete("1.0", "end")
        textbox_widget.insert("1.0", text.strip())
    except Exception:
        pass

# ==========================================
#  STATUS BAR  (per-tab aware)
# ==========================================
def set_status(text, color=COL_MUTED, tab=None):
    status_label.configure(text=text, text_color=color)
    if tab:
        _tab_status[tab] = (text, color)

def on_tab_change():
    current = tabview.get()
    txt, col = _tab_status.get(current, ("Ready.", COL_MUTED))
    status_label.configure(text=txt, text_color=col)

def toggle_ui(state="normal"):
    for btn in MANAGED_BUTTONS:
        btn.configure(state=state)

def trigger_stop():
    cancel_event.set()
    global_queue.queue_cancel.set()
    for jid, ev in list(global_queue.cancel_events.items()):
        try: ev.set()
        except: pass
    kill_active_job_children()
    current = tabview.get()
    app.after(0, lambda: set_status("⏹  Aborting… cleaning up.", COL_ERR, current))

def update_info_box(widget, text, color=COL_ACCENT):
    widget.configure(state="normal")
    widget.delete("1.0", "end")
    widget.configure(text_color=color)
    widget.insert("1.0", text)
    widget.see("end")
    widget.configure(state="disabled")

def _increment_session_counter():
    global _session_dl_count
    _session_dl_count += 1
    dl_counter_label.configure(text=f"↓  {_session_dl_count} completed this session")

# ==========================================
#  STALE-SIZE WARNING
# ==========================================
def make_stale_callback(info_box_widget, stale_banner_widget=None):
    def _on_change(*_):
        try:
            info_box_widget.configure(state="normal")
            current_text = info_box_widget.get("1.0", "end").strip()
            info_box_widget.configure(state="disabled")
        except Exception:
            current_text = ""
        ignore = {"—", "", "Analyzing…  please wait."}
        if current_text and current_text not in ignore:
            if stale_banner_widget:
                # Playlist tabs: show the amber banner panel
                try:
                    stale_banner_widget.configure(
                        text="⚠  Quality / format changed — re-fetch checklist for accurate sizes.")
                except Exception:
                    pass
            else:
                # Single / batch tabs: overwrite info box with amber warning
                update_info_box(
                    info_box_widget,
                    "⚠  Quality / format changed — re-check size before downloading.",
                    COL_WARN)
    return _on_change

def attach_stale_traces(vars_list, info_box, stale_banner=None):
    cb = make_stale_callback(info_box, stale_banner)
    for v in vars_list:
        v.trace_add("write", cb)

# ==========================================
#  SITE LOGO LOADER  (Settings → Supported Websites)
# ==========================================
_site_logo_cache = {}

def _load_site_logo(domain, label_widget, accent_color):
    """Load or fetch a 28×28 site icon with local caching."""
    if not PIL_AVAILABLE:
        return
    local_icon = os.path.join(ICONS_DIR, f"{domain}.png")
    
    def _apply_image(img_obj):
        try:
            if img_obj.size != (28, 28):
                img_obj = img_obj.resize((28, 28), Image.LANCZOS)
            ctk_img = ctk.CTkImage(light_image=img_obj, dark_image=img_obj, size=(28, 28))
            _site_logo_cache[domain] = ctk_img
            if label_widget.winfo_exists():
                label_widget._logo_ref = ctk_img
                label_widget.configure(image=ctk_img, text="", width=28)
        except Exception:
            pass

    # 1. Check memory cache
    if domain in _site_logo_cache:
        ctk_img = _site_logo_cache[domain]
        label_widget._logo_ref = ctk_img
        label_widget.configure(image=ctk_img, text="", width=28)
        return

    # 2. Check disk cache
    if os.path.isfile(local_icon):
        try:
            with Image.open(local_icon) as orig:
                img = orig.convert("RGBA").copy()
            _apply_image(img)
            return
        except Exception:
            pass

    # 3. Fallback to network download
    def _fetch_remote():
        try:
            url = f"https://www.google.com/s2/favicons?domain={domain}&sz=64"
            req = urllib.request.Request(
                url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
            )
            with urllib.request.urlopen(req, timeout=6) as resp:
                data = resp.read()
            with Image.open(io.BytesIO(data)) as orig:
                img = orig.convert("RGBA").copy()
            try:
                img.save(local_icon, format="PNG")
            except Exception:
                pass
            app.after(0, lambda: _apply_image(img))
        except Exception:
            pass

    threading.Thread(target=_fetch_remote, daemon=True).start()

# ==========================================
#  THUMBNAIL HELPER
#  Works for all tabs — shared function.
# ==========================================
def show_thumbnail(thumb_url, label_widget):
    """Fetch and display a thumbnail. Falls back gracefully if PIL absent."""
    if not PIL_AVAILABLE or not thumb_url:
        app.after(0, lambda: label_widget.configure(
            text="Install Pillow\nfor previews", text_color=COL_MUTED))
        return
    def _fetch():
        try:
            req = urllib.request.Request(
                thumb_url,
                headers={"User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0.0.0 Safari/537.36"
                )}
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = resp.read()
            img = Image.open(io.BytesIO(data)).convert("RGB")
            w, h   = img.size
            target = (w, int(w * 9 / 16))
            if h > target[1]:
                top = (h - target[1]) // 2
                img = img.crop((0, top, w, top + target[1]))
            img     = img.resize((264, 148), Image.LANCZOS)
            ctk_img = ctk.CTkImage(light_image=img, dark_image=img, size=(264, 148))
            label_widget._thumb_ref = ctk_img
            app.after(0, lambda: label_widget.configure(image=ctk_img, text=""))
        except Exception:
            app.after(0, lambda: label_widget.configure(
                text="Preview\nunavailable", text_color=COL_MUTED))
    threading.Thread(target=_fetch, daemon=True).start()

def make_thumb_panel(parent, placeholder="Thumbnail\nappears here"):
    """Creates a 284×172 thumbnail panel and returns the CTkLabel inside it."""
    frame = ctk.CTkFrame(parent, fg_color=COL_PANEL, corner_radius=8,
                          width=284, height=172)
    frame.pack(side="right", padx=(14, 0), pady=(18, 0))
    frame.pack_propagate(False)
    lbl = ctk.CTkLabel(frame, text=placeholder,
                        text_color=COL_MUTED,
                        font=("Segoe UI", 10), width=264, height=148)
    lbl.pack(expand=True)
    return lbl

# ==========================================
#  PROGRESS HOOK
# ==========================================
_last_finished_info = {}
_last_downloading_size = "Unknown"

def progress_hook(d):
    global _last_finished_info, _last_downloading_size
    if cancel_event.is_set() or global_queue.queue_cancel.is_set():
        raise ValueError("PROCESS_CANCELLED")

    def strip_ansi(text):
        if not isinstance(text, str): return text
        return re.sub(r'\x1b\[[0-9;]*m', '', text)

    if d['status'] == 'downloading':
        percent_str = strip_ansi(d.get('_percent_str', '0%')).strip()
        speed       = strip_ansi(d.get('_speed_str', 'N/A')).strip()
        eta         = strip_ansi(d.get('_eta_str', 'N/A')).strip()
        total       = strip_ansi(d.get('_total_bytes_str') or
                                 d.get('_total_bytes_estimate_str') or 'Unknown').strip()
        _last_downloading_size = total
        try:
            percent_float = float(percent_str.replace('%', '')) / 100.0
        except ValueError:
            percent_float = 0.0

        playlist_idx   = d.get('info_dict', {}).get('playlist_index')
        playlist_count = d.get('info_dict', {}).get('playlist_count')
        prefix = f"[{playlist_idx}/{playlist_count}]  " if playlist_idx and playlist_count else ""
        status_text = f"{prefix}↓  {percent_str}  ({total})   Speed: {speed}   ETA: {eta}"
        title_pct   = percent_str.replace(' ', '')

        app.after(0, lambda pf=percent_float, st=status_text, tp=title_pct: (
            progress_bar.set(pf),
            pct_label.configure(text=f" {tp} "),
            status_label.configure(text=st, text_color=COL_SUCCESS),
            app.title(f"[{tp}] Hedra Downloader ULTIMATE {APP_VERSION}"),
        ))

    elif d['status'] == 'finished':
        title = d.get('info_dict', {}).get('title', 'Unknown')
        
        final_bytes = d.get('total_bytes') or d.get('downloaded_bytes')
        if final_bytes:
            total = format_size(final_bytes)
        else:
            total = _last_downloading_size
            
        if total and isinstance(total, str):
            total = strip_ansi(total).strip()
            
        _last_finished_info = {'title': title, 'size': total}
        
        app.after(0, lambda: (
            progress_bar.set(1.0),
            pct_label.configure(text=" 100% "),
            status_label.configure(
                text="✔  Download finished — FFmpeg is processing…",
                text_color=COL_ACCENT),
        ))

# ==========================================
#  GLOBAL OPTIONS READER
# ==========================================
def get_global_opts():
    opts = {}
    try:
        cookie_file = global_cookie_file_var.get().strip()
        if cookie_file and os.path.isfile(cookie_file):
            opts['cookiefile'] = cookie_file
        else:
            browser = global_cookie_var.get()
            if browser and browser != "None":
                opts['cookiesfrombrowser'] = (browser,)
    except Exception:
        pass
    rl = parse_rate_limit(global_ratelimit_entry.get())
    if rl:
        opts['ratelimit'] = rl
    try:
        opts['retries'] = int(global_retries_var.get())
    except ValueError:
        opts['retries'] = 3
    try:
        opts['concurrent_fragment_downloads'] = int(global_concurrent_var.get())
    except ValueError:
        opts['concurrent_fragment_downloads'] = 1
    if global_archive_var.get():
        opts['download_archive'] = ARCHIVE_FILE
    try:
        proxy = global_proxy_entry.get().strip()
        if proxy:
            opts['proxy'] = proxy
    except Exception:
        pass
    return opts

# ==========================================
#  OPTION BUILDERS
# ==========================================
def get_video_opts(q_var, sub_var, fmt_var, target_dir,
                   for_analysis=False, items_list=None, start_time=None, end_time=None):
    q_name     = q_var.get() if q_var else "Best Available"
    fmt        = build_video_format_selector(q_name)
    fmt_choice = fmt_var.get() if fmt_var else "Default"

    opts = {
        'format':          fmt,
        'noplaylist':      items_list is None,
        'ffmpeg_location': FFMPEG_DIR,
        'windowsfilenames': True,
        'nocolor':         True,
        'ignoreerrors':    False,
    }
    # Always include global options (cookies, proxy, retries) for analysis & downloads
    opts.update(get_global_opts())

    s_sec = parse_timestamp(start_time) if not for_analysis else None
    e_sec = parse_timestamp(end_time) if not for_analysis else None
    is_clip = (s_sec is not None or e_sec is not None)
    clip_tag = " [Clip]" if is_clip else ""

    if items_list:
        opts['playlist_items'] = items_list
        opts['outtmpl'] = os.path.join(
            target_dir, '%(playlist_title).100s',
            f'%(playlist_index)02d - %(title).110s{clip_tag}.%(ext)s')
    else:
        opts['outtmpl'] = os.path.join(target_dir, f'%(title).140s{clip_tag}.%(ext)s')

    if not for_analysis:
        opts['progress_hooks'] = [progress_hook]
        
        if is_clip:
            opts['download_sections'] = f"*{s_sec or 0.0}-{e_sec if e_sec is not None else 'inf'}"
            # Mid-video clips start on a keyframe-aligned HLS segment, which can
            # leave several seconds of video pre-roll before the audio starts.
            # Re-encode at the cut points to make the clip start exactly where
            # requested. Clips starting at 0 need no seek, so keep them untouched
            # (faster and no re-encode).
            opts['force_keyframes_at_cuts'] = bool(s_sec and s_sec > 0.01)
            # yt-dlp routes --download-sections through the ffmpeg downloader, which
            # issues one open-ended googlevideo request that stalls/throttles on
            # mid-video clips. Prefer HLS (m3u8) formats instead: they use bounded
            # segment requests, so clips start immediately.
            target_res = QUALITY_HEIGHT_MAP.get(q_name) or 4320
            opts['format_sort'] = [f'res:{target_res}', 'proto:m3u8', 'vcodec:avc1']

        postprocessors = []

        sub_choice = sub_var.get() if sub_var else "None"
        if sub_choice not in ("None", "[MKV Required]", "MKV Only"):
            lang_codes = SUBTITLE_LANG_MAP.get(sub_choice, ["en"])
            opts['writesubtitles'] = True
            opts['writeautomaticsub'] = True
            opts['subtitleslangs'] = lang_codes
            opts['ignoreerrors'] = 'only_download'
                
            sub_mode = global_sub_mode_var.get() if 'global_sub_mode_var' in globals() else "Embed in Video"
            
            if "Separate .srt" in sub_mode:
                opts['subtitlesformat'] = 'srt'
                postprocessors.append({'key': 'FFmpegSubtitlesConvertor', 'format': 'srt'})
            elif "Separate .vtt" in sub_mode:
                opts['subtitlesformat'] = 'vtt'
            elif "Embed + .srt" in sub_mode:
                opts['subtitlesformat'] = 'srt'
                postprocessors.append({'key': 'FFmpegSubtitlesConvertor', 'format': 'srt'})
                # For clips the app embeds the subtitles itself after rebasing
                # their timestamps to the clip start (see _finalize_clip).
                if not is_clip:
                    postprocessors.append({'key': 'FFmpegEmbedSubtitle', 'already_have_subtitle': True})
                if fmt_choice == "mkv":
                    opts['merge_output_format'] = 'mkv'
                elif fmt_choice == "mp4":
                    opts['merge_output_format'] = 'mp4'
            else:  # "Embed in Video"
                postprocessors.append({'key': 'FFmpegSubtitlesConvertor', 'format': 'srt'})
                if not is_clip:
                    postprocessors.append({'key': 'FFmpegEmbedSubtitle', 'already_have_subtitle': False})
                if fmt_choice == "mkv":
                    opts['merge_output_format'] = 'mkv'
                elif fmt_choice == "mp4":
                    opts['merge_output_format'] = 'mp4'
            if is_clip:
                # Clip subtitles are embedded by the app (MKV only), so ensure the
                # merged container is MKV even when Format is "Default".
                opts['merge_output_format'] = 'mkv'
        elif fmt_choice != "Default":
            opts['merge_output_format'] = fmt_choice
            
        if global_sponsorblock_var.get():
            postprocessors.append({'key': 'SponsorBlock', 'categories': ['sponsor', 'intro', 'outro']})
        if global_metadata_var.get():
            opts['writethumbnail'] = True
            postprocessors.append({'key': 'FFmpegMetadata', 'add_chapters': True, 'add_metadata': True})
            postprocessors.append({'key': 'EmbedThumbnail', 'already_have_thumbnail': False})
            
        if postprocessors:
            opts['postprocessors'] = postprocessors

    return opts

def get_audio_opts(q_var, fmt_var, target_dir,
                   for_analysis=False, items_list=None, start_time=None, end_time=None):
    aq_label   = q_var.get()
    aq         = AUDIO_QUALITY_MAP.get(aq_label, "0")
    fmt_choice = fmt_var.get()

    opts = {
        'format':          'bestaudio/best',
        'noplaylist':      items_list is None,
        'ffmpeg_location': FFMPEG_DIR,
        'windowsfilenames': True,
        'nocolor':         True,
        'ignoreerrors':    False,
    }
    # Always include global options (cookies, proxy, retries) for analysis & downloads
    opts.update(get_global_opts())

    s_sec = parse_timestamp(start_time) if not for_analysis else None
    e_sec = parse_timestamp(end_time) if not for_analysis else None
    is_clip = (s_sec is not None or e_sec is not None)
    clip_tag = " [Clip]" if is_clip else ""

    if items_list:
        opts['playlist_items'] = items_list
        opts['outtmpl'] = os.path.join(
            target_dir, '%(playlist_title).100s',
            f'%(playlist_index)02d - %(title).110s{clip_tag}.%(ext)s')
    else:
        opts['outtmpl'] = os.path.join(target_dir, f'%(title).140s{clip_tag}.%(ext)s')

    if not for_analysis:
        opts['progress_hooks'] = [progress_hook]
        
        if is_clip:
            opts['download_sections'] = f"*{s_sec or 0.0}-{e_sec if e_sec is not None else 'inf'}"
            opts['force_keyframes_at_cuts'] = False
            # Same HLS workaround as video clips: avoid the ffmpeg downloader
            # stalling on mid-video sections.
            opts['format_sort'] = ['proto:m3u8']

        postprocessors = [
            {'key': 'FFmpegExtractAudio',
             'preferredcodec': fmt_choice, 'preferredquality': aq},
        ]
        
        if global_sponsorblock_var.get():
            postprocessors.append({'key': 'SponsorBlock', 'categories': ['sponsor', 'intro', 'outro']})
        if global_metadata_var.get():
            if fmt_choice != "wav":
                opts['writethumbnail'] = True
            postprocessors.append({'key': 'FFmpegMetadata', 'add_chapters': True, 'add_metadata': True})
            if fmt_choice != "wav":
                postprocessors.append({'key': 'EmbedThumbnail', 'already_have_thumbnail': False})
            
        opts['postprocessors'] = postprocessors

    return opts

# ==========================================
#  CLIP / FILENAME HELPERS
# ==========================================
def _norm_name_key(text):
    """Normalize a filename for collision checks (ignore punctuation/spacing)."""
    return re.sub(r'[\W_]+', '', str(text).lower(), flags=re.UNICODE)


def _safe_literal_name(text):
    """Make a title safe to use as a literal yt-dlp output template."""
    table = {'<': '＜', '>': '＞', ':': '：', '"': '＂', '/': '／',
             '\\': '＼', '|': '｜', '?': '？', '*': '＊'}
    out = ''.join(table.get(c, c) for c in str(text))
    out = re.sub(r'[\x00-\x1f]', '', out).strip().rstrip('. ')
    return out.replace('%', '%%')


def _unique_outtmpl(outtmpl, title, clip_tag=""):
    """If the output name is already taken, return a template with ' (2)', ' (3)'...

    yt-dlp silently skips an existing target (and postprocessors can then fail),
    so re-downloading the same clip for a different subtitle language needs a
    distinct filename.
    """
    if not outtmpl or not title or '%(playlist' in outtmpl:
        return outtmpl
    directory = os.path.dirname(outtmpl) or '.'
    try:
        existing = {_norm_name_key(os.path.splitext(f)[0]) for f in os.listdir(directory)}
    except Exception:
        return outtmpl
    width_match = re.search(r'%\(title\)(?:\.(\d+))?s', outtmpl)
    width = int(width_match.group(1)) if (width_match and width_match.group(1)) else 140
    base = _safe_literal_name(str(title)[:width]) + clip_tag
    n = 1
    while True:
        cand = base if n == 1 else f"{base} ({n})"
        if _norm_name_key(cand) not in existing:
            break
        n += 1
    if n == 1:
        return outtmpl
    return os.path.join(directory, cand + '.%(ext)s')


_SUB_TIME_RE = re.compile(r'(\d{1,3}):(\d{2}):(\d{2})[,.](\d{1,3})')


def _parse_sub_time(text):
    s = str(text).strip().replace(',', '.')
    m = _SUB_TIME_RE.search(s)
    if m:
        h, mi, sec, ms = m.groups()
        return int(h) * 3600 + int(mi) * 60 + int(sec) + int(ms.ljust(3, '0')) / 1000.0
    parts = s.split(':')
    try:
        if len(parts) == 2:
            return int(parts[0]) * 60 + float(parts[1])
        if len(parts) == 1:
            return float(parts[0])
    except Exception:
        pass
    return 0.0


def _format_sub_time(seconds, comma=True):
    seconds = max(0.0, float(seconds))
    total_ms = int(round(seconds * 1000))
    h, rem = divmod(total_ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    sep = ',' if comma else '.'
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def _shift_subtitle_file(path, offset, clip_dur):
    """Shift an SRT/VTT file so timestamps are relative to the clip start.

    yt-dlp downloads the full subtitle track for ``--download-sections`` and does
    not rebase it, so clip subtitles would otherwise show text from the beginning
    of the original video.
    """
    try:
        raw = open(path, encoding='utf-8-sig', errors='replace').read()
    except Exception:
        return
    raw = raw.replace('\r\n', '\n').replace('\r', '\n')
    is_vtt = path.lower().endswith('.vtt')
    cues = []
    for block in re.split(r'\n\s*\n', raw.strip()):
        lines = block.split('\n')
        ti = next((i for i, ln in enumerate(lines) if '-->' in ln), None)
        if ti is None:
            continue
        hm = re.match(r'\s*([0-9:.,]+)\s*-->\s*([0-9:.,]+)', lines[ti])
        if not hm:
            continue
        start = _parse_sub_time(hm.group(1)) - offset
        end = _parse_sub_time(hm.group(2)) - offset
        if end <= 0 or start >= clip_dur:
            continue
        start = max(0.0, start)
        end = min(float(clip_dur), end)
        if end <= start:
            continue
        text = '\n'.join(lines[ti + 1:]).strip('\n')
        if text.strip():
            cues.append((start, end, text))
    cues.sort(key=lambda c: c[0])
    chunks = []
    if is_vtt:
        chunks.append('WEBVTT\n')
    for i, (start, end, text) in enumerate(cues, 1):
        chunks.append(f"{i}\n{_format_sub_time(start, not is_vtt)} --> "
                      f"{_format_sub_time(end, not is_vtt)}\n{text}")
    try:
        with open(path, 'w', encoding='utf-8', newline='\n') as f:
            f.write('\n\n'.join(chunks) + ('\n' if chunks else ''))
    except Exception:
        pass


def _find_clip_subs(fpath):
    """Return sidecar subtitle files written next to the downloaded clip."""
    directory, name = os.path.split(fpath)
    stem = os.path.splitext(name)[0]
    found = []
    try:
        for f in os.listdir(directory):
            if f.startswith(stem + '.') and f.lower().endswith(('.srt', '.vtt')):
                found.append(os.path.join(directory, f))
    except Exception:
        pass
    return sorted(found)


_SUB_LANG3 = {'en': 'eng', 'ar': 'ara', 'es': 'spa', 'fr': 'fra', 'de': 'deu',
              'ja': 'jpn', 'zh': 'zho', 'pt': 'por', 'ru': 'rus', 'ko': 'kor',
              'it': 'ita', 'tr': 'tur', 'hi': 'hin'}


def _sub_lang_code(path, fpath):
    stem = os.path.splitext(os.path.basename(fpath))[0]
    name = os.path.basename(path)
    code = os.path.splitext(name[len(stem) + 1:] if name.startswith(stem + '.') else name)[0]
    return _SUB_LANG3.get(code.split('-')[0].lower(), code[:3].lower() or 'und')


def _finalize_clip(fpath, start_sec, end_sec, ffmpeg_exe):
    """Rebase subtitles to the clip, embed them, and fix container durations."""
    clip_dur = max(0.0, float(end_sec) - float(start_sec))
    subs = _find_clip_subs(fpath)
    for sub in subs:
        _shift_subtitle_file(sub, float(start_sec), clip_dur)
    try:
        mode = global_sub_mode_var.get() if 'global_sub_mode_var' in globals() else "Embed in Video"
    except Exception:
        mode = "Embed in Video"
    embed = bool(subs) and (("Embed in Video" in mode) or ("Embed + .srt" in mode))
    if embed and not fpath.lower().endswith('.mkv'):
        embed = False
    disk_sec = get_media_duration_seconds(fpath)
    need_trim = disk_sec is None or disk_sec > clip_dur + 1.0
    if not embed and not need_trim:
        return
    directory, name = os.path.split(fpath)
    stem, ext = os.path.splitext(name)
    tmp = os.path.join(directory, f"{stem}_final{ext}")
    cflags = 0x08000000 if os.name == 'nt' else 0
    cmd = [ffmpeg_exe, "-y", "-i", fpath]
    if embed:
        for sub in subs:
            cmd.extend(["-i", sub])
    cmd.extend(["-t", f"{clip_dur:.3f}", "-map", "0"])
    if embed:
        for i in range(len(subs)):
            cmd.extend(["-map", f"{i + 1}:s:0"])
    cmd.extend(["-c", "copy"])
    if embed:
        cmd.extend(["-c:s", "srt"])
        for i, sub in enumerate(subs):
            cmd.extend([f"-metadata:s:s:{i}", f"language={_sub_lang_code(sub, fpath)}"])
        if subs:
            cmd.extend(["-disposition:s:0", "default"])
    cmd.extend(["-map_metadata", "0", "-map_chapters", "-1",
                "-avoid_negative_ts", "make_zero", tmp])
    try:
        res = subprocess.run(cmd, capture_output=True, creationflags=cflags)
    except Exception:
        return
    if res.returncode == 0 and os.path.isfile(tmp) and os.path.getsize(tmp) > 1024:
        os.replace(tmp, fpath)
    elif os.path.isfile(tmp):
        try:
            os.remove(tmp)
        except Exception:
            pass


queue_box_ref = None
_speed_history = [0.0] * 40
_peak_session_speed = 0.0
speed_canvas_ref = None
lbl_q_speed_ref = None
lbl_q_peak_ref = None
lbl_q_active_ref = None
lbl_q_pending_ref = None
lbl_q_total_ref = None
_queue_ui_widgets = {}

def _draw_speed_graph():
    if speed_canvas_ref is None or not speed_canvas_ref.winfo_exists(): return
    cv = speed_canvas_ref
    w = cv.winfo_width()
    h = cv.winfo_height()
    if w <= 10: w = 450
    if h <= 10: h = 65
    cv.delete("all")
    
    # Grid lines
    for frac in [0.33, 0.66]:
        gy = int(h * frac)
        cv.create_line(0, gy, w, gy, fill="#151E30", dash=(2, 4))
        
    max_val = max(max(_speed_history), 512 * 1024)
    points = []
    n = len(_speed_history)
    step = w / max(1, n - 1)
    
    for i, s in enumerate(_speed_history):
        x = int(i * step)
        y = int(h - (s / max_val) * (h - 12) - 6)
        points.extend([x, y])
        
    if len(points) >= 4:
        poly_pts = [0, h] + points + [w, h]
        cv.create_polygon(poly_pts, fill="#082038", outline="")
        cv.create_line(points, fill=COL_ACCENT, width=2, smooth=True)
        lx, ly = points[-2], points[-1]
        cv.create_oval(lx - 3, ly - 3, lx + 3, ly + 3, fill=COL_SUCCESS, outline="")
        
    cv.create_text(w - 6, 8, text=f"{format_size(max_val)}/s", fill=COL_MUTED, font=("Segoe UI", 9), anchor="ne")

def update_queue_ui_periodic():
    global _peak_session_speed
    if queue_box_ref is None or not queue_box_ref.winfo_exists(): return
    
    current_speed = 0.0
    jobs_snap = global_queue.get_jobs_snapshot()
    for job in jobs_snap:
        jid = job.get('id')
        if jid in _queue_ui_widgets:
            w = _queue_ui_widgets[jid]
            lbl = w.get("status_lbl")
            pb = w.get("pb")
            if lbl and lbl.winfo_exists():
                c = COL_ACCENT if job['status'] == "Downloading" else COL_MUTED
                if job['status'] == "Completed": c = COL_SUCCESS
                if job['status'] in ["Error", "Cancelled"]: c = COL_ERR
                if job['status'] == "Paused": c = COL_WARN
                lbl.configure(text=f"{job['status']}  |  {job.get('progress_text', '')}", text_color=c)
            
            if pb and pb.winfo_exists():
                pct = job.get('progress_pct', 0.0)
                pb.set(pct)
                if job['status'] == "Downloading":
                    pb.configure(progress_color=COL_ACCENT)
                elif job['status'] == "Paused":
                    pb.configure(progress_color=COL_WARN)
                elif job['status'] == "Completed":
                    pb.configure(progress_color=COL_SUCCESS)
                else:
                    pb.configure(progress_color=COL_ERR)
                    
        if job['status'] == "Downloading":
            current_speed += float(job.get('speed_bytes', 0.0))
            
    # Update global progress bar
    active_jobs = [j for j in jobs_snap if j['status'] == 'Downloading']
    pending_jobs = [j for j in jobs_snap if j['status'] == 'Pending']
    if active_jobs:
        avg_pct = sum(j.get('progress_pct', 0.0) for j in active_jobs) / len(active_jobs)
        progress_bar.set(avg_pct)
        pct_label.configure(text=f" {int(avg_pct*100)}% ")
    elif not any(j['status'] in ['Pending', 'Paused'] for j in jobs_snap) and any(j['status'] == 'Completed' for j in jobs_snap):
        progress_bar.set(1.0)
        pct_label.configure(text=" 100% ")

    # ── Update network graph & metrics ──
    _speed_history.pop(0)
    _speed_history.append(current_speed)
    if current_speed > _peak_session_speed:
        _peak_session_speed = current_speed
        
    if lbl_q_speed_ref and lbl_q_speed_ref.winfo_exists():
        lbl_q_speed_ref.configure(text=f"⚡ Speed: {format_size(current_speed)}/s" if current_speed > 0 else "⚡ Speed: 0 B/s")
    if lbl_q_peak_ref and lbl_q_peak_ref.winfo_exists():
        lbl_q_peak_ref.configure(text=f"▲ Peak: {format_size(_peak_session_speed)}/s")
    if lbl_q_active_ref and lbl_q_active_ref.winfo_exists():
        lbl_q_active_ref.configure(text=f"⬇ Active: {len(active_jobs)}")
    if lbl_q_pending_ref and lbl_q_pending_ref.winfo_exists():
        lbl_q_pending_ref.configure(text=f"⏳ Pending: {len(pending_jobs)}")
    if lbl_q_total_ref and lbl_q_total_ref.winfo_exists():
        lbl_q_total_ref.configure(text=f"📦 Session: {_session_dl_count} completed")

    _draw_speed_graph()
    app.after(500, update_queue_ui_periodic)

queue_search_var = None
queue_filter_var = None

def refresh_queue_tab():
    if queue_box_ref is None: return
    for w in queue_box_ref.winfo_children(): w.destroy()
    _queue_ui_widgets.clear()
    jobs_snap = global_queue.get_jobs_snapshot()
    if not jobs_snap:
        ctk.CTkLabel(queue_box_ref, text="Queue is empty.", text_color=COL_MUTED).pack(pady=20)
        return
        
    s_term = queue_search_var.get().strip().lower() if queue_search_var else ""
    s_filter = queue_filter_var.get() if queue_filter_var else "All"
    
    filtered_jobs = []
    for j in jobs_snap:
        if s_filter == "Active" and j.get("status") not in ["Pending", "Downloading"]:
            continue
        elif s_filter == "Paused" and j.get("status") != "Paused":
            continue
        elif s_filter == "Done" and j.get("status") != "Completed":
            continue
        elif s_filter == "Error" and j.get("status") not in ["Error", "Cancelled"]:
            continue
            
        if s_term:
            combined = f"{j.get('hint','')} {j.get('mode','')} {j.get('quality','')} {j.get('file_type','')} {j.get('status','')}".lower()
            if s_term not in combined:
                continue
        filtered_jobs.append(j)
        
    if not filtered_jobs:
        ctk.CTkLabel(queue_box_ref, text="No jobs matching your filter.", text_color=COL_MUTED).pack(pady=20)
        return
        
    for job in filtered_jobs:
        f = ctk.CTkFrame(queue_box_ref, fg_color=COL_PANEL, corner_radius=6)
        f.pack(fill="x", pady=4, padx=6)
        
        left = ctk.CTkFrame(f, fg_color="transparent")
        left.pack(side="left", fill="both", expand=True, padx=10, pady=8)
        
        title = job['hint']
        if len(title) > 65: title = title[:62] + "..."
        ctk.CTkLabel(left, text=title, font=("Segoe UI", 12, "bold"), anchor="w").pack(fill="x")
        
        info_parts = [f"Size: {job.get('size', 'Unknown')}", job.get('quality', '—'), job.get('file_type', '—')]
        if job.get('volume_boost') and "+" in job.get('volume_boost'):
            info_parts.append(f"🔊 {job.get('volume_boost')}")
        if job.get('trim_silence'):
            info_parts.append("✂ Trimmed")
        if job.get('segment'):
            info_parts.append(f"✂ {job.get('segment')}")
        info_str = "  |  ".join(info_parts)
        ctk.CTkLabel(left, text=info_str, font=("Consolas", 10), text_color=COL_MUTED, anchor="w").pack(fill="x")
        
        status_lbl = ctk.CTkLabel(left, text=f"{job['status']}  |  {job.get('progress_text', '')}", font=("Segoe UI", 11), anchor="w")
        status_lbl.pack(fill="x")
        
        pb = ctk.CTkProgressBar(left, height=6)
        pb.pack(fill="x", pady=(4,0))
        pb.set(job.get('progress_pct', 0.0))
        _queue_ui_widgets[job['id']] = {"status_lbl": status_lbl, "pb": pb}
        
        right = ctk.CTkFrame(f, fg_color="transparent")
        right.pack(side="right", padx=10)
        
        def make_cmds(jid=job['id']):
            return lambda: global_queue.pause(jid), lambda: global_queue.resume(jid), lambda: global_queue.cancel(jid)
        cmd_p, cmd_r, cmd_c = make_cmds()
        
        if job['status'] in ["Pending", "Downloading"]:
            ctk.CTkButton(right, text="Pause", width=60, height=28, command=cmd_p).pack(side="left", padx=2)
        elif job['status'] == "Paused":
            ctk.CTkButton(right, text="Resume", width=60, height=28, command=cmd_r).pack(side="left", padx=2)
        elif job['status'] == "Completed":
            fpath = job.get('fpath', '')
            if fpath and os.path.exists(fpath):
                ctk.CTkButton(right, text="▶ Play", width=55, height=28, font=("Segoe UI", 11, "bold"),
                              fg_color="#0F766E", hover_color="#115E59", text_color="#FFFFFF",
                              command=lambda fp=fpath: open_file_direct(fp)).pack(side="left", padx=2)
                ctk.CTkButton(right, text="📁", width=32, height=28, font=("Segoe UI", 11),
                              fg_color=COL_CHECK, hover_color=COL_CHECKH, text_color=COL_TEXT,
                              command=lambda fp=fpath: show_in_explorer(fp)).pack(side="left", padx=2)
        elif job['status'] in ["Error", "Cancelled"]:
            def make_retry(jid=job['id']):
                def _retry():
                    with global_queue._lock:
                        j = next((x for x in global_queue.jobs if x["id"] == jid), None)
                        if j:
                            j["status"] = "Pending"
                            j["progress_text"] = "Waiting in queue..."
                            j["progress_pct"] = 0.0
                    save_queue()
                    app.after(0, refresh_queue_tab)
                    global_queue.pump()
                return _retry
            ctk.CTkButton(right, text="🔄 Retry", width=65, height=28, font=("Segoe UI", 11),
                          fg_color=COL_CHECK, hover_color=COL_CHECKH, text_color=COL_TEXT,
                          command=make_retry()).pack(side="left", padx=2)
            
        ctk.CTkButton(right, text="✖", width=28, height=28, fg_color=COL_ERR, hover_color="#450A0A", command=cmd_c).pack(side="left", padx=2)

class JobQueue:
    def __init__(self):
        self._lock = threading.RLock()
        self.jobs = []
        self.active_workers = 0
        self.cancel_events = {}
        self.worker_threads = {}
        self.queue_cancel = threading.Event()
        
    def get_jobs_snapshot(self):
        with self._lock:
            return [dict(j) for j in self.jobs]

    def add(self, opts, links, folder_name, mode, hint, tab, size="Unknown", quality="—", file_type="—", start_paused=False, volume_boost="Normal (0 dB)", trim_silence=False, segment=None):
        cancel_event.clear()
        self.queue_cancel.clear()
        cleaned_links = [normalize_media_url(l) for l in links if l and str(l).strip()]
        hint_val = hint or (cleaned_links[0] if cleaned_links else "Download")
        if segment and '[clip]' not in str(hint_val).lower():
            hint_val = f"{hint_val} [Clip]"
        job = {
            "id": uuid.uuid4().hex,
            "opts": opts,
            "links": cleaned_links,
            "folder_name": folder_name,
            "mode": mode,
            "hint": hint_val,
            "tab": tab,
            "size": size,
            "quality": quality,
            "file_type": file_type,
            "status": "Paused" if start_paused else "Pending",
            "progress_text": "Paused" if start_paused else "Waiting in queue...",
            "volume_boost": volume_boost,
            "trim_silence": trim_silence,
            "segment": segment,
            "last_downloading_size": "Unknown"
        }
        with self._lock:
            self.jobs.append(job)
        save_queue()
        app.after(0, refresh_queue_tab)
        app.after(0, lambda: set_status("✔ Added to Queue.", COL_SUCCESS, tab))
        if not start_paused:
            self.pump()
        
    def pause(self, jid):
        with self._lock:
            j = next((x for x in self.jobs if x["id"]==jid), None)
            if not j: return
            if j["status"] == "Pending":
                j["status"] = "Paused"
                j["progress_text"] = "Paused."
            elif j["status"] == "Downloading":
                j["status"] = "Paused"
                if jid in self.cancel_events:
                    self.cancel_events[jid].set()
                kill_active_job_children()
        save_queue()
        app.after(0, refresh_queue_tab)
        
    def resume(self, jid):
        with self._lock:
            j = next((x for x in self.jobs if x["id"]==jid), None)
            if not j: return
            if j["status"] == "Paused":
                j["status"] = "Pending"
                j["progress_text"] = "Waiting in queue..."
            cancel_event.clear()
            self.queue_cancel.clear()
            if jid in self.cancel_events:
                self.cancel_events[jid].clear()
        save_queue()
        app.after(0, refresh_queue_tab)
        self.pump()
        
    def cancel(self, jid):
        with self._lock:
            j = next((x for x in self.jobs if x["id"]==jid), None)
            if not j: return
            if j["status"] == "Downloading":
                j["status"] = "Cancelled"
                j["progress_text"] = "Stopped."
                j["progress_pct"] = 0.0
                if jid in self.cancel_events:
                    self.cancel_events[jid].set()
                kill_active_job_children()
            else:
                self.jobs.remove(j)
        save_queue()
        app.after(0, refresh_queue_tab)
        app.after(50, self.pump)
        
    def clear_finished(self):
        with self._lock:
            self.jobs = [j for j in self.jobs if j["status"] not in ["Completed", "Error", "Cancelled"]]
        save_queue()
        app.after(0, refresh_queue_tab)
        
    def get_max_concurrent(self):
        try: return int(global_max_downloads_var.get())
        except: return 1

    def pump(self):
        with self._lock:
            # Always purge dead threads to prevent worker desynchronization
            self.worker_threads = {jid: t for jid, t in self.worker_threads.items() if t.is_alive()}
            self.active_workers = len(self.worker_threads)

            max_c = self.get_max_concurrent()
            while self.active_workers < max_c:
                nxt = next((x for x in self.jobs if x["status"] == "Pending"), None)
                if not nxt: break
                
                jid = nxt["id"]
                nxt["status"] = "Downloading"
                nxt["progress_text"] = "Starting..."
                self.active_workers += 1
                self.cancel_events[jid] = threading.Event()
                app.after(0, refresh_queue_tab)
                t = threading.Thread(target=self._worker, args=(nxt,), daemon=True)
                self.worker_threads[jid] = t
                t.start()
            
    def _worker(self, job):
        job["last_downloading_size"] = "Unknown"
        jid = job["id"]
        job_cancel = self.cancel_events.get(jid)
        
        last_hook_time = [0.0]

        def _job_progress_hook(d):
            if job_cancel and job_cancel.is_set():
                raise ValueError("PROCESS_CANCELLED")
            if cancel_event.is_set() or self.queue_cancel.is_set():
                raise ValueError("PROCESS_CANCELLED")
                
            def strip_ansi(text):
                if not isinstance(text, str): return text
                return re.sub(r'\x1b\[[0-9;]*m', '', text)
                
            filename = d.get('filename', '') or ''
            is_sub = any(filename.lower().endswith(ext) for ext in ['.srt', '.vtt', '.ass', '.lrc'])
            is_thumb = any(filename.lower().endswith(ext) for ext in ['.jpg', '.jpeg', '.png', '.webp'])

            playlist_idx   = d.get('info_dict', {}).get('playlist_index') or d.get('playlist_index')
            playlist_count = d.get('info_dict', {}).get('playlist_count') or d.get('playlist_count')
            prefix = f"[{playlist_idx}/{playlist_count}] " if playlist_idx and playlist_count else ""

            if d['status'] == 'downloading':
                percent_str = strip_ansi(d.get('_percent_str', '0%')).strip()
                speed       = strip_ansi(d.get('_speed_str', 'N/A')).strip()
                eta         = strip_ansi(d.get('_eta_str', 'N/A')).strip()
                total       = strip_ansi(d.get('_total_bytes_str') or
                                         d.get('_total_bytes_estimate_str') or 'Unknown').strip()
                job['last_downloading_size'] = total
                job['speed_bytes'] = d.get('speed') or 0
                if not is_sub and not is_thumb:
                    last_hook_time[0] = time.time()
                    try:
                        item_pct = float(percent_str.replace('%', '')) / 100.0
                        if playlist_idx and playlist_count and int(playlist_count) > 1:
                            new_pct = min(1.0, max(0.0, ((int(playlist_idx) - 1) + item_pct) / int(playlist_count)))
                        else:
                            new_pct = item_pct
                        # Keep progress monotonic for single-file downloads
                        if not (playlist_idx and playlist_count and int(playlist_count) > 1):
                            new_pct = max(job.get('progress_pct', 0.0), min(0.99, new_pct))
                        job['progress_pct'] = new_pct
                        pct_disp = int(new_pct * 100)
                        app.after(0, lambda p=new_pct, t=pct_disp: (progress_bar.set(p), pct_label.configure(text=f" {t}% ")))
                    except Exception:
                        pass
                    job['progress_text'] = f"{prefix}{percent_str}  |  {speed}  |  ETA: {eta}"
                else:
                    job['progress_text'] = f"{prefix}Fetching subtitles/thumbnails... ({speed})"
                
            elif d['status'] == 'finished':
                if not is_sub and not is_thumb:
                    last_hook_time[0] = time.time()
                    if playlist_idx and playlist_count and int(playlist_count) > 1:
                        job['progress_pct'] = min(1.0, float(int(playlist_idx)) / int(playlist_count))
                    else:
                        job['progress_pct'] = 1.0
                    job['speed_bytes'] = 0
                    job['progress_text'] = f"{prefix}Muxing & finalizing..." if prefix else "Muxing & finalizing..."
                else:
                    job['progress_text'] = f"{prefix}Fetching subtitles/thumbnails..."

        opts_copy = dict(job["opts"])
        hooks = opts_copy.get("progress_hooks", [])
        opts_copy["progress_hooks"] = [h for h in hooks if h != progress_hook] + [_job_progress_hook]

        app.after(0, lambda: progress_bar.set(0))
        app.after(0, lambda: set_status(f"Downloading: {job['hint']}", COL_ACCENT, job['tab']))
        
        stop_watchdog = threading.Event()
        
        def _watchdog_loop():
            tgt_dir = job.get("target_dir") or (AUD_DIR if "Audio" in job.get("mode", "") else VID_DIR)
            est_bytes = 0
            sz_str = job.get("size", "")
            if sz_str and sz_str != "Unknown":
                try:
                    m = re.search(r'([\d.]+)\s*(MB|KB|GB)', sz_str, re.I)
                    if m:
                        val, unit = float(m.group(1)), m.group(2).upper()
                        mult = {"GB": 1024**3, "MB": 1024**2, "KB": 1024}.get(unit, 1024**2)
                        est_bytes = int(val * mult)
                except Exception:
                    pass

            last_bytes = 0
            last_time = time.time()
            
            while not stop_watchdog.is_set():
                if (job_cancel and job_cancel.is_set()) or cancel_event.is_set() or self.queue_cancel.is_set():
                    kill_active_job_children()
                    break
                    
                try:
                    if os.path.isdir(tgt_dir):
                        parts = [os.path.join(tgt_dir, f) for f in os.listdir(tgt_dir) if f.endswith('.part')]
                        if parts:
                            latest = max(parts, key=os.path.getmtime)
                            if time.time() - os.path.getmtime(latest) < 20:
                                cur_b = os.path.getsize(latest)
                                job['_part_active_ts'] = time.time()
                                if latest != job.get('_watch_part'):
                                    # A new stream started (e.g. video finished and
                                    # audio is downloading): restart the percentage
                                    # instead of clamping it to the previous 100%.
                                    job['_watch_part'] = latest
                                    job['progress_pct'] = 0.0
                                now = time.time()
                                dt = max(0.1, now - last_time)
                                if dt >= 0.4:
                                    speed = max(0, int((cur_b - last_bytes) / dt))
                                    last_bytes = cur_b
                                    last_time = now
                                    speed_s = f"{format_size(speed)}/s" if speed > 0 else ""
                                    
                                    if time.time() - last_hook_time[0] > 1.5:
                                        if est_bytes > 0:
                                            pct = max(job.get('progress_pct', 0.0), min(0.99, cur_b / est_bytes))
                                            pct_disp = int(pct * 100)
                                            job['progress_pct'] = pct
                                            seg_tag = f" ✂ {job['segment']}" if job.get('segment') else ""
                                            job['progress_text'] = f"{pct_disp}%  |  {format_size(cur_b)} of ~{format_size(est_bytes)}  |  {speed_s}{seg_tag}".strip(" |")
                                            app.after(0, lambda p=pct, t=pct_disp: (progress_bar.set(p), pct_label.configure(text=f" {t}% ")))
                                        else:
                                            job['progress_text'] = f"Downloading: {format_size(cur_b)}  |  {speed_s}".strip(" |")
                except Exception:
                    pass
                time.sleep(0.3)

        watchdog_thread = threading.Thread(target=_watchdog_loop, daemon=True)
        watchdog_thread.start()

        def _run_ytdlp_download(link_url):
            """Execute standalone yt-dlp.exe for a single link with live progress & instant cancel."""
            prog_tpl = (
                "download:HEDRA_PROG|%(progress.status)s|%(progress._percent_str)s|"
                "%(progress._speed_str)s|%(progress._eta_str)s|%(progress._total_bytes_str)s|"
                "%(progress._total_bytes_estimate_str)s|%(progress.speed)s|"
                "%(info.playlist_index)s|%(info.playlist_count)s|%(progress.filename)s"
            )
            pp_tpl = (
                "postprocess:HEDRA_PP|%(progress.status)s|%(progress.postprocessor)s"
            )
            extra = [
                '--newline', '--progress',
                '--progress-template', prog_tpl,
                '--progress-template', pp_tpl,
                '--print', 'after_move:HEDRA_FILE:%(filepath)s',
                '--print', 'after_move:HEDRA_INFO:%(title)s|%(duration)s|%(thumbnail)s',
            ]
            cmd = build_ytdlp_cmd(opts_copy, url=link_url, extra_args=extra)
            creationflags = 0x08000000 if platform.system() == "Windows" else 0
            proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding='utf-8', errors='replace', creationflags=creationflags
            )
            with _ACTIVE_PROCS_LOCK:
                _ACTIVE_YTDLP_PROCS.add(proc)

            dl_fpath = ""
            dl_info = {}
            tail_lines = []
            last_activity = [time.time()]
            stop_heartbeat = threading.Event()

            def _postprocess_heartbeat():
                """Keep the UI honest during long silent postprocessing (embedding subs/thumbnail)."""
                while not stop_heartbeat.wait(1.0):
                    if proc.poll() is not None:
                        break
                    if time.time() - last_activity[0] > 8.0:
                        txt = job.get("progress_text", "")
                        if job.get("status") == "Downloading" and txt.startswith((
                            "Finalizing", "Fetching subtitles", "Muxing", "Embedding",
                            "Preparing subtitles", "Saving final file", "Fixing clip",
                            "Converting audio", "Removing sponsor", "Remuxing",
                        )):
                            # If bytes are actively flowing, the download is not
                            # finalizing — leave the watchdog's real progress alone.
                            if time.time() - job.get("_part_active_ts", 0) < 5:
                                continue
                            if opts_copy.get('force_keyframes_at_cuts'):
                                job["progress_text"] = "Finalizing clip (exact cut + embedding)..."
                            else:
                                job["progress_text"] = "Finalizing (embedding subtitles/thumbnail)..."
                            # Never force the percentage here: doing so made a clip
                            # that was still downloading jump to 99%.

            hb_thread = threading.Thread(target=_postprocess_heartbeat, daemon=True)
            hb_thread.start()

            try:
                for raw_line in proc.stdout:
                    last_activity[0] = time.time()
                    if (job_cancel and job_cancel.is_set()) or cancel_event.is_set() or self.queue_cancel.is_set():
                        _terminate_proc_tree(proc)
                        raise ValueError("PROCESS_CANCELLED")

                    line = raw_line.rstrip('\r\n')
                    if not line:
                        continue

                    if line.startswith("HEDRA_PP|"):
                        parts = line.split("|", 2)
                        if len(parts) >= 3:
                            pp_name = parts[2].strip()
                            pp_labels = {
                                'SubtitlesConvertor': 'Preparing subtitles',
                                'Merger':             'Muxing audio & video',
                                'EmbedSubtitle':      'Embedding subtitles',
                                'Metadata':           'Embedding metadata',
                                'EmbedThumbnail':     'Embedding thumbnail',
                                'MoveFiles':          'Saving final file',
                                'SponsorBlock':       'Removing sponsor segments',
                                'ExtractAudio':       'Converting audio',
                                'VideoRemuxer':       'Remuxing video',
                                'VideoConvertor':     'Converting video',
                            }
                            label = pp_labels.get(pp_name, pp_name or 'Finalizing')
                            job["progress_text"] = f"{label}..."
                            job["progress_pct"] = max(job.get("progress_pct", 0.0), 0.99)
                        continue

                    if line.startswith("HEDRA_PROG|"):
                        parts = line.split("|", 10)
                        if len(parts) >= 11:
                            _, st, pct_s, spd_s, eta_s, tot_s, est_s, spd_num, pl_i, pl_c, fname = parts
                            hook_d = {
                                'status': st.strip(),
                                '_percent_str': '' if pct_s == 'NA' else pct_s,
                                '_speed_str': 'N/A' if spd_s == 'NA' else spd_s,
                                '_eta_str': 'N/A' if eta_s == 'NA' else eta_s,
                                '_total_bytes_str': None if tot_s == 'NA' else tot_s,
                                '_total_bytes_estimate_str': None if est_s == 'NA' else est_s,
                                'speed': float(spd_num) if spd_num not in ('NA', '', 'None') else 0,
                                'filename': '' if fname == 'NA' else fname,
                                'info_dict': {
                                    'playlist_index': int(pl_i) if pl_i.isdigit() else None,
                                    'playlist_count': int(pl_c) if pl_c.isdigit() else None,
                                },
                            }
                            _job_progress_hook(hook_d)
                        continue

                    if line.startswith("HEDRA_FILE:"):
                        cand_fp = line[len("HEDRA_FILE:"):].strip()
                        if cand_fp and cand_fp != "NA":
                            dl_fpath = cand_fp
                        continue

                    if line.startswith("HEDRA_INFO:"):
                        info_raw = line[len("HEDRA_INFO:"):].split("|", 2)
                        if len(info_raw) >= 1 and info_raw[0] not in ("", "NA"):
                            dl_info["title"] = info_raw[0]
                        if len(info_raw) >= 2 and info_raw[1] not in ("", "NA"):
                            try: dl_info["duration"] = float(info_raw[1])
                            except Exception: pass
                        if len(info_raw) >= 3 and info_raw[2] not in ("", "NA"):
                            dl_info["thumbnail"] = info_raw[2]
                        continue

                    tail_lines.append(line)
                    if len(tail_lines) > 25:
                        tail_lines.pop(0)

                proc.wait()
                if (job_cancel and job_cancel.is_set()) or cancel_event.is_set() or self.queue_cancel.is_set():
                    raise ValueError("PROCESS_CANCELLED")
                if proc.returncode != 0 and not (dl_fpath and os.path.isfile(dl_fpath)):
                    err_lines = [l for l in tail_lines if "ERROR:" in l]
                    err_msg = err_lines[-1] if err_lines else (tail_lines[-1] if tail_lines else f"yt-dlp exited with code {proc.returncode}")
                    raise RuntimeError(err_msg)
                return dl_fpath, dl_info
            finally:
                stop_heartbeat.set()
                with _ACTIVE_PROCS_LOCK:
                    _ACTIVE_YTDLP_PROCS.discard(proc)

        try:
            ensure_ytdlp_binary()
            for link in job["links"]:
                if job_cancel and job_cancel.is_set(): raise ValueError("PROCESS_CANCELLED")
                
                t_hint = job["hint"] or link
                expected_fpath = ""
                base_outtmpl = (job.get("opts") or {}).get("outtmpl") or opts_copy.get("outtmpl", "")
                if base_outtmpl:
                    opts_copy["outtmpl"] = base_outtmpl
                pre_info = None
                try:
                    pre_info = run_ytdlp_json(opts_copy, link, cancel_ev=job_cancel, global_cancel_ev=cancel_event)
                    if pre_info:
                        t_hint, _ = extract_better_metadata(pre_info, t_hint)
                except ValueError:
                    raise
                except Exception:
                    pass

                # If a file with this name is already in the folder (for example
                # the same clip downloaded earlier with another subtitle language),
                # give this download a " (2)", " (3)"... suffix instead of letting
                # yt-dlp skip it or fail on the existing target.
                try:
                    title_for_name = pre_info.get("title") if isinstance(pre_info, dict) else None
                    if not title_for_name:
                        title_for_name = str(job.get("hint", "")).replace(" [Clip]", "")
                    if base_outtmpl and title_for_name:
                        opts_copy["outtmpl"] = _unique_outtmpl(
                            base_outtmpl, title_for_name,
                            " [Clip]" if job.get("segment") else "")
                except Exception:
                    pass

                info = None
                fpath = ""
                MEDIA_EXTS = ('.mp4', '.mkv', '.webm', '.avi', '.mov', '.flv', '.ts', '.m4v',
                              '.mp3', '.m4a', '.wav', '.opus', '.flac', '.aac', '.ogg', '.wma')
                
                max_retries = 3
                try: max_retries = int(global_retries_var.get())
                except Exception: pass
                attempt = 0
                
                while True:
                    try:
                        fpath, dl_meta = _run_ytdlp_download(link)
                        info = dict(pre_info) if isinstance(pre_info, dict) else {}
                        if dl_meta:
                            info.update({k: v for k, v in dl_meta.items() if v})
                        if fpath:
                            info['_filename'] = fpath
                        break
                    except Exception as dl_err:
                        if (job_cancel and job_cancel.is_set()) or cancel_event.is_set() or self.queue_cancel.is_set():
                            raise
                        found_file = ""
                        if expected_fpath and os.path.isfile(expected_fpath) and expected_fpath.lower().endswith(MEDIA_EXTS) and os.path.getsize(expected_fpath) > 1024:
                            found_file = expected_fpath
                        else:
                            tgt_dir = job.get("target_dir") or (AUD_DIR if "Audio" in job.get("mode", "") else VID_DIR)
                            if os.path.isdir(tgt_dir):
                                candidates = [os.path.join(tgt_dir, f) for f in os.listdir(tgt_dir)
                                              if f.lower().endswith(MEDIA_EXTS)]
                                if candidates:
                                    latest = max(candidates, key=os.path.getmtime)
                                    if time.time() - os.path.getmtime(latest) < 180 and os.path.getsize(latest) > 1024:
                                        found_file = latest
                        
                        if found_file:
                            fpath = found_file
                            info = pre_info or {"title": t_hint, "_filename": fpath}
                            break
                        
                        err_l = str(dl_err).lower()
                        if any(k in err_l for k in ["login required", "checkpoint", "rate-limit", "rate limited", "unauthorized", "http error 401", "401", "403", "copyright"]):
                            try:
                                tgt_dir = job.get("target_dir") or (AUD_DIR if "Audio" in job.get("mode", "") else VID_DIR)
                                if os.path.isdir(tgt_dir):
                                    for f in os.listdir(tgt_dir):
                                        if f.lower().endswith(('.webp', '.jpg', '.jpeg', '.png')):
                                            fp = os.path.join(tgt_dir, f)
                                            if time.time() - os.path.getmtime(fp) < 180:
                                                try: os.remove(fp)
                                                except Exception: pass
                            except Exception:
                                pass
                            raise dl_err
                            
                        attempt += 1
                        if attempt > max_retries:
                            try:
                                tgt_dir = job.get("target_dir") or (AUD_DIR if "Audio" in job.get("mode", "") else VID_DIR)
                                if os.path.isdir(tgt_dir):
                                    for f in os.listdir(tgt_dir):
                                        if f.lower().endswith(('.webp', '.jpg', '.jpeg', '.png')):
                                            fp = os.path.join(tgt_dir, f)
                                            if time.time() - os.path.getmtime(fp) < 180:
                                                try: os.remove(fp)
                                                except Exception: pass
                            except Exception:
                                pass
                            raise dl_err
                            
                        backoff = min(2 ** attempt, 16)
                        job["progress_text"] = f"Network drop. Retry {attempt}/{max_retries} in {backoff}s..."
                        app.after(0, refresh_queue_tab)
                        for _ in range(backoff * 2):
                            if (job_cancel and job_cancel.is_set()) or cancel_event.is_set() or self.queue_cancel.is_set():
                                raise ValueError("PROCESS_CANCELLED")
                            time.sleep(0.5)
                        
                if not info and pre_info:
                    info = pre_info
                if not info:
                    info = {"title": t_hint}
                    
                t_hint = job["hint"] or link
                title, _ = extract_better_metadata(info, t_hint)
                sz = extract_size_from_info(info, "Audio" in job["mode"])
                if sz: sz_str = format_size(sz)
                elif job.get('last_downloading_size', 'Unknown') != 'Unknown': sz_str = job['last_downloading_size']
                else: sz_str = job.get("size", "—")
                
                if job["hint"] == link or job["hint"] == "Link 1":
                    job["hint"] = title
                    
                # Extract downloaded output file path on disk
                if not fpath:
                    fpath = info.get('_filename') or info.get('filename') or expected_fpath or ""
                if not fpath and 'requested_downloads' in info and info['requested_downloads']:
                    fpath = info['requested_downloads'][0].get('filepath') or ""
                if not fpath or not os.path.isfile(fpath) or not fpath.lower().endswith(MEDIA_EXTS):
                    tgt_dir = job.get("target_dir") or (AUD_DIR if "Audio" in job.get("mode", "") else VID_DIR)
                    if os.path.isdir(tgt_dir):
                        candidates = [os.path.join(tgt_dir, f) for f in os.listdir(tgt_dir)
                                      if f.lower().endswith(MEDIA_EXTS)]
                        if candidates:
                            latest = max(candidates, key=os.path.getmtime)
                            if time.time() - os.path.getmtime(latest) < 180 and os.path.getsize(latest) > 1024:
                                fpath = latest

                # ── Clip finalization ─────────────────────────────────────────
                # 1) Rebase subtitle timestamps to the clip start (yt-dlp keeps
                #    the full-source timestamps for --download-sections).
                # 2) Embed the rebased subtitles (MKV only).
                # 3) Trim container/per-track durations inherited from the source.
                seg = job.get("segment") or ""
                if seg and "-" in seg and fpath and os.path.isfile(fpath) and os.path.getsize(fpath) > 1024:
                    try:
                        s_p, e_p = seg.split("-", 1)
                        s_v, e_v = parse_timestamp(s_p), parse_timestamp(e_p)
                        if s_v is not None and e_v is not None and e_v > s_v:
                            job["progress_text"] = "Fixing subtitles & duration..."
                            ffmpeg_exe = (os.path.join(FFMPEG_DIR, "ffmpeg.exe")
                                          if FFMPEG_DIR and os.path.isfile(os.path.join(FFMPEG_DIR, "ffmpeg.exe"))
                                          else "ffmpeg")
                            _finalize_clip(fpath, s_v, e_v, ffmpeg_exe)
                            job["progress_text"] = "Finalizing..."
                    except Exception:
                        pass

                # Clean up leftover sidecar files. Embedded subtitles now live in
                # the MKV; separate / "Embed + .srt" modes intentionally keep .srt.
                try:
                    sub_m = global_sub_mode_var.get() if 'global_sub_mode_var' in globals() else "Embed in Video"
                    if fpath and os.path.isfile(fpath) and os.path.getsize(fpath) > 1024:
                        fdir, fname = os.path.split(fpath)
                        fbase, _ = os.path.splitext(fname)
                        for side_f in os.listdir(fdir):
                            if side_f.startswith(fbase + "."):
                                low_sf = side_f.lower()
                                drop_subs = ("Embed in Video" in sub_m and
                                             low_sf.endswith(('.srt', '.vtt', '.ass', '.lrc')))
                                if drop_subs or low_sf.endswith(('.jpg', '.jpeg', '.png', '.webp')):
                                    try:
                                        os.remove(os.path.join(fdir, side_f))
                                    except Exception:
                                        pass
                except Exception:
                    pass

                # Never report success without an actual media file. This catches
                # the case where sidecars (.srt/.webp) were written but the video
                # download silently failed, which previously looked "stuck".
                if "Audio" in job.get("mode", ""):
                    valid_exts = ('.mp3', '.m4a', '.wav', '.opus', '.flac', '.aac', '.ogg', '.wma')
                else:
                    valid_exts = ('.mp4', '.mkv', '.webm', '.avi', '.mov', '.flv', '.ts', '.m4v')
                if not (fpath and os.path.isfile(fpath)
                        and os.path.getsize(fpath) > 1024
                        and fpath.lower().endswith(valid_exts)):
                    raise RuntimeError("Download finished but the media file is missing. "
                                       "Nothing was saved — please try again.")

                # Determine true physical file size on disk
                if fpath and os.path.isfile(fpath):
                    try:
                        disk_b = os.path.getsize(fpath)
                        if disk_b > 0:
                            sz_str = format_size(disk_b)
                            job["size"] = sz_str
                    except Exception:
                        pass

                # Determine media duration for history
                dur_str = ""
                seg = job.get("segment") or ""
                if seg and "-" in seg:
                    try:
                        s_p, e_p = seg.split("-", 1)
                        s_v, e_v = parse_timestamp(s_p), parse_timestamp(e_p)
                        if s_v is not None and e_v is not None and e_v > s_v:
                            dur_str = format_duration(e_v - s_v)
                    except Exception:
                        pass
                if not dur_str and isinstance(info, dict):
                    tot_dur = info.get("duration")
                    if tot_dur and tot_dur > 0:
                        dur_str = format_duration(tot_dur)
                if not dur_str and fpath and os.path.isfile(fpath):
                    disk_sec = get_media_duration_seconds(fpath)
                    if disk_sec and disk_sec > 0:
                        dur_str = format_duration(disk_sec)

                _, best_thumb = extract_better_metadata(info if isinstance(info, dict) else {}, title)
                if not best_thumb and isinstance(info, dict):
                    best_thumb = info.get("thumbnail") or ""
                save_history_entry(title, link, job["mode"], sz_str, job.get("quality", "—"), job.get("file_type", "—"), file_path=fpath, thumbnail=best_thumb, segment=seg, duration=dur_str)
                job["fpath"] = fpath
            
            app.after(0, _increment_session_counter)
            app.after(0, lambda: set_status(f"✔ Completed: {job['hint']}", COL_SUCCESS, job["tab"]))
            app.after(0, lambda: progress_bar.set(1.0))
            app.after(0, lambda: pct_label.configure(text=" 100% "))
            if history_box_ref: app.after(200, refresh_history_tab)
            job["status"] = "Completed"
            job["progress_text"] = "Done"
            if "fpath" not in job and fpath:
                job["fpath"] = fpath
            send_notification("Download Complete! ✔", f"{job['hint']}")
            
        except Exception as e:
            err_str = str(e)
            is_cancel = ("PROCESS_CANCELLED" in err_str) or (job_cancel and job_cancel.is_set()) or cancel_event.is_set() or self.queue_cancel.is_set()
            if is_cancel:
                # Clean up any leftover .part files for this cancelled job
                try:
                    tgt_dir = job.get("target_dir") or (AUD_DIR if "Audio" in job.get("mode", "") else VID_DIR)
                    if os.path.isdir(tgt_dir):
                        for f in os.listdir(tgt_dir):
                            if f.endswith('.part'):
                                fp = os.path.join(tgt_dir, f)
                                if time.time() - os.path.getmtime(fp) < 180:
                                    try: os.remove(fp)
                                    except Exception: pass
                except Exception:
                    pass

                if job["status"] == "Paused":
                    job["progress_text"] = "Paused."
                    job["progress_pct"] = job.get("progress_pct", 0.0)
                    app.after(0, lambda: set_status("⏸ Paused.", COL_WARN, job["tab"]))
                else:
                    job["status"] = "Cancelled"
                    job["progress_text"] = "Stopped."
                    job["progress_pct"] = 0.0
                    app.after(0, lambda: set_status("⏹ Stopped.", COL_ERR, job["tab"]))
            elif any(k in err_str.lower() for k in ["empty media response", "login required", "checkpoint", "rate-limit", "rate limited", "unauthorized", "http error 401", "401", "dpapi"]):
                job["status"] = "Error"
                job["progress_text"] = "Cookies/Login required"
                job["progress_pct"] = 0.0
                app.after(0, lambda: set_status("⚠ Failed: Cookies required (Settings → load cookies.txt or Firefox)", COL_WARN, job["tab"]))
            else:
                job["status"] = "Error"
                clean_err = err_str.replace("ERROR:", "").strip()
                if len(clean_err) > 60:
                    clean_err = clean_err[:57] + "..."
                job["progress_text"] = clean_err or "Failed."
                job["progress_pct"] = 0.0
                app.after(0, lambda m=clean_err: set_status(f"✘ Failed: {m}" if m else "✘ Failed.", COL_ERR, job["tab"]))
        finally:
            stop_watchdog.set()
            try: watchdog_thread.join(timeout=0.3)
            except Exception: pass
            with self._lock:
                self.active_workers -= 1
                if jid in self.cancel_events:
                    del self.cancel_events[jid]
                if jid in self.worker_threads:
                    del self.worker_threads[jid]
            save_queue()
            app.after(0, progress_bar.stop)
            app.after(0, lambda: progress_bar.configure(mode="determinate"))
            app.after(0, refresh_queue_tab)
            app.after(0, self.pump)

global_queue = JobQueue()

def save_queue():
    jobs_data = []
    for j in global_queue.get_jobs_snapshot():
        if j.get('status') in ["Completed", "Error", "Cancelled"]: continue
        opts_copy = dict(j['opts'])
        opts_copy.pop('progress_hooks', None)
        opts_copy.pop('download_ranges', None)
        jobs_data.append({
            "id": j["id"],
            "opts": opts_copy,
            "links": j["links"],
            "folder_name": j["folder_name"],
            "mode": j["mode"],
            "hint": j["hint"],
            "tab": j["tab"],
            "size": j["size"],
            "quality": j["quality"],
            "file_type": j["file_type"],
            "volume_boost": j.get("volume_boost", "Normal (0 dB)"),
            "trim_silence": j.get("trim_silence", False),
            "segment": j.get("segment"),
            "fpath": j.get("fpath", ""),
            "status": "Paused"
        })
    try:
        with open(QUEUE_FILE, "w", encoding="utf-8") as f:
            json.dump(jobs_data, f, indent=2)
    except Exception: pass

def load_queue():
    if not os.path.exists(QUEUE_FILE): return
    try:
        with open(QUEUE_FILE, "r", encoding="utf-8") as f:
            jobs_data = json.load(f)
        for jd in jobs_data:
            global_queue.add(
                jd.get("opts", {}),
                jd.get("links", []),
                jd.get("folder_name", ""),
                jd.get("mode", ""),
                jd.get("hint", ""),
                jd.get("tab", ""),
                jd.get("size", "Unknown"),
                jd.get("quality", "—"),
                jd.get("file_type", "—"),
                start_paused=True,
                volume_boost=jd.get("volume_boost", "Normal (0 dB)"),
                trim_silence=jd.get("trim_silence", False),
                segment=jd.get("segment")
            )
    except Exception: pass



# ==========================================
#  DOWNLOAD RUNNER
# ==========================================
def run_download_thread(ydl_opts, links, folder_name,
                        mode="Video", title_hint="", tab=None, size="Unknown", quality="—", file_type="—", start_paused=False, volume_boost="Normal (0 dB)", trim_silence=False, segment=None):
    if not links or not any(l.strip() for l in links):
        set_status("⚠  No links to download.", COL_WARN, tab)
        return
    global_queue.add(ydl_opts, [l.strip() for l in links if l.strip()], folder_name, mode, title_hint, tab, size, quality, file_type, start_paused, volume_boost, trim_silence, segment)


# ==========================================
#  STANDARD ANALYZER
# ==========================================
def execute_standard_analysis(opts, links, info_box,
                               is_audio=False, audio_bitrate=None, target_quality=None,
                               tab=None, thumb_label=None, stale_banner=None):
    if not links:
        update_info_box(info_box, "⚠  Please paste link(s) first.", COL_WARN)
        return

    cleaned_links = [normalize_media_url(l) for l in links if l and str(l).strip()]
    if not cleaned_links:
        update_info_box(info_box, "⚠  Please paste valid link(s) first.", COL_WARN)
        return

    cancel_event.clear()
    if stale_banner:
        app.after(0, lambda: stale_banner.configure(text=""))
    app.after(0, lambda: toggle_ui("disabled"))
    app.after(0, _start_pulse)
    update_info_box(info_box, "Analyzing…  please wait.", COL_MUTED)

    def worker():
        total_bytes = 0
        successful  = 0
        details     = []
        title_str   = "Unknown"
        thumb_url   = None
        last_error  = ""
        first_info  = None
        try:
            ensure_ytdlp_binary()
            for i, link in enumerate(cleaned_links):
                if cancel_event.is_set():
                    raise ValueError("PROCESS_CANCELLED")
                try:
                    info       = run_ytdlp_json(opts, link, cancel_ev=cancel_event, global_cancel_ev=cancel_event)
                    if i == 0 and info:
                        first_info = info
                    size_bytes = extract_size_from_info(info, is_audio, audio_bitrate, target_quality)
                    total_bytes += size_bytes
                    successful  += 1
                    best_title, best_thumb = extract_better_metadata(info, f'Link {i+1}')
                    title       = best_title
                    title_str   = title
                    if i == 0:
                        thumb_url = best_thumb
                    if len(title) > 65:
                        title = title[:62] + "…"
                    details.append(f"[{format_size(size_bytes):>12}]  {title}")
                except ValueError:
                    raise
                except Exception as ex_inner:
                    last_error = str(ex_inner)
                    if any(k in last_error.lower() for k in ["empty media response", "login required", "checkpoint", "rate-limit", "rate limited", "unauthorized", "http error 401", "401", "dpapi"]):
                        details.append(f"  [COOKIES/LOGIN REQ] Link {i+1}")
                    else:
                        details.append(f"  [ERROR]  Failed to fetch link {i+1}")

            if successful == 0:
                if any(k in last_error.lower() for k in ["empty media response", "login required", "checkpoint", "rate-limit", "rate limited", "unauthorized", "http error 401", "401", "dpapi"]):
                    result_text = "⚠  Cookies / Login Required\nInstagram/Site blocked unauthenticated access.\nIn Settings → Cookies, select a cookies.txt file or use Firefox."
                    col = COL_WARN
                else:
                    result_text = f"✘  Failed to fetch info.\n{last_error[:100]}" if last_error else "✘  Failed to fetch info."
                    col = COL_ERR
                app.after(0, lambda m=result_text, c=col: update_info_box(info_box, m, c))
            else:
                size_str = format_size(total_bytes)
                duration = 0
                if first_info and isinstance(first_info, dict):
                    duration = first_info.get('duration') or 0

                def _finish_analysis(dur=duration, b=total_bytes, t_str=title_str, full_sz=size_str, f_info=first_info, details_list=details, n_links=len(cleaned_links), n_succ=successful, t_url=thumb_url):
                    trimmer = None
                    if tab == "Single Video" and 'vid_trimmer' in globals() and vid_trimmer:
                        trimmer = vid_trimmer
                    elif tab == "Single Audio" and 'aud_trimmer' in globals() and aud_trimmer:
                        trimmer = aud_trimmer

                    clip_info = None
                    if trimmer:
                        trimmer.update_meta(dur, b)
                        st, et, is_t, c_sz = trimmer.get_range()
                        if is_t and c_sz:
                            clip_info = (st, et, c_sz)

                    # Subtitle availability check
                    sub_warning = ""
                    sub_choice = None
                    if tab == "Single Video" and 'vid_s_var' in globals():
                        sub_choice = vid_s_var.get()
                    elif tab == "Batch Video" and 'bvid_s_var' in globals():
                        sub_choice = bvid_s_var.get()
                        
                    if sub_choice and sub_choice not in ("None", "[MKV Required]", "MKV Only") and f_info and isinstance(f_info, dict):
                        manual_subs = f_info.get("subtitles") or {}
                        auto_subs = f_info.get("automatic_captions") or {}
                        lang_codes = SUBTITLE_LANG_MAP.get(sub_choice, [])
                        found_sub = False
                        if "all" in lang_codes:
                            found_sub = bool(manual_subs or auto_subs)
                        else:
                            for lc in lang_codes:
                                if any(lc.lower() == k.lower() or k.lower().startswith(lc.lower() + "-") for k in manual_subs.keys()):
                                    found_sub = True; break
                                if any(lc.lower() == k.lower() or k.lower().startswith(lc.lower() + "-") for k in auto_subs.keys()):
                                    found_sub = True; break
                        if not found_sub:
                            if not manual_subs and not auto_subs:
                                sub_warning = f"\n⚠ Subtitles: No captions exist for this video on source."
                            else:
                                sub_warning = f"\n⚠ Subtitles: {sub_choice} is not available for this video."

                    # Quality fallback notice
                    qual_note = ""
                    if not is_audio and target_quality in QUALITY_HEIGHT_MAP and f_info and isinstance(f_info, dict):
                        req_h = QUALITY_HEIGHT_MAP[target_quality]
                        max_h = max((f.get('height') or 0 for f in (f_info.get('formats') or []) if f.get('vcodec') not in (None, 'none')), default=0)
                        if max_h > 0 and max_h < req_h:
                            qual_note = f"\nℹ {target_quality} not available — max source quality is {max_h}p."

                    if n_links == 1:
                        if clip_info:
                            st, et, c_sz = clip_info
                            result_text = f"Title:  {t_str}\nSize:   {c_sz} (Clip: {st}→{et})  •  Full: {full_sz}{qual_note}{sub_warning}"
                            _last_analyzed_meta[info_box] = {
                                "title": t_str,
                                "size": c_sz,
                                "total_bytes": b,
                                "duration": dur
                            }
                        else:
                            result_text = f"Title:  {t_str}\nSize:   {full_sz}{qual_note}{sub_warning}"
                            _last_analyzed_meta[info_box] = {
                                "title": t_str,
                                "size": full_sz,
                                "total_bytes": b,
                                "duration": dur
                            }
                    else:
                        header = f"Total: {full_sz}   ({n_succ}/{n_links} ok)\n{'─'*52}\n"
                        result_text = header + "\n".join(details_list) + qual_note + sub_warning
                        _last_analyzed_meta[info_box] = {
                            "title": t_str,
                            "size": full_sz,
                            "total_bytes": b,
                            "duration": dur
                        }

                    update_info_box(info_box, result_text, COL_ACCENT)
                    if stale_banner and (sub_warning or qual_note):
                        banner_msg = "  •  ".join(x.strip() for x in (sub_warning, qual_note) if x.strip())
                        stale_banner.configure(text=banner_msg, text_color=COL_WARN)
                    if thumb_label and t_url:
                        show_thumbnail(t_url, thumb_label)

                app.after(0, _finish_analysis)

        except Exception as e:
            err_str = str(e)
            if "PROCESS_CANCELLED" in err_str:
                msg = "⏹  Analysis aborted."
                col = COL_ERR
            elif any(k in err_str.lower() for k in ["empty media response", "login required", "checkpoint", "rate-limit", "rate limited", "unauthorized", "http error 401", "401", "dpapi"]):
                msg = "⚠  Cookies / Login Required\nIn Settings → Cookies, select a cookies.txt file or use Firefox."
                col = COL_WARN
            else:
                msg = "✘  Failed to fetch info."
                col = COL_ERR
            app.after(0, lambda m=msg, c=col: update_info_box(info_box, m, c))
        finally:
            app.after(0, _stop_pulse)
            app.after(0, lambda: toggle_ui("normal"))

    threading.Thread(target=worker, daemon=True).start()

# ==========================================
#  PLAYLIST ANALYZER
# ==========================================
_playlist_gen = {}

def analyze_playlist(opts, link, scroll_frame, checkbox_state_list,
                     dynamic_label, stale_banner,
                     is_audio=False, audio_bitrate=None, target_quality=None, tab=None,
                     thumb_label=None):
    cleaned_link = normalize_media_url(link)
    if not cleaned_link:
        set_status("⚠  Paste a playlist link first.", COL_WARN, tab)
        return

    cancel_event.clear()
    sf_id = id(scroll_frame)
    my_gen = _playlist_gen.get(sf_id, 0) + 1
    _playlist_gen[sf_id] = my_gen
    
    previously_selected = [idx for idx, var, _, _ in checkbox_state_list if var.get() == 1]
    had_previous = len(checkbox_state_list) > 0
    
    for widget in scroll_frame.winfo_children():
        widget.destroy()
    checkbox_state_list.clear()
    stale_banner.configure(text="", text_color=COL_WARN)

    msg = ("⚡  Analyzing audio playlist…" if is_audio
           else "🔍  Analyzing video playlist — fetching entries…")
    app.after(0, lambda: set_status(msg, COL_ACCENT, tab))
    app.after(0, lambda: toggle_ui("disabled"))
    app.after(0, _start_pulse)

    def worker():
        local_opts = dict(opts)
        local_opts['extract_flat'] = 'in_playlist'
        local_opts['noplaylist']   = False
        valid_count = 0

        try:
            ensure_ytdlp_binary()
            info = run_ytdlp_json(local_opts, cleaned_link, cancel_ev=cancel_event, global_cancel_ev=cancel_event)

            if _playlist_gen.get(sf_id) != my_gen:
                return

            if 'entries' not in info:
                app.after(0, lambda: set_status(
                    "✘  Link is not a valid playlist.", COL_ERR, tab))
                return

            def _clear_before_populate():
                if _playlist_gen.get(sf_id) != my_gen:
                    return
                for w in scroll_frame.winfo_children():
                    w.destroy()
                checkbox_state_list.clear()
            app.after(0, _clear_before_populate)

            entries = list(info['entries'])
            first_thumb_shown = False
            for i, entry in enumerate(entries):
                if cancel_event.is_set() or _playlist_gen.get(sf_id) != my_gen:
                    raise ValueError("PROCESS_CANCELLED")
                if not entry:
                    continue
                if not first_thumb_shown and thumb_label:
                    _, best_thumb = extract_better_metadata(entry)
                    thumb_url = best_thumb or info.get('thumbnail')
                    if thumb_url:
                        show_thumbnail(thumb_url, thumb_label)
                    first_thumb_shown = True
                title, _ = extract_better_metadata(entry, f"Video {i+1}")
                size_bytes = extract_size_from_info(entry, is_audio, audio_bitrate, target_quality)
                is_est = False
                if not size_bytes:
                    dur_s = entry.get('duration') or 0
                    if dur_s > 0:
                        is_est = True
                        if is_audio:
                            kbps = audio_bitrate or 192
                        else:
                            q_kbps = {
                                "Max 8K (4320p)": 20000, "Max 4K (2160p)": 10000,
                                "Max 1440p": 6000, "Max 1080p": 3200,
                                "Max 720p": 1600, "Max 480p": 850, "Max 360p": 450,
                            }.get(target_quality, 3000)
                            kbps = q_kbps
                        size_bytes = int(dur_s * kbps * 125)
                valid_count += 1
                idx          = i + 1
                # Live counter update in status bar while entries load
                app.after(0, lambda n=valid_count: set_status(
                    f"{'🎵' if is_audio else '🎬'}  Loading… {n} entries fetched so far",
                    COL_ACCENT, tab))
                sz_disp = f"~{format_size(size_bytes)}" if (is_est and size_bytes > 0) else format_size(size_bytes)
                display_text = f"  {idx:>3}.  [{sz_disp:>10}]   {title}"
                
                default_check = 1
                if had_previous and idx not in previously_selected:
                    default_check = 0
                    
                app.after(0, create_checkbox_ui,
                          scroll_frame, checkbox_state_list, idx,
                          display_text, size_bytes, dynamic_label, default_check)

            app.after(150, lambda: update_dynamic_size(checkbox_state_list, dynamic_label))
            done_msg = f"✔  Fetched {valid_count} items — select and click Download."
            app.after(0, lambda: set_status(done_msg, COL_SUCCESS, tab))

        except Exception as e:
            err_str = str(e)
            if "PROCESS_CANCELLED" in err_str:
                msg = "⏹  Analysis aborted."
            elif any(k in err_str.lower() for k in ["login required", "checkpoint", "rate-limit", "rate limited", "unauthorized", "http error 401", "401"]):
                msg = "⚠  Login/Cookies required (Settings → Cookies)."
            else:
                msg = "✘  Failed to fetch playlist."
            app.after(0, lambda m=msg: set_status(m, COL_ERR, tab))
        finally:
            app.after(0, _stop_pulse)
            app.after(0, lambda: toggle_ui("normal"))

    threading.Thread(target=worker, daemon=True).start()

# ==========================================
#  PLAYLIST DOWNLOAD STARTER
# ==========================================
def start_playlist_download(q_var, sub_var, fmt_var, target_dir,
                             link, checkbox_state_list, is_video, tab=None, start_paused=False,
                             volume_boost="Normal (0 dB)", trim_silence=False):
    cleaned_link = normalize_media_url(link)
    selected = [str(idx) for idx, var, _, _ in checkbox_state_list if var.get() == 1]
    if not selected:
        set_status("⚠  No items selected.", COL_WARN, tab)
        return
    items_str = ",".join(selected)
    opts = (get_video_opts(q_var, sub_var, fmt_var, target_dir, False, items_str)
            if is_video
            else get_audio_opts(q_var, fmt_var, target_dir, False, items_str))
    set_status("Initializing playlist download…", COL_ACCENT, tab)
    
    try:
        lbl_text = pvid_dynamic_lbl.cget("text") if is_video else paud_dynamic_lbl.cget("text")
        size = lbl_text.split("Est. total size: ")[1].strip()
    except Exception:
        size = "Unknown"
        
    job_hint = f"Playlist ({len(selected)} items)"
        
    run_download_thread(opts, [cleaned_link], "Playlists",
                        "Playlist-Video" if is_video else "Playlist-Audio",
                        job_hint, tab, size, q_var.get(), fmt_var.get() if fmt_var else "—", start_paused,
                        volume_boost=volume_boost, trim_silence=trim_silence)

# ==========================================
#  DYNAMIC PLAYLIST SIZE ENGINE
# ==========================================
def update_dynamic_size(state_list, label_widget):
    total_bytes    = sum(sb for _, var, _, sb in state_list if var.get() == 1)
    selected_count = sum(1  for _, var, _, _  in state_list if var.get() == 1)
    label_widget.configure(
        text=f"Selected: {selected_count} / {len(state_list)}"
             f"   |   Est. total size: {format_size(total_bytes)}")

def toggle_all_checkboxes(checkbox_list, state, label_widget):
    for _, var, _, _ in checkbox_list:
        var.set(state)
    update_dynamic_size(checkbox_list, label_widget)

def create_checkbox_ui(parent, state_list, index, text, size_bytes, label_widget, default_val=1):
    var = ctk.IntVar(value=default_val)
    cb  = ctk.CTkCheckBox(
        parent, text=text, variable=var,
        font=("Consolas", 12),
        command=lambda: update_dynamic_size(state_list, label_widget))
    cb.pack(anchor="w", pady=3, padx=8)
    state_list.append((index, var, cb, size_bytes))

# ==========================================
#  yt-dlp UPDATER
# ==========================================
def act_update_cli():
    set_status("Checking for yt-dlp updates…", COL_ACCENT, "Settings")
    toggle_ui("disabled")

    def worker():
        try:
            app.after(0, lambda: set_status("Preparing standalone yt-dlp binary…", COL_ACCENT, "Settings"))
            bin_path = ensure_ytdlp_binary()

            app.after(0, lambda: set_status("Running yt-dlp -U (checking GitHub releases)…", COL_ACCENT, "Settings"))
            flags = 0x08000000 if os.name == 'nt' else 0
            res = subprocess.run(
                [bin_path, "-U"],
                capture_output=True, text=True, encoding='utf-8', errors='replace',
                timeout=60, creationflags=flags
            )
            combined = ((res.stdout or "") + "\n" + (res.stderr or "")).strip()
            low = combined.lower()

            if res.returncode == 0:
                if "is up to date" in low:
                    ver_res = subprocess.run([bin_path, "--version"], capture_output=True, text=True, timeout=5, creationflags=flags)
                    ver = ver_res.stdout.strip() if ver_res.returncode == 0 else ""
                    msg = f"✔  yt-dlp is already up to date ({ver})." if ver else "✔  yt-dlp is already up to date."
                elif "updated yt-dlp to" in low or "updating to" in low:
                    ver_res = subprocess.run([bin_path, "--version"], capture_output=True, text=True, timeout=5, creationflags=flags)
                    ver = ver_res.stdout.strip() if ver_res.returncode == 0 else ""
                    msg = f"✔  yt-dlp updated to {ver}!" if ver else "✔  yt-dlp updated successfully!"
                else:
                    msg = "✔  yt-dlp update check complete."
                app.after(0, lambda m=msg: set_status(m, COL_SUCCESS, "Settings"))
                return

            # Fallback: direct GitHub binary download if -U failed
            app.after(0, lambda: set_status("Self-update failed — downloading latest yt-dlp from GitHub…", COL_WARN, "Settings"))
            download_ytdlp_release(bin_path, timeout=60)
            ver_res = subprocess.run([bin_path, "--version"], capture_output=True, text=True, timeout=5, creationflags=flags)
            ver = ver_res.stdout.strip() if ver_res.returncode == 0 else ""
            msg = f"✔  yt-dlp updated to {ver}!" if ver else "✔  yt-dlp updated from GitHub!"
            app.after(0, lambda m=msg: set_status(m, COL_SUCCESS, "Settings"))

        except Exception as e:
            err_s = str(e).strip()
            if len(err_s) > 90:
                err_s = err_s[:87] + "..."
            app.after(0, lambda m=err_s: set_status(f"✘  yt-dlp update failed: {m}", COL_ERR, "Settings"))
        finally:
            app.after(0, lambda: toggle_ui("normal"))

    threading.Thread(target=worker, daemon=True).start()

# ==========================================
#  HISTORY TAB
# ==========================================
history_box_ref = None

def delete_history_entry(idx):
    history = load_history()
    if 0 <= idx < len(history):
        history.pop(idx)
        with open(HISTORY_FILE, "w", encoding="utf-8") as f:
            json.dump(history, f, indent=4)
        refresh_history_tab()

_history_thumb_cache = {}
_thumb_pool = concurrent.futures.ThreadPoolExecutor(max_workers=3, thread_name_prefix="ThumbWorker")

def get_history_thumbnail(item_dict, label_widget):
    """
    Fetch and display a compact 64×36 thumbnail for History items with:
    1. SHA-256 collision-proof disk and memory caching
    2. Thread-safe widget tag verification (prevents thumbnail swap on scroll/re-render)
    3. URL download & caching (for online artwork)
    4. Local file frame extraction via FFmpeg (for offline/local files on disk)
    5. Clean fallback icon
    """
    if not PIL_AVAILABLE:
        icon = "🎵" if "Audio" in item_dict.get("mode", "") else "🎬"
        label_widget.configure(text=icon, font=("Segoe UI", 14), text_color=COL_MUTED, image=None)
        return

    thumb_url = item_dict.get("thumbnail", "")
    file_path = item_dict.get("file_path", "")
    title = item_dict.get("title", "")
    url = item_dict.get("url", "")
    mode = item_dict.get("mode", "Video")

    # Generate collision-free SHA-256 hash from entire unique metadata seed
    unique_seed = f"{thumb_url}|{file_path}|{url}|{title}"
    cache_key = hashlib.sha256(unique_seed.encode('utf-8', errors='ignore')).hexdigest()
    
    # Tag widget with current request key to prevent async thread overwriting wrong row
    label_widget._req_key = cache_key

    # 1. In-memory cache hit
    if cache_key in _history_thumb_cache:
        img = _history_thumb_cache[cache_key]
        label_widget._img_ref = img
        label_widget.configure(image=img, text="")
        return

    icon = "🎵" if "Audio" in mode else "🎬"
    label_widget.configure(text=icon, font=("Segoe UI", 14), text_color=COL_MUTED, image=None)

    def _async_process():
        img = None
        disk_cache_file = os.path.join(THUMBS_DIR, f"{cache_key}.jpg")

        if os.path.isfile(disk_cache_file):
            try:
                with Image.open(disk_cache_file) as orig:
                    img = orig.convert("RGB").copy()
            except Exception:
                img = None

        # Try downloading remote URL
        if img is None and thumb_url and str(thumb_url).startswith("http"):
            try:
                req = urllib.request.Request(
                    thumb_url,
                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    data = resp.read()
                with Image.open(io.BytesIO(data)) as orig:
                    raw_img = orig.convert("RGB").copy()
                w, h = raw_img.size
                target = (w, int(w * 9 / 16))
                if h > target[1]:
                    top = (h - target[1]) // 2
                    raw_img = raw_img.crop((0, top, w, top + target[1]))
                img = raw_img.resize((64, 36), Image.LANCZOS)
                try:
                    img.save(disk_cache_file, format="JPEG", quality=85)
                except Exception:
                    pass
            except Exception:
                img = None

        # If still no image, try extracting frame from local video file on disk
        if img is None:
            actual_file = file_path if (file_path and os.path.isfile(file_path)) else find_downloaded_file(title, mode)
            if actual_file and os.path.isfile(actual_file) and not "Audio" in mode:
                ffmpeg_exe = os.path.join(FFMPEG_DIR, "ffmpeg.exe") if os.path.isdir(FFMPEG_DIR) and os.path.isfile(os.path.join(FFMPEG_DIR, "ffmpeg.exe")) else "ffmpeg"
                try:
                    creationflags = 0x08000000 if os.name == 'nt' else 0
                    cmd = [
                        ffmpeg_exe, "-y",
                        "-ss", "0.5",
                        "-i", actual_file,
                        "-vframes", "1",
                        "-vf", "scale=64:36:force_original_aspect_ratio=increase,crop=64:36",
                        "-q:v", "2",
                        disk_cache_file
                    ]
                    proc = subprocess.run(cmd, capture_output=True, creationflags=creationflags)
                    if proc.returncode == 0 and os.path.isfile(disk_cache_file):
                        with Image.open(disk_cache_file) as orig:
                            img = orig.convert("RGB").copy()
                except Exception:
                    img = None

        if img is not None:
            if img.size != (64, 36):
                img = img.resize((64, 36), Image.LANCZOS)
            ctk_img = ctk.CTkImage(light_image=img, dark_image=img, size=(64, 36))
            if len(_history_thumb_cache) > 100:
                try: del _history_thumb_cache[next(iter(_history_thumb_cache))]
                except Exception: pass
            _history_thumb_cache[cache_key] = ctk_img
            
            def _apply(expected_key=cache_key):
                try:
                    if label_widget.winfo_exists() and getattr(label_widget, '_req_key', None) == expected_key:
                        label_widget._img_ref = ctk_img
                        label_widget.configure(image=ctk_img, text="")
                except Exception:
                    pass
            try:
                app.after(0, _apply)
            except Exception:
                pass

    try:
        _thumb_pool.submit(_async_process)
    except Exception:
        pass

_history_dur_cache = {}

def _history_display_title(h_dict):
    """Return the history title with a [Clip] suffix so trimmed downloads are distinguishable."""
    title = h_dict.get('title') or '—'
    seg = h_dict.get('segment') or ''
    is_clip = bool(seg) or 'clip' in h_dict.get('mode', '').lower() or '→' in h_dict.get('mode', '')
    if is_clip and '[clip]' not in title.lower():
        title = f"{title} [Clip]"
    return title

def _update_history_specs_label(label_widget, h_dict):
    try:
        if not label_widget.winfo_exists(): return
        parts = [h_dict.get('quality', '—'), h_dict.get('file_type', '—')]
        seg = h_dict.get('segment') or ''
        if seg:
            parts.append(f"✂ Clip ({seg})")
        elif 'clip' in h_dict.get('mode', '').lower() or '→' in h_dict.get('mode', ''):
            parts.append("✂ Clip")
        dur = h_dict.get('duration') or ''
        if dur:
            parts.append(f"⏱ {dur}")
        label_widget.configure(text="  |  ".join(parts))
    except Exception:
        pass

def _probe_history_duration_async(file_path, label_widget, h_dict):
    if file_path in _history_dur_cache:
        d = _history_dur_cache[file_path]
        if d:
            h_dict['duration'] = d
            _update_history_specs_label(label_widget, h_dict)
        return
        
    def _worker():
        sec = get_media_duration_seconds(file_path)
        if sec and sec > 0:
            d_str = format_duration(sec)
            _history_dur_cache[file_path] = d_str
            h_dict['duration'] = d_str
            try:
                app.after(0, lambda: _update_history_specs_label(label_widget, h_dict))
            except Exception:
                pass
    try:
        _thumb_pool.submit(_worker)
    except Exception:
        pass

hist_search_var = None
hist_filter_var = None

def refresh_history_tab():
    if history_box_ref is None:
        return
    for widget in history_box_ref.winfo_children():
        widget.destroy()
        
    history = load_history()
    if not history:
        ctk.CTkLabel(history_box_ref, text="No downloads recorded yet.", text_color=COL_MUTED).pack(pady=20)
        return
        
    s_term = hist_search_var.get().strip().lower() if hist_search_var else ""
    s_filter = hist_filter_var.get() if hist_filter_var else "All"
    
    start_idx = max(0, len(history) - 200)
    display_history = history[start_idx:]
    
    filtered_items = []
    for i, h in enumerate(display_history):
        real_idx = start_idx + i
        if s_filter == "Video" and not ("Video" in h.get("mode", "")):
            continue
        if s_filter == "Audio" and not ("Audio" in h.get("mode", "")):
            continue
        if s_term:
            combined = f"{_history_display_title(h)} {h.get('title','')} {h.get('url','')} {h.get('mode','')} {h.get('quality','')} {h.get('file_type','')} {h.get('size','')}".lower()
            if s_term not in combined:
                continue
        filtered_items.append((real_idx, h))
        
    if not filtered_items:
        ctk.CTkLabel(history_box_ref, text="No downloads matching your search.", text_color=COL_MUTED).pack(pady=20)
        return
        
    for real_idx, h in filtered_items:
        file_path = h.get('file_path', '')
        # Sync exact physical file size from disk if available
        if file_path and os.path.isfile(file_path):
            try:
                actual_sz = format_size(os.path.getsize(file_path))
                if actual_sz and h.get('size') != actual_sz:
                    h['size'] = actual_sz
            except Exception:
                pass

        frame = ctk.CTkFrame(history_box_ref, fg_color=COL_PANEL, corner_radius=8)
        frame.pack(fill="x", pady=3, padx=6)
        
        row = ctk.CTkFrame(frame, fg_color="transparent")
        row.pack(fill="x", padx=8, pady=5)
        
        # 1. Thumbnail preview
        thumb_box = ctk.CTkFrame(row, fg_color=COL_DARK, width=68, height=40, corner_radius=6)
        thumb_box.pack(side="left", padx=(2, 10))
        thumb_box.pack_propagate(False)
        thumb_lbl = ctk.CTkLabel(thumb_box, text="🎬", font=("Segoe UI", 14), text_color=COL_MUTED)
        thumb_lbl.pack(expand=True)
        get_history_thumbnail(h, thumb_lbl)
        
        # 2. Date & Mode
        left = ctk.CTkFrame(row, fg_color="transparent", width=95, height=40)
        left.pack(side="left")
        left.pack_propagate(False)
        ctk.CTkLabel(left, text=h.get('time', '—')[:10], font=("Segoe UI", 10), text_color=COL_MUTED).pack(anchor="w")
        ctk.CTkLabel(left, text=h.get('mode', '—').replace("-", " "), font=("Segoe UI", 11, "bold"), text_color=COL_ACCENT).pack(anchor="w")
        
        # 3. Center (Title & Specs)
        center = ctk.CTkFrame(row, fg_color="transparent")
        center.pack(side="left", fill="x", expand=True, padx=8)
        title = _history_display_title(h)
        if len(title) > 60: title = title[:58] + "..."
        ctk.CTkLabel(center, text=title, font=("Segoe UI", 12, "bold"), anchor="w").pack(fill="x")
        
        # Backward compatibility for segment
        seg = h.get('segment') or ''
        if not seg and '→' in h.get('mode', ''):
            m_match = re.search(r'\[([\d:]+)→([\d:]+)\]', h.get('mode', ''))
            if m_match:
                seg = f"{m_match.group(1)}-{m_match.group(2)}"
                h['segment'] = seg

        # Duration resolution
        dur = h.get('duration') or ''
        if not dur and seg and '-' in seg:
            try:
                s_p, e_p = seg.split('-', 1)
                s_v, e_v = parse_timestamp(s_p), parse_timestamp(e_p)
                if s_v is not None and e_v is not None and e_v > s_v:
                    dur = format_duration(e_v - s_v)
                    h['duration'] = dur
            except Exception:
                pass

        specs_lbl = ctk.CTkLabel(center, text="", font=("Consolas", 10), text_color=COL_MUTED, anchor="w")
        specs_lbl.pack(fill="x", pady=(2, 0))
        _update_history_specs_label(specs_lbl, h)
        
        if not dur and file_path and os.path.isfile(file_path):
            _probe_history_duration_async(file_path, specs_lbl, h)
        
        # 4. Right side actions
        right = ctk.CTkFrame(row, fg_color="transparent")
        right.pack(side="right")
        
        ctk.CTkLabel(right, text=h.get('size', '—'), font=("Consolas", 11), text_color=COL_MUTED).pack(side="left", padx=(0, 10))
        
        def make_play_fn(fp=file_path, t=h.get('title', ''), m=h.get('mode', '')):
            def _play():
                if fp and os.path.exists(fp):
                    open_file_direct(fp)
                else:
                    found = find_downloaded_file(t, m)
                    if found and os.path.exists(found):
                        open_file_direct(found)
                    else:
                        messagebox.showinfo("File Not Found", f"Could not find downloaded file:\n\n{t}\n\nIt may have been moved, renamed, or deleted.")
            return _play
            
        def make_folder_fn(fp=file_path, t=h.get('title', ''), m=h.get('mode', '')):
            def _folder():
                if fp and os.path.exists(fp):
                    show_in_explorer(fp)
                else:
                    found = find_downloaded_file(t, m)
                    if found and os.path.exists(found):
                        show_in_explorer(found)
                    else:
                        target = os.path.dirname(fp) if fp and os.path.isdir(os.path.dirname(fp)) else (AUD_DIR if "Audio" in m else VID_DIR)
                        open_folder(target)
            return _folder
            
        def make_open_fn(url=h.get('url', '')):
            return lambda: webbrowser.open(url)
            
        def make_del_fn(idx=real_idx):
            return lambda: delete_history_entry(idx)
            
        ctk.CTkButton(right, text="▶ Play", width=55, height=28, font=("Segoe UI", 11, "bold"), fg_color="#0F766E", hover_color="#115E59", text_color="#FFFFFF", command=make_play_fn()).pack(side="left", padx=(0, 4))
        ctk.CTkButton(right, text="📁 Folder", width=60, height=28, font=("Segoe UI", 11), fg_color=COL_CHECK, hover_color=COL_CHECKH, text_color=COL_TEXT, command=make_folder_fn()).pack(side="left", padx=(0, 4))
        ctk.CTkButton(right, text="Link", width=42, height=28, font=("Segoe UI", 11), fg_color=COL_CHECK, hover_color=COL_CHECKH, text_color=COL_TEXT, command=make_open_fn()).pack(side="left", padx=(0, 4))
        ctk.CTkButton(right, text="✖", width=28, height=28, font=("Segoe UI", 11), fg_color="#7F1D1D", hover_color="#450A0A", text_color="#FFFFFF", command=make_del_fn()).pack(side="left")

# ==========================================
#  UI COMPONENT BUILDERS
# ==========================================
def make_section_label(parent, text):
    lbl = ctk.CTkLabel(parent, text=text, font=("Segoe UI", 13, "bold"),
                       text_color=COL_MUTED)
    lbl.pack(anchor="w", padx=22, pady=(14, 2))
    reg_widget(lbl, "muted_labels")
    return lbl

def make_divider(parent):
    f = ctk.CTkFrame(parent, height=1, fg_color=COL_CHECK)
    f.pack(fill="x", padx=20, pady=4)
    reg_widget(f, "dividers")
    return f

def make_info_box(parent, height=55):
    box = ctk.CTkTextbox(parent, height=height, state="disabled",
                         text_color=COL_ACCENT, fg_color=COL_DARK,
                         font=MONO_FONT, wrap="none")
    box.pack(fill="x", padx=20, pady=4)
    reg_widget(box, "info_textboxes")
    return box

def make_check_btn(parent, text, cmd):
    b = ctk.CTkButton(parent, text=text, font=BTN_SUB,
                      fg_color=COL_CHECK, hover_color=COL_CHECKH,
                      text_color=COL_TEXT,
                      height=34, command=cmd)
    b.pack(fill="x", padx=40, pady=(8, 2))
    MANAGED_BUTTONS.append(b)
    reg_widget(b, "check_btns")
    return b

def make_dl_btn_group(parent, text, dl_cmd, queue_cmd):
    frame = ctk.CTkFrame(parent, fg_color="transparent")
    frame.pack(fill="x", padx=40, pady=(6, 10))
    b1 = ctk.CTkButton(frame, text=text, font=BTN_MAIN,
                      fg_color=COL_DL, hover_color=COL_DLH,
                      height=48, command=dl_cmd)
    b1.pack(side="left", fill="x", expand=True, padx=(0, 5))
    MANAGED_BUTTONS.append(b1)
    reg_widget(b1, "dl_btns")
    b2 = ctk.CTkButton(frame, text="➕ Add to Queue", font=BTN_MAIN,
                      fg_color="#0F766E", hover_color="#115E59",
                      height=48, command=queue_cmd)
    b2.pack(side="right", fill="x", expand=True, padx=(5, 0))
    MANAGED_BUTTONS.append(b2)
    return b1, b2

def make_playlist_dl_btn_group(parent, text, dl_cmd, queue_cmd):
    frame = ctk.CTkFrame(parent, fg_color="transparent")
    frame.pack(fill="x", padx=20, pady=(8, 14))
    b1 = ctk.CTkButton(frame, text=text, font=BTN_MAIN,
                      fg_color=COL_DL, hover_color=COL_DLH,
                      height=58, command=dl_cmd)
    b1.pack(side="left", fill="x", expand=True, padx=(0, 5))
    MANAGED_BUTTONS.append(b1)
    reg_widget(b1, "dl_btns")
    b2 = ctk.CTkButton(frame, text="➕ Add to Queue", font=BTN_MAIN,
                      fg_color="#0F766E", hover_color="#115E59",
                      height=58, command=queue_cmd)
    b2.pack(side="right", fill="x", expand=True, padx=(5, 0))
    MANAGED_BUTTONS.append(b2)
    return b1, b2

def make_entry_row(parent, placeholder):
    frame = ctk.CTkFrame(parent, fg_color="transparent")
    frame.pack(fill="x", padx=20, pady=(2, 4))
    entry = ctk.CTkEntry(frame, placeholder_text=placeholder,
                         font=ENTRY_FONT, height=38, text_color=COL_TEXT)
    entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
    reg_widget(entry, "entries")
    cp_btn = ctk.CTkButton(
        frame, text="📋", width=38, height=38, font=("Segoe UI", 16),
        fg_color=COL_CHECK, hover_color=COL_CHECKH, text_color=COL_TEXT,
        command=lambda: paste_from_clipboard(entry)
    )
    cp_btn.pack(side="right")
    reg_widget(cp_btn, "check_btns")
    return entry

def make_textbox_row(parent):
    frame = ctk.CTkFrame(parent, fg_color="transparent")
    frame.pack(fill="both", expand=True, padx=20, pady=(2, 4))
    textbox = ctk.CTkTextbox(frame, font=("Consolas", 12), fg_color=COL_DARK,
                              text_color=COL_TEXT, height=130)
    textbox.pack(side="left", fill="both", expand=True, padx=(0, 6))
    reg_widget(textbox, "textboxes")
    side = ctk.CTkFrame(frame, fg_color="transparent", width=38)
    side.pack(side="right", fill="y")
    side.pack_propagate(False)
    btn_p = ctk.CTkButton(
        side, text="📋", width=38, height=38, font=("Segoe UI", 16),
        fg_color=COL_CHECK, hover_color=COL_CHECKH, text_color=COL_TEXT,
        command=lambda: paste_to_textbox(textbox)
    )
    btn_p.pack(pady=(0, 4))
    reg_widget(btn_p, "check_btns")
    btn_x = ctk.CTkButton(
        side, text="✕", width=38, height=38, font=("Segoe UI", 14, "bold"),
        fg_color="#7F1D1D", hover_color="#450A0A", text_color="#FFFFFF",
        command=lambda: textbox.delete("1.0", "end")
    )
    btn_x.pack(pady=(4, 4))
    def _import_urls():
        try:
            path = ctk.filedialog.askopenfilename(
                title="Import URLs from .txt file",
                filetypes=[("Text files", "*.txt"), ("All files", "*.*")])
            if not path: return
            with open(path, "r", encoding="utf-8") as f:
                content = f.read()
            textbox.configure(state="normal")
            textbox.delete("1.0", "end")
            textbox.insert("1.0", content.strip())
        except Exception:
            pass
    btn_o = ctk.CTkButton(
        side, text="📂", width=38, height=38, font=("Segoe UI", 16),
        fg_color=COL_CHECK, hover_color=COL_CHECKH, text_color=COL_TEXT,
        command=_import_urls
    )
    btn_o.pack(pady=(4, 4))
    reg_widget(btn_o, "check_btns")

    def _clean_and_dedupe():
        try:
            raw_text = textbox.get("1.0", "end")
            lines = [l.strip() for l in raw_text.splitlines() if l.strip()]
            if not lines: return
            cleaned = []
            seen = set()
            for l in lines:
                norm = normalize_media_url(l)
                if norm and norm not in seen:
                    seen.add(norm)
                    cleaned.append(norm)
            removed = len(lines) - len(cleaned)
            textbox.configure(state="normal")
            textbox.delete("1.0", "end")
            textbox.insert("1.0", "\n".join(cleaned))
            curr_tab = tabview.get()
            set_status(f"✔ Cleaned: {len(cleaned)} unique links ({removed} duplicates removed)", COL_SUCCESS, curr_tab)
        except Exception:
            pass

    ctk.CTkButton(
        side, text="🧹", width=38, height=38, font=("Segoe UI", 14),
        fg_color="#0F766E", hover_color="#115E59",
        command=_clean_and_dedupe
    ).pack(pady=(4, 0))
    return textbox

def create_path_selector(parent, default_path):
    frame = ctk.CTkFrame(parent, fg_color="transparent")
    frame.pack(fill="x", padx=20, pady=4)
    ctk.CTkLabel(frame, text="Save to:", font=LABEL_FONT).pack(side="left", padx=(0, 6))
    path_var = ctk.StringVar(value=default_path)
    ctk.CTkEntry(frame, textvariable=path_var, font=ENTRY_FONT).pack(
        side="left", fill="x", expand=True, padx=5)
    def browse():
        d = ctk.filedialog.askdirectory(initialdir=path_var.get())
        if d:
            path_var.set(d)
    br_btn = ctk.CTkButton(frame, text="Browse", width=75, font=BTN_SUB,
                  fg_color=COL_CHECK, hover_color=COL_CHECKH, text_color=COL_TEXT,
                  command=browse)
    br_btn.pack(side="right", padx=(5, 0))
    reg_widget(br_btn, "check_btns")
    return path_var

def create_vid_options(parent):
    frame = ctk.CTkFrame(parent, fg_color=COL_PANEL, corner_radius=8)
    frame.pack(fill="x", padx=20, pady=6)
    reg_widget(frame, "panels")

    # ── Preset Pill Bar ──
    p_row = ctk.CTkFrame(frame, fg_color="transparent")
    p_row.pack(fill="x", padx=12, pady=(6, 2))
    p_lbl = ctk.CTkLabel(p_row, text="Presets:", font=("Segoe UI", 10, "bold"), text_color=COL_MUTED)
    p_lbl.pack(side="left", padx=(0, 6))
    reg_widget(p_lbl, "muted_labels")

    q_var = ctk.StringVar(value="Best Available")
    fmt_var = ctk.StringVar(value="Default")
    s_var = ctk.StringVar(value="None")
    vol_boost_var = ctk.StringVar(value="Normal (0 dB)")
    silence_trim_var = ctk.BooleanVar(value=False)

    def _set_vid_preset(q_val, f_val):
        q_var.set(q_val)
        fmt_var.set(f_val)

    vid_presets = [
        ("🎬 4K Max", "Max 4K (2160p)", "Default"),
        ("📱 1080p MP4", "Max 1080p", "mp4"),
        ("⚡ 720p Fast", "Max 720p", "mp4"),
        ("💎 Best Quality", "Best Available", "Default"),
    ]
    for label, q_target, f_target in vid_presets:
        pb = ctk.CTkButton(
            p_row, text=label, width=88, height=22, font=("Segoe UI", 10, "bold"),
            fg_color=COL_CHECK, hover_color=COL_CHECKH, text_color=COL_TEXT,
            command=lambda q=q_target, f=f_target: _set_vid_preset(q, f)
        )
        pb.pack(side="left", padx=2)
        reg_widget(pb, "check_btns")

    # Row 1: Quality | Format | Subtitles
    row1 = ctk.CTkFrame(frame, fg_color="transparent")
    row1.pack(fill="x", padx=12, pady=(3, 2))

    ctk.CTkLabel(row1, text="Quality:", font=LABEL_FONT).pack(side="left", padx=(0, 4))
    ctk.CTkOptionMenu(row1, variable=q_var, width=125,
                      values=list(VIDEO_QUALITY_MAP.keys())).pack(side="left", padx=(0, 10))

    ctk.CTkLabel(row1, text="Format:", font=LABEL_FONT).pack(side="left", padx=(0, 4))
    fmt_menu = ctk.CTkOptionMenu(row1, variable=fmt_var, width=75,
                                 values=["Default", "mp4", "mkv"])
    fmt_menu.pack(side="left", padx=(0, 10))

    ctk.CTkLabel(row1, text="Subtitles:", font=LABEL_FONT).pack(side="left", padx=(0, 4))
    s_menu = ctk.CTkOptionMenu(
        row1, variable=s_var, width=155,
        values=["None"] + list(SUBTITLE_LANG_MAP.keys()))
    s_menu.pack(side="left")

    def _on_fmt_change(*args):
        chosen = fmt_var.get()
        if chosen == "mp4":
            s_var.set("MKV Only")
            s_menu.configure(state="disabled")
        else:
            if s_var.get() == "MKV Only":
                s_var.set("None")
            s_menu.configure(state="normal")

    fmt_var.trace_add("write", _on_fmt_change)
    _on_fmt_change()

    return q_var, s_var, fmt_var, vol_boost_var, silence_trim_var

def create_aud_options(parent):
    frame = ctk.CTkFrame(parent, fg_color=COL_PANEL, corner_radius=8)
    frame.pack(fill="x", padx=20, pady=6)
    reg_widget(frame, "panels")

    # ── Preset Pill Bar ──
    p_row = ctk.CTkFrame(frame, fg_color="transparent")
    p_row.pack(fill="x", padx=12, pady=(6, 2))
    p_lbl = ctk.CTkLabel(p_row, text="Presets:", font=("Segoe UI", 10, "bold"), text_color=COL_MUTED)
    p_lbl.pack(side="left", padx=(0, 6))
    reg_widget(p_lbl, "muted_labels")

    q_var = ctk.StringVar(value="Best — Highest bitrate")
    fmt_var = ctk.StringVar(value="mp3")
    vol_boost_var = ctk.StringVar(value="Normal (0 dB)")
    silence_trim_var = ctk.BooleanVar(value=False)

    def _set_aud_preset(q_val, f_val):
        q_var.set(q_val)
        fmt_var.set(f_val)

    aud_presets = [
        ("🎵 320k MP3", "Best — Highest bitrate", "mp3"),
        ("🎧 Studio FLAC", "Best — Highest bitrate", "flac"),
        ("📻 128k Light", "Medium — ~128 kbps", "mp3"),
        ("🍎 M4A Apple", "Best — Highest bitrate", "m4a"),
    ]
    for label, q_target, f_target in aud_presets:
        pb = ctk.CTkButton(
            p_row, text=label, width=88, height=22, font=("Segoe UI", 10, "bold"),
            fg_color=COL_CHECK, hover_color=COL_CHECKH, text_color=COL_TEXT,
            command=lambda q=q_target, f=f_target: _set_aud_preset(q, f)
        )
        pb.pack(side="left", padx=2)
        reg_widget(pb, "check_btns")

    # Row 1: Quality | Format
    row1 = ctk.CTkFrame(frame, fg_color="transparent")
    row1.pack(fill="x", padx=12, pady=(3, 8))

    ctk.CTkLabel(row1, text="Quality:", font=LABEL_FONT).pack(side="left", padx=(0, 4))
    ctk.CTkOptionMenu(row1, variable=q_var, width=175,
                      values=list(AUDIO_BITRATE_MAP.keys())).pack(side="left", padx=(0, 10))

    ctk.CTkLabel(row1, text="Format:", font=LABEL_FONT).pack(side="left", padx=(0, 4))
    ctk.CTkOptionMenu(row1, variable=fmt_var, width=75,
                      values=["mp3", "flac", "wav", "m4a"]).pack(side="left", padx=(0, 10))

    return q_var, fmt_var, vol_boost_var, silence_trim_var

def create_trimmer_card(parent, media_type="Video", info_box_ref=None):
    """Interactive Start/End slider-based clip trimmer card with dynamic size calculation."""
    card = ctk.CTkFrame(parent, fg_color=COL_PANEL, corner_radius=8)
    card.pack(fill="x", padx=20, pady=(2, 6))
    reg_widget(card, "panels")
    
    state = {
        "duration": 0.0,
        "full_bytes": 0,
        "is_syncing": False,
        "info_box": info_box_ref
    }

    # Header Row: Title + Live Size Badge + Reset Button
    hdr = ctk.CTkFrame(card, fg_color="transparent")
    hdr.pack(fill="x", padx=12, pady=(6, 2))
    
    t_lbl = ctk.CTkLabel(hdr, text="✂ Clip Range:", font=LABEL_FONT)
    t_lbl.pack(side="left", padx=(0, 8))
    
    size_lbl = ctk.CTkLabel(hdr, text="Full media (no trim)", font=("Segoe UI", 11, "bold"), text_color=COL_MUTED)
    size_lbl.pack(side="left", padx=2)
    
    def reset_to_full():
        state["is_syncing"] = True
        dur = state["duration"] or 100.0
        start_slider.set(0)
        end_slider.set(dur)
        start_var.set("00:00")
        end_var.set(format_duration(state["duration"]) if state["duration"] > 0 else "")
        state["is_syncing"] = False
        recalc_size()
        
    reset_btn = ctk.CTkButton(
        hdr, text="↺ Full", width=55, height=22, font=("Segoe UI", 10, "bold"),
        fg_color=COL_CHECK, hover_color=COL_CHECKH, text_color=COL_TEXT,
        command=reset_to_full
    )
    reset_btn.pack(side="right")
    reg_widget(reset_btn, "check_btns")

    # Start Row
    row_s = ctk.CTkFrame(card, fg_color="transparent")
    row_s.pack(fill="x", padx=12, pady=(2, 2))
    
    ctk.CTkLabel(row_s, text="Start:", font=("Segoe UI", 11), width=40, anchor="w").pack(side="left")
    start_var = ctk.StringVar(value="00:00")
    start_entry = ctk.CTkEntry(row_s, textvariable=start_var, width=65, font=ENTRY_FONT, height=26)
    start_entry.pack(side="left", padx=(0, 8))
    reg_widget(start_entry, "entries")
    
    start_slider = ctk.CTkSlider(row_s, from_=0, to=100, number_of_steps=100, height=16)
    start_slider.set(0)
    start_slider.pack(side="left", fill="x", expand=True)

    # End Row
    row_e = ctk.CTkFrame(card, fg_color="transparent")
    row_e.pack(fill="x", padx=12, pady=(2, 6))
    
    ctk.CTkLabel(row_e, text="End:", font=("Segoe UI", 11), width=40, anchor="w").pack(side="left")
    end_var = ctk.StringVar(value="")
    end_entry = ctk.CTkEntry(row_e, textvariable=end_var, width=65, font=ENTRY_FONT, height=26, placeholder_text="End")
    end_entry.pack(side="left", padx=(0, 8))
    reg_widget(end_entry, "entries")
    
    end_slider = ctk.CTkSlider(row_e, from_=0, to=100, number_of_steps=100, height=16)
    end_slider.set(100)
    end_slider.pack(side="left", fill="x", expand=True)

    def recalc_size():
        s = start_slider.get()
        e = end_slider.get()
        dur = state["duration"]
        fbytes = state["full_bytes"]
        
        is_trimmed = (s > 0.5) or (dur > 0 and e < dur - 0.5) or (dur == 0 and e < 99.5 and end_var.get().strip() != "")
        if not is_trimmed:
            if fbytes > 0:
                size_lbl.configure(text=f"Full: {format_size(fbytes)} ({format_duration(dur)})", text_color=COL_MUTED)
            else:
                size_lbl.configure(text="Full media (no trim)", text_color=COL_MUTED)
            box = state.get("info_box")
            if box and fbytes > 0:
                try:
                    cur_text = box.get("1.0", "end").strip()
                    if "Title:" in cur_text and "Size:" in cur_text:
                        lines = cur_text.splitlines()
                        new_lines = []
                        for line in lines:
                            if line.startswith("Size:"):
                                new_lines.append(f"Size:   {format_size(fbytes)}")
                            else:
                                new_lines.append(line)
                        update_info_box(box, "\n".join(new_lines), COL_ACCENT)
                except Exception:
                    pass
            return

        clip_sec = max(0.0, e - s)
        if dur > 0 and fbytes > 0:
            raw_est = (clip_sec / dur) * fbytes
            overhead = max(250 * 1024, raw_est * 0.05)
            est_b = int(min(fbytes, raw_est + overhead))
            size_lbl.configure(
                text=f"✂ Clip: ~{format_size(est_b)} ({format_duration(clip_sec)})  •  Full: {format_size(fbytes)}",
                text_color=COL_SUCCESS
            )
            box = state.get("info_box")
            if box:
                try:
                    cur_text = box.get("1.0", "end").strip()
                    if "Title:" in cur_text and "Size:" in cur_text:
                        lines = cur_text.splitlines()
                        new_lines = []
                        for line in lines:
                            if line.startswith("Size:"):
                                new_lines.append(f"Size:   ~{format_size(est_b)} (Clip: {format_duration(s)}→{format_duration(e)})  •  Full: {format_size(fbytes)}")
                            else:
                                new_lines.append(line)
                        update_info_box(box, "\n".join(new_lines), COL_ACCENT)
                except Exception:
                    pass
        else:
            size_lbl.configure(text=f"✂ Clip Duration: {format_duration(clip_sec)}", text_color=COL_ACCENT)

    def on_start_slide(val):
        if state["is_syncing"]: return
        state["is_syncing"] = True
        s = float(val)
        e = end_slider.get()
        if s > e:
            e = s
            end_slider.set(e)
            end_var.set(format_duration(e))
        start_var.set(format_duration(s))
        state["is_syncing"] = False
        recalc_size()

    def on_end_slide(val):
        if state["is_syncing"]: return
        state["is_syncing"] = True
        e = float(val)
        s = start_slider.get()
        if e < s:
            s = e
            start_slider.set(s)
            start_var.set(format_duration(s))
        end_var.set(format_duration(e))
        state["is_syncing"] = False
        recalc_size()

    start_slider.configure(command=on_start_slide)
    end_slider.configure(command=on_end_slide)

    def on_start_text_change(*_):
        if state["is_syncing"]: return
        t = start_var.get().strip()
        sec = parse_timestamp(t)
        if sec is not None:
            state["is_syncing"] = True
            dur = state["duration"]
            if dur > 0:
                sec = min(dur, max(0.0, sec))
            else:
                if sec > end_slider.cget("to"):
                    new_max = max(100.0, sec * 1.5)
                    start_slider.configure(to=new_max)
                    end_slider.configure(to=new_max)
                sec = max(0.0, sec)
            start_slider.set(sec)
            state["is_syncing"] = False
            recalc_size()

    def on_end_text_change(*_):
        if state["is_syncing"]: return
        t = end_var.get().strip()
        sec = parse_timestamp(t)
        if sec is not None:
            state["is_syncing"] = True
            dur = state["duration"]
            if dur > 0:
                sec = min(dur, max(0.0, sec))
            else:
                if sec > end_slider.cget("to"):
                    new_max = max(100.0, sec * 1.5)
                    start_slider.configure(to=new_max)
                    end_slider.configure(to=new_max)
                sec = max(0.0, sec)
            end_slider.set(sec)
            state["is_syncing"] = False
            recalc_size()

    start_var.trace_add("write", on_start_text_change)
    end_var.trace_add("write", on_end_text_change)

    class TrimmerController:
        def update_meta(self, duration, full_bytes):
            state["is_syncing"] = True
            old_dur = state["duration"]
            state["duration"] = float(duration or 0.0)
            state["full_bytes"] = int(full_bytes or 0)
            dur = state["duration"]
            
            user_s = parse_timestamp(start_var.get().strip())
            user_e = parse_timestamp(end_var.get().strip()) if end_var.get().strip() else None

            if dur > 0:
                start_slider.configure(from_=0, to=dur, number_of_steps=max(10, int(dur)))
                end_slider.configure(from_=0, to=dur, number_of_steps=max(10, int(dur)))
                
                # Preserve custom user start if set
                if user_s is not None and user_s > 0.0:
                    s_clamped = min(user_s, dur)
                    start_slider.set(s_clamped)
                    start_var.set(format_duration(s_clamped))
                else:
                    start_slider.set(0)
                    start_var.set("00:00")
                
                # Preserve custom user end if set
                if user_e is not None and user_e > 0.0:
                    if old_dur > 0 and abs(user_e - old_dur) <= 0.5:
                        end_slider.set(dur)
                        end_var.set(format_duration(dur))
                    else:
                        e_clamped = min(user_e, dur)
                        end_slider.set(e_clamped)
                        end_var.set(format_duration(e_clamped))
                else:
                    end_slider.set(dur)
                    end_var.set(format_duration(dur))
            state["is_syncing"] = False
            recalc_size()

        def get_range(self):
            s = start_slider.get()
            e = end_slider.get()
            dur = state["duration"]
            fbytes = state["full_bytes"]
            
            s_parsed = parse_timestamp(start_var.get().strip())
            if s_parsed is not None: s = s_parsed
            e_parsed = parse_timestamp(end_var.get().strip()) if end_var.get().strip() else None
            if e_parsed is not None: e = e_parsed
            
            is_trimmed = (s > 0.5) or (dur > 0 and e < dur - 0.5) or (dur == 0 and e_parsed is not None)
            if not is_trimmed:
                return None, None, False, None
            clip_sec = max(0.0, e - s)
            if dur > 0 and fbytes > 0:
                raw_est = (clip_sec / dur) * fbytes
                overhead = max(250 * 1024, raw_est * 0.05)
                est_b = int(min(fbytes, raw_est + overhead))
                size_str = f"~{format_size(est_b)}"
            else:
                size_str = None
            return format_duration(s), format_duration(e), True, size_str

        def set_info_box(self, box):
            state["info_box"] = box

        def reset(self):
            reset_to_full()

    return TrimmerController()

def make_stale_banner(parent):
    """Full-width amber warning panel — impossible to miss."""
    outer = ctk.CTkFrame(parent, fg_color="#451A03", corner_radius=8)
    outer.pack(fill="x", padx=20, pady=(2, 4))
    lbl = ctk.CTkLabel(outer, text="",
                        font=("Segoe UI", 12, "bold"),
                        text_color=COL_WARN, anchor="center")
    lbl.pack(fill="x", padx=14, pady=7)
    # Expose configure on the label but hide the outer frame when empty
    _orig_configure = lbl.configure
    def _smart_configure(**kwargs):
        if "text" in kwargs:
            if kwargs["text"]:
                outer.pack(fill="x", padx=20, pady=(2, 4))
            else:
                outer.pack_forget()
        _orig_configure(**kwargs)
    lbl.configure = _smart_configure
    outer.pack_forget()   # hidden by default
    return lbl

def bind_url_hint(entry, tab_name, suggestion_tab):
    def _check(*_):
        url  = entry.get().strip()
        kind = detect_url_type(url)
        if not url:
            return
        if kind == "playlist" and "Single" in tab_name:
            set_status(
                f"ℹ  This looks like a playlist URL — consider using '{suggestion_tab}'.",
                COL_MUTED, tab_name)
        elif kind == "video" and "Playlist" in tab_name:
            set_status(
                "ℹ  This looks like a single video URL — consider using a Single tab.",
                COL_MUTED, tab_name)
    entry.bind("<FocusOut>", _check)
    entry.bind("<Return>",   _check)

def bind_keyboard_shortcuts(entry, dl_cmd):
    entry.bind("<Control-s>", lambda e: dl_cmd())
    entry.bind("<Control-S>", lambda e: dl_cmd())

# ==========================================
#  FOOTER — built FIRST so side="bottom" works
#  CRITICAL: footer must be packed before tabview
# ==========================================
footer = ctk.CTkFrame(app, corner_radius=0, fg_color=COL_FOOTER)
footer.pack(side="bottom", fill="x", padx=0, pady=0)

# Row 1: progress bar + % label
prog_row = ctk.CTkFrame(footer, fg_color="transparent")
prog_row.pack(fill="x", padx=0, pady=0)

progress_bar = ctk.CTkProgressBar(prog_row, height=14,
                                   fg_color=COL_PANEL, progress_color=COL_ACCENT,
                                   corner_radius=0)
progress_bar.set(0)
progress_bar.pack(side="left", fill="x", expand=True, padx=0, pady=0)

pct_label = ctk.CTkLabel(prog_row, text=" 0% ", width=46,
                          font=("Consolas", 11, "bold"),
                          text_color=COL_ACCENT, fg_color=COL_FOOTER,
                          anchor="center")
pct_label.pack(side="right", padx=0, pady=0)

# Row 2: status message — full width
status_label = ctk.CTkLabel(footer,
                             text="Ready.",
                             font=("Segoe UI", 13), text_color=COL_MUTED,
                             anchor="w")
status_label.pack(fill="x", padx=16, pady=(6, 2))

# Row 3: session counter + STOP button
bottom_row = ctk.CTkFrame(footer, fg_color="transparent")
bottom_row.pack(fill="x", padx=14, pady=(2, 10))

dl_counter_label = ctk.CTkLabel(bottom_row,
                                  text="↓  0 completed this session",
                                  font=("Segoe UI", 11), text_color=COL_MUTED,
                                  anchor="w")
dl_counter_label.pack(side="left")

btn_queue = ctk.CTkButton(
    bottom_row, text="📋  VIEW QUEUE", width=180, height=36,
    fg_color=COL_ACCENT,
    font=("Segoe UI", 13, "bold"),
    command=lambda: tabview.set("Queue"))
btn_queue.pack(side="right")

# ==========================================
#  MAIN TAB VIEW — packed AFTER footer
# ==========================================
tabview = ctk.CTkTabview(app, width=920, anchor="nw",
                          fg_color=COL_DARK,
                          segmented_button_fg_color=COL_PANEL,
                          command=on_tab_change)
tabview.pack(fill="both", expand=True, pady=(6, 0), padx=10)
tabview._segmented_button.configure(
    font=("Segoe UI", 12, "bold"),
    text_color=COL_TEXT,
    unselected_color=COL_PANEL,
    unselected_hover_color=COL_CHECK,
    selected_color=COL_DL,
    selected_hover_color=COL_DLH
)
for tab in TAB_NAMES:
    tabview.add(tab)

# ==========================================
#  ACTION WRAPPERS
# ==========================================
def act_svid_check():
    link = vid_entry.get().strip()
    if not link:
        set_status("⚠  Paste a link first.", COL_WARN, "Single Video"); return
    execute_standard_analysis(
        get_video_opts(vid_q_var, vid_s_var, vid_fmt_var, vid_path_var.get(), True),
        [link], vid_info_box, is_audio=False, target_quality=vid_q_var.get(), tab="Single Video",
        thumb_label=vid_thumb_label, stale_banner=vid_stale_banner)

def act_svid_dl(start_paused=False):
    link = vid_entry.get().strip()
    if not link:
        set_status("⚠  Paste a link first.", COL_WARN, "Single Video"); return
    title, full_size = get_info_details(vid_info_box, link)
    start_t, end_t, is_trimmed, clip_size = vid_trimmer.get_range() if vid_trimmer else (None, None, False, None)
    seg_label = f"{start_t}-{end_t}" if is_trimmed else None
    size_to_pass = clip_size if (is_trimmed and clip_size) else full_size
    run_download_thread(
        get_video_opts(vid_q_var, vid_s_var, vid_fmt_var, vid_path_var.get(),
                       start_time=start_t if is_trimmed else None,
                       end_time=end_t if is_trimmed else None),
        [link], vid_path_var.get(), "Single-Video", title, "Single Video",
        size_to_pass, vid_q_var.get(), vid_fmt_var.get(), start_paused,
        volume_boost=vid_vol_var.get(), trim_silence=vid_trim_var.get(), segment=seg_label)

def act_saud_check():
    link = aud_entry.get().strip()
    if not link:
        set_status("⚠  Paste a link first.", COL_WARN, "Single Audio"); return
    execute_standard_analysis(
        get_audio_opts(aud_q_var, aud_fmt_var, aud_path_var.get(), True),
        [link], aud_info_box, is_audio=True,
        audio_bitrate=get_audio_bitrate(aud_q_var), tab="Single Audio",
        thumb_label=aud_thumb_label, stale_banner=aud_stale_banner)

def act_saud_dl(start_paused=False):
    link = aud_entry.get().strip()
    if not link:
        set_status("⚠  Paste a link first.", COL_WARN, "Single Audio"); return
    title, full_size = get_info_details(aud_info_box, link)
    start_t, end_t, is_trimmed, clip_size = aud_trimmer.get_range() if aud_trimmer else (None, None, False, None)
    seg_label = f"{start_t}-{end_t}" if is_trimmed else None
    size_to_pass = clip_size if (is_trimmed and clip_size) else full_size
    run_download_thread(
        get_audio_opts(aud_q_var, aud_fmt_var, aud_path_var.get(),
                       start_time=start_t if is_trimmed else None,
                       end_time=end_t if is_trimmed else None),
        [link], aud_path_var.get(), "Single-Audio", title, "Single Audio",
        size_to_pass, aud_q_var.get(), aud_fmt_var.get(), start_paused,
        volume_boost=aud_vol_var.get(), trim_silence=aud_trim_var.get(), segment=seg_label)

def act_bvid_check():
    links = [l for l in bvid_text.get("1.0", "end").splitlines() if l.strip()]
    execute_standard_analysis(
        get_video_opts(bvid_q_var, bvid_s_var, bvid_fmt_var, bvid_path_var.get(), True),
        links, bvid_info_box, is_audio=False, target_quality=bvid_q_var.get(), tab="Batch Video",
        thumb_label=bvid_thumb_label, stale_banner=bvid_stale_banner)

def act_bvid_dl(start_paused=False):
    links = [l for l in bvid_text.get("1.0", "end").splitlines() if l.strip()]
    if not links:
        set_status("⚠  No links in the box.", COL_WARN, "Batch Video"); return
    title, size = get_info_details(bvid_info_box, "Batch Video")
    opts = get_video_opts(bvid_q_var, bvid_s_var, bvid_fmt_var, bvid_path_var.get())
    for i, link in enumerate(links):
        hint = f"Batch Video [{i+1}/{len(links)}]" if len(links) > 1 else title
        run_download_thread(
            dict(opts), [link], bvid_path_var.get(), "Batch-Video", hint, "Batch Video",
            size if len(links) == 1 else "Unknown", bvid_q_var.get(), bvid_fmt_var.get(), start_paused,
            volume_boost=bvid_vol_var.get(), trim_silence=bvid_trim_var.get())

def act_baud_check():
    links = [l for l in baud_text.get("1.0", "end").splitlines() if l.strip()]
    execute_standard_analysis(
        get_audio_opts(baud_q_var, baud_fmt_var, baud_path_var.get(), True),
        links, baud_info_box, is_audio=True,
        audio_bitrate=get_audio_bitrate(baud_q_var), tab="Batch Audio",
        thumb_label=baud_thumb_label, stale_banner=baud_stale_banner)

def act_baud_dl(start_paused=False):
    links = [l for l in baud_text.get("1.0", "end").splitlines() if l.strip()]
    if not links:
        set_status("⚠  No links in the box.", COL_WARN, "Batch Audio"); return
    title, size = get_info_details(baud_info_box, "Batch Audio")
    opts = get_audio_opts(baud_q_var, baud_fmt_var, baud_path_var.get())
    for i, link in enumerate(links):
        hint = f"Batch Audio [{i+1}/{len(links)}]" if len(links) > 1 else title
        run_download_thread(
            dict(opts), [link], baud_path_var.get(), "Batch-Audio", hint, "Batch Audio",
            size if len(links) == 1 else "Unknown", baud_q_var.get(), baud_fmt_var.get(), start_paused,
            volume_boost=baud_vol_var.get(), trim_silence=baud_trim_var.get())

def act_pvid_check():
    analyze_playlist(
        get_video_opts(pvid_q_var, pvid_s_var, pvid_fmt_var, pvid_path_var.get(), True),
        pvid_entry.get().strip(), pvid_scroll, pvid_checkboxes,
        pvid_dynamic_lbl, pvid_stale_banner, is_audio=False, target_quality=pvid_q_var.get(), tab="Playlist Video",
        thumb_label=pvid_thumb_label)

def act_pvid_dl(start_paused=False):
    start_playlist_download(pvid_q_var, pvid_s_var, pvid_fmt_var,
                             pvid_path_var.get(), pvid_entry.get().strip(),
                             pvid_checkboxes, True, "Playlist Video", start_paused,
                             volume_boost=pvid_vol_var.get(), trim_silence=pvid_trim_var.get())

def act_paud_check():
    analyze_playlist(
        get_audio_opts(paud_q_var, paud_fmt_var, paud_path_var.get(), True),
        paud_entry.get().strip(), paud_scroll, paud_checkboxes,
        paud_dynamic_lbl, paud_stale_banner, is_audio=True,
        audio_bitrate=get_audio_bitrate(paud_q_var), tab="Playlist Audio",
        thumb_label=paud_thumb_label)

def act_paud_dl(start_paused=False):
    start_playlist_download(paud_q_var, None, paud_fmt_var,
                             paud_path_var.get(), paud_entry.get().strip(),
                             paud_checkboxes, False, "Playlist Audio", start_paused,
                             volume_boost=paud_vol_var.get(), trim_silence=paud_trim_var.get())

# ==========================================
#  TAB 1 — SINGLE VIDEO
# ==========================================
t1 = tabview.tab("Single Video")
t1_scroll_main = ctk.CTkScrollableFrame(t1, fg_color="transparent")
t1_scroll_main.pack(fill="both", expand=True, padx=0, pady=0)

t1_top = ctk.CTkFrame(t1_scroll_main, fg_color="transparent")
t1_top.pack(fill="x", padx=20, pady=(8, 0))
t1_left = ctk.CTkFrame(t1_top, fg_color="transparent")
t1_left.pack(side="left", fill="both", expand=True)
make_section_label(t1_left, "Video link")
vid_entry = make_entry_row(t1_left, "Paste YouTube / any site URL here…")
bind_url_hint(vid_entry, "Single Video", "Playlist Video")
make_section_label(t1_left, "Options")
vid_q_var, vid_s_var, vid_fmt_var, vid_vol_var, vid_trim_var = create_vid_options(t1_left)
vid_trimmer = create_trimmer_card(t1_left, "Video")
vid_path_var   = create_path_selector(t1_left, VID_DIR)
vid_thumb_label = make_thumb_panel(t1_top)

make_divider(t1_scroll_main)
btn_check_vid  = make_check_btn(t1_scroll_main, "Step 1 — Check size & preview", act_svid_check)
vid_stale_banner = make_stale_banner(t1_scroll_main)
vid_info_box   = make_info_box(t1_scroll_main, height=65)
vid_trimmer.set_info_box(vid_info_box)
btn_dl_vid, btn_q_vid = make_dl_btn_group(t1_scroll_main, "⬇  Download Video", act_svid_dl, lambda: act_svid_dl(start_paused=True))
bind_keyboard_shortcuts(vid_entry, act_svid_dl)
attach_auto_check([vid_q_var, vid_s_var, vid_fmt_var, vid_vol_var], vid_entry, act_svid_check)
bind_url_change_clear(vid_entry, vid_info_box, vid_stale_banner, vid_trimmer)

# ==========================================
#  TAB 2 — SINGLE AUDIO
# ==========================================
t2 = tabview.tab("Single Audio")
t2_scroll_main = ctk.CTkScrollableFrame(t2, fg_color="transparent")
t2_scroll_main.pack(fill="both", expand=True, padx=0, pady=0)

t2_top = ctk.CTkFrame(t2_scroll_main, fg_color="transparent")
t2_top.pack(fill="x", padx=20, pady=(8, 0))
t2_left = ctk.CTkFrame(t2_top, fg_color="transparent")
t2_left.pack(side="left", fill="both", expand=True)
make_section_label(t2_left, "Audio link")
aud_entry = make_entry_row(t2_left, "Paste YouTube / any site URL here…")
bind_url_hint(aud_entry, "Single Audio", "Playlist Audio")
make_section_label(t2_left, "Options")
aud_q_var, aud_fmt_var, aud_vol_var, aud_trim_var = create_aud_options(t2_left)
aud_trimmer = create_trimmer_card(t2_left, "Audio")
aud_path_var   = create_path_selector(t2_left, AUD_DIR)
aud_thumb_label = make_thumb_panel(t2_top, "Thumbnail\nappears here")

make_divider(t2_scroll_main)
btn_check_aud  = make_check_btn(t2_scroll_main, "Step 1 — Check size & preview", act_saud_check)
aud_stale_banner = make_stale_banner(t2_scroll_main)
aud_info_box   = make_info_box(t2_scroll_main, height=65)
aud_trimmer.set_info_box(aud_info_box)
btn_dl_aud, btn_q_aud = make_dl_btn_group(t2_scroll_main, "⬇  Download Audio", act_saud_dl, lambda: act_saud_dl(start_paused=True))
bind_keyboard_shortcuts(aud_entry, act_saud_dl)
attach_auto_check([aud_q_var, aud_fmt_var, aud_vol_var], aud_entry, act_saud_check)
bind_url_change_clear(aud_entry, aud_info_box, aud_stale_banner, aud_trimmer)

# ==========================================
#  TAB 3 — BATCH VIDEO
# ==========================================
t3 = tabview.tab("Batch Video")
t3_scroll_main = ctk.CTkScrollableFrame(t3, fg_color="transparent")
t3_scroll_main.pack(fill="both", expand=True, padx=0, pady=0)

t3_top = ctk.CTkFrame(t3_scroll_main, fg_color="transparent")
t3_top.pack(fill="x", padx=20, pady=(8, 0))
t3_left = ctk.CTkFrame(t3_top, fg_color="transparent")
t3_left.pack(side="left", fill="both", expand=True)
make_section_label(t3_left, "Video links  (one per line)")
bvid_text = make_textbox_row(t3_left)
make_section_label(t3_left, "Options")
bvid_q_var, bvid_s_var, bvid_fmt_var, bvid_vol_var, bvid_trim_var = create_vid_options(t3_left)
bvid_path_var   = create_path_selector(t3_left, VID_DIR)
bvid_thumb_label = make_thumb_panel(t3_top, "First link\npreview")

make_divider(t3_scroll_main)
btn_check_bvid  = make_check_btn(t3_scroll_main, "Step 1 — Analyze links", act_bvid_check)
bvid_stale_banner = make_stale_banner(t3_scroll_main)
bvid_info_box   = make_info_box(t3_scroll_main, height=75)
btn_dl_bvid, btn_q_bvid = make_dl_btn_group(t3_scroll_main, "⬇  Download Batch", act_bvid_dl, lambda: act_bvid_dl(start_paused=True))

attach_auto_check([bvid_q_var, bvid_s_var, bvid_fmt_var, bvid_vol_var], bvid_text, act_bvid_check)
bind_text_change_clear(bvid_text, bvid_info_box, bvid_stale_banner)

# ==========================================
#  TAB 4 — BATCH AUDIO
# ==========================================
t4 = tabview.tab("Batch Audio")
t4_scroll_main = ctk.CTkScrollableFrame(t4, fg_color="transparent")
t4_scroll_main.pack(fill="both", expand=True, padx=0, pady=0)

t4_top = ctk.CTkFrame(t4_scroll_main, fg_color="transparent")
t4_top.pack(fill="x", padx=20, pady=(8, 0))
t4_left = ctk.CTkFrame(t4_top, fg_color="transparent")
t4_left.pack(side="left", fill="both", expand=True)
make_section_label(t4_left, "Audio links  (one per line)")
baud_text = make_textbox_row(t4_left)
make_section_label(t4_left, "Options")
baud_q_var, baud_fmt_var, baud_vol_var, baud_trim_var = create_aud_options(t4_left)
baud_path_var   = create_path_selector(t4_left, AUD_DIR)
baud_thumb_label = make_thumb_panel(t4_top, "First link\npreview")

make_divider(t4_scroll_main)
btn_check_baud    = make_check_btn(t4_scroll_main, "Step 1 — Analyze links", act_baud_check)
baud_stale_banner = make_stale_banner(t4_scroll_main)
baud_info_box     = make_info_box(t4_scroll_main, height=75)
btn_dl_baud, btn_q_baud = make_dl_btn_group(t4_scroll_main, "⬇  Download Batch", act_baud_dl, lambda: act_baud_dl(start_paused=True))

attach_auto_check([baud_q_var, baud_fmt_var, baud_vol_var], baud_text, act_baud_check)
bind_text_change_clear(baud_text, baud_info_box, baud_stale_banner)

# ==========================================
#  TAB 5 — PLAYLIST VIDEO
# ==========================================
t5 = tabview.tab("Playlist Video")
t5_scroll_main = ctk.CTkScrollableFrame(t5, fg_color="transparent")
t5_scroll_main.pack(fill="both", expand=True, padx=0, pady=0)

t5_top = ctk.CTkFrame(t5_scroll_main, fg_color="transparent")
t5_top.pack(fill="x", padx=20, pady=(8, 0))
t5_left = ctk.CTkFrame(t5_top, fg_color="transparent")
t5_left.pack(side="left", fill="both", expand=True)
make_section_label(t5_left, "Playlist link")
pvid_entry = make_entry_row(t5_left, "Paste YouTube playlist URL here…")
bind_url_hint(pvid_entry, "Playlist Video", "Single Video")
make_section_label(t5_left, "Options")
pvid_q_var, pvid_s_var, pvid_fmt_var, pvid_vol_var, pvid_trim_var = create_vid_options(t5_left)
pvid_path_var   = create_path_selector(t5_left, VID_DIR)
pvid_thumb_label = make_thumb_panel(t5_top, "Playlist\npreview")

make_divider(t5_scroll_main)
pvid_stale_banner = make_stale_banner(t5_scroll_main)
btn_check_pvid = make_check_btn(t5_scroll_main, "Step 1 — Fetch playlist items", act_pvid_check)

# ── Unified Actions Ribbon (Select All, Deselect All, Range Selector) ──
pvid_tools = ctk.CTkFrame(t5_scroll_main, fg_color=COL_PANEL, corner_radius=8)
pvid_tools.pack(fill="x", padx=20, pady=(6, 4))
pvid_tools_row = ctk.CTkFrame(pvid_tools, fg_color="transparent")
pvid_tools_row.pack(fill="x", padx=10, pady=6)

for txt, st in [("Select all", 1), ("Deselect all", 0)]:
    col = COL_ACCENT if st == 1 else COL_CHECK
    b   = ctk.CTkButton(pvid_tools_row, text=txt, width=95, height=28, font=BTN_SUB,
                        fg_color=col,
                        command=lambda s=st: toggle_all_checkboxes(
                            pvid_checkboxes, s, pvid_dynamic_lbl))
    b.pack(side="left", padx=(0, 6))
    MANAGED_BUTTONS.append(b)

ctk.CTkLabel(pvid_tools_row, text="Range:", font=LABEL_FONT).pack(side="left", padx=(10, 4))
pvid_range_entry = ctk.CTkEntry(pvid_tools_row, width=95, height=28, font=ENTRY_FONT, placeholder_text="e.g. 1-10")
pvid_range_entry.pack(side="left", padx=(0, 6))

def _apply_pvid_range():
    txt = pvid_range_entry.get().strip()
    if not txt or not pvid_checkboxes: return
    try:
        if "-" in txt:
            a, b = txt.split("-", 1)
            sel = set(range(int(a.strip()), int(b.strip()) + 1))
        elif "," in txt:
            sel = {int(x.strip()) for x in txt.split(",")}
        else:
            sel = {int(txt)}
        for idx, var, _, _ in pvid_checkboxes:
            var.set(1 if idx in sel else 0)
        update_dynamic_size(pvid_checkboxes, pvid_dynamic_lbl)
    except Exception:
        pass

ctk.CTkButton(pvid_tools_row, text="Apply", width=65, height=28, font=BTN_SUB,
              fg_color=COL_CHECK, hover_color=COL_CHECKH,
              command=_apply_pvid_range).pack(side="left")

# ── Estimated Total Summary (pinned at top above list) ──
pvid_summary = ctk.CTkFrame(t5_scroll_main, fg_color=COL_DARK, corner_radius=8)
pvid_summary.pack(fill="x", padx=20, pady=(4, 4))
reg_widget(pvid_summary, "dark_containers")
pvid_dynamic_lbl = ctk.CTkLabel(pvid_summary,
    text="Selected: 0 / 0   |   Est. total size: —",
    text_color=COL_ACCENT, font=("Segoe UI", 14, "bold"), anchor="center")
pvid_dynamic_lbl.pack(fill="x", padx=16, pady=8)
reg_widget(pvid_dynamic_lbl, "accent_labels")

# ── Spacious Playlist Items Checklist ──
pvid_checkboxes = []
pvid_scroll = ctk.CTkScrollableFrame(t5_scroll_main, fg_color=COL_DARK, height=280)
pvid_scroll.pack(fill="both", expand=True, padx=20, pady=(4, 6))
reg_widget(pvid_scroll, "dark_containers")

btn_dl_pvid, btn_q_pvid = make_playlist_dl_btn_group(t5_scroll_main, "⬇  Download Selected", act_pvid_dl, lambda: act_pvid_dl(start_paused=True))
pvid_info_box = make_info_box(t5_scroll_main, height=1)
attach_auto_check([pvid_q_var, pvid_s_var, pvid_fmt_var, pvid_vol_var], pvid_entry, act_pvid_check)
bind_url_change_clear(pvid_entry, pvid_info_box, pvid_stale_banner)
pvid_info_box.pack_forget()

# ==========================================
#  TAB 6 — PLAYLIST AUDIO
# ==========================================
t6 = tabview.tab("Playlist Audio")
t6_scroll_main = ctk.CTkScrollableFrame(t6, fg_color="transparent")
t6_scroll_main.pack(fill="both", expand=True, padx=0, pady=0)

t6_top = ctk.CTkFrame(t6_scroll_main, fg_color="transparent")
t6_top.pack(fill="x", padx=20, pady=(8, 0))
t6_left = ctk.CTkFrame(t6_top, fg_color="transparent")
t6_left.pack(side="left", fill="both", expand=True)
make_section_label(t6_left, "Playlist link")
paud_entry = make_entry_row(t6_left, "Paste YouTube playlist URL here…")
bind_url_hint(paud_entry, "Playlist Audio", "Single Audio")
make_section_label(t6_left, "Options")
paud_q_var, paud_fmt_var, paud_vol_var, paud_trim_var = create_aud_options(t6_left)
paud_path_var    = create_path_selector(t6_left, AUD_DIR)
paud_thumb_label  = make_thumb_panel(t6_top, "Playlist cover\nappears here")

make_divider(t6_scroll_main)
paud_stale_banner = make_stale_banner(t6_scroll_main)
btn_check_paud    = make_check_btn(t6_scroll_main, "Step 1 — Fetch checklist", act_paud_check)

# ── Unified Actions Ribbon (Select All, Deselect All, Range Selector) ──
paud_tools = ctk.CTkFrame(t6_scroll_main, fg_color=COL_PANEL, corner_radius=8)
paud_tools.pack(fill="x", padx=20, pady=(6, 4))
paud_tools_row = ctk.CTkFrame(paud_tools, fg_color="transparent")
paud_tools_row.pack(fill="x", padx=10, pady=6)

for txt, st in [("Select all", 1), ("Deselect all", 0)]:
    col = COL_ACCENT if st == 1 else COL_CHECK
    b   = ctk.CTkButton(paud_tools_row, text=txt, width=95, height=28, font=BTN_SUB,
                        fg_color=col,
                        command=lambda s=st: toggle_all_checkboxes(
                            paud_checkboxes, s, paud_dynamic_lbl))
    b.pack(side="left", padx=(0, 6))
    MANAGED_BUTTONS.append(b)

ctk.CTkLabel(paud_tools_row, text="Range:", font=LABEL_FONT).pack(side="left", padx=(10, 4))
paud_range_entry = ctk.CTkEntry(paud_tools_row, width=95, height=28, font=ENTRY_FONT, placeholder_text="e.g. 1-10")
paud_range_entry.pack(side="left", padx=(0, 6))

def _apply_paud_range():
    txt = paud_range_entry.get().strip()
    if not txt or not paud_checkboxes: return
    try:
        if "-" in txt:
            a, b = txt.split("-", 1)
            sel = set(range(int(a.strip()), int(b.strip()) + 1))
        elif "," in txt:
            sel = {int(x.strip()) for x in txt.split(",")}
        else:
            sel = {int(txt)}
        for idx, var, _, _ in paud_checkboxes:
            var.set(1 if idx in sel else 0)
        update_dynamic_size(paud_checkboxes, paud_dynamic_lbl)
    except Exception:
        pass

ctk.CTkButton(paud_tools_row, text="Apply", width=65, height=28, font=BTN_SUB,
              fg_color=COL_CHECK, hover_color=COL_CHECKH,
              command=_apply_paud_range).pack(side="left")

# ── Estimated Total Summary (pinned at top above list) ──
paud_summary = ctk.CTkFrame(t6_scroll_main, fg_color=COL_DARK, corner_radius=8)
paud_summary.pack(fill="x", padx=20, pady=(4, 4))
reg_widget(paud_summary, "dark_containers")
paud_dynamic_lbl = ctk.CTkLabel(paud_summary,
    text="Selected: 0 / 0   |   Est. total size: —",
    text_color=COL_ACCENT, font=("Segoe UI", 14, "bold"), anchor="center")
paud_dynamic_lbl.pack(fill="x", padx=16, pady=8)
reg_widget(paud_dynamic_lbl, "accent_labels")

# ── Spacious Playlist Items Checklist ──
paud_checkboxes = []
paud_scroll = ctk.CTkScrollableFrame(t6_scroll_main, fg_color=COL_DARK, height=280)
paud_scroll.pack(fill="both", expand=True, padx=20, pady=(4, 6))
reg_widget(paud_scroll, "dark_containers")

btn_dl_paud, btn_q_paud = make_playlist_dl_btn_group(t6_scroll_main, "⬇  Download Selected", act_paud_dl, lambda: act_paud_dl(start_paused=True))
paud_info_box = make_info_box(t6_scroll_main, height=1)
attach_auto_check([paud_q_var, paud_fmt_var, paud_vol_var], paud_entry, act_paud_check)
bind_url_change_clear(paud_entry, paud_info_box, paud_stale_banner)
paud_info_box.pack_forget()

# ==========================================
#  TAB QUEUE
# ==========================================
t_queue = tabview.tab("Queue")
make_section_label(t_queue, "Download Queue")

# ── Live Network Monitor & Throughput Graph ──
net_frame = ctk.CTkFrame(t_queue, fg_color=COL_PANEL, corner_radius=10)
net_frame.pack(fill="x", padx=20, pady=(2, 6))

net_top = ctk.CTkFrame(net_frame, fg_color="transparent")
net_top.pack(fill="x", padx=12, pady=(8, 4))

lbl_q_speed = ctk.CTkLabel(net_top, text="⚡ Speed: 0 B/s", font=("Segoe UI", 12, "bold"), text_color=COL_ACCENT)
lbl_q_speed.pack(side="left", padx=(0, 18))
lbl_q_speed_ref = lbl_q_speed

lbl_q_peak = ctk.CTkLabel(net_top, text="▲ Peak: 0 B/s", font=("Segoe UI", 11), text_color=COL_MUTED)
lbl_q_peak.pack(side="left", padx=(0, 18))
lbl_q_peak_ref = lbl_q_peak

lbl_q_active = ctk.CTkLabel(net_top, text="⬇ Active: 0", font=("Segoe UI", 11), text_color=COL_MUTED)
lbl_q_active.pack(side="left", padx=(0, 18))
lbl_q_active_ref = lbl_q_active

lbl_q_pending = ctk.CTkLabel(net_top, text="⏳ Pending: 0", font=("Segoe UI", 11), text_color=COL_MUTED)
lbl_q_pending.pack(side="left", padx=(0, 18))
lbl_q_pending_ref = lbl_q_pending

lbl_q_total = ctk.CTkLabel(net_top, text="📦 Session: 0 completed", font=("Segoe UI", 11), text_color=COL_MUTED)
lbl_q_total.pack(side="right")
lbl_q_total_ref = lbl_q_total

speed_canvas = ctk.CTkCanvas(net_frame, height=65, bg="#080C14", highlightthickness=0)
speed_canvas.pack(fill="x", padx=12, pady=(0, 8))
speed_canvas_ref = speed_canvas

queue_ctrl = ctk.CTkFrame(t_queue, fg_color="transparent")
queue_ctrl.pack(fill="x", padx=20, pady=(2, 2))

queue_search_var = ctk.StringVar(value="")
queue_filter_var = ctk.StringVar(value="All")

queue_search_entry = ctk.CTkEntry(queue_ctrl, placeholder_text="🔍 Filter queue...",
                                  textvariable=queue_search_var, width=200, font=("Segoe UI", 12))
queue_search_entry.pack(side="left", padx=(0, 6))

_queue_search_timer = None
def _on_queue_search_change(*_):
    global _queue_search_timer
    if _queue_search_timer:
        try: app.after_cancel(_queue_search_timer)
        except Exception: pass
    _queue_search_timer = app.after(250, refresh_queue_tab)
queue_search_var.trace_add("write", _on_queue_search_change)

def _set_queue_filter(st):
    queue_filter_var.set(st)
    refresh_queue_tab()

for st_label, st_val in [("All", "All"), ("Active", "Active"), ("Paused", "Paused"), ("Done", "Done"), ("Error", "Error")]:
    ctk.CTkButton(
        queue_ctrl, text=st_label, width=54, height=28, font=("Segoe UI", 10, "bold"),
        fg_color=COL_CHECK, hover_color=COL_CHECKH,
        command=lambda s=st_val: _set_queue_filter(s)
    ).pack(side="left", padx=2)

ctk.CTkButton(queue_ctrl, text="Clear Finished", width=110, height=28, font=BTN_SUB,
              command=global_queue.clear_finished).pack(side="right")
queue_box = ctk.CTkScrollableFrame(t_queue, fg_color=COL_DARK)
queue_box.pack(fill="both", expand=True, padx=20, pady=(4, 14))
queue_box_ref = queue_box
refresh_queue_tab()

# ==========================================
#  TAB 7 — HISTORY
# ==========================================
t7 = tabview.tab("History")
make_section_label(t7, "Download History")

hist_ctrl = ctk.CTkFrame(t7, fg_color="transparent")
hist_ctrl.pack(fill="x", padx=20, pady=(2, 6))

hist_search_var = ctk.StringVar(value="")
hist_filter_var = ctk.StringVar(value="All")

# Search entry with live trace
search_wrap = ctk.CTkFrame(hist_ctrl, fg_color="transparent")
search_wrap.pack(side="left", fill="x", expand=True, padx=(0, 8))

hist_search_entry = ctk.CTkEntry(
    search_wrap, placeholder_text="🔍 Search history by title, URL, quality...",
    textvariable=hist_search_var, font=("Segoe UI", 12), height=32
)
hist_search_entry.pack(side="left", fill="x", expand=True, padx=(0, 4))
_hist_search_timer = None
def _on_hist_search_change(*_):
    global _hist_search_timer
    if _hist_search_timer:
        try: app.after_cancel(_hist_search_timer)
        except Exception: pass
    _hist_search_timer = app.after(250, refresh_history_tab)
hist_search_var.trace_add("write", _on_hist_search_change)

def _clear_search():
    hist_search_var.set("")
    hist_search_entry.delete(0, "end")
    refresh_history_tab()

ctk.CTkButton(search_wrap, text="✕", width=32, height=32, font=("Segoe UI", 12, "bold"),
              fg_color=COL_CHECK, hover_color=COL_CHECKH, command=_clear_search).pack(side="left")

# Filter pills
def _set_hist_filter(cat):
    hist_filter_var.set(cat)
    refresh_history_tab()

filter_pills_frame = ctk.CTkFrame(hist_ctrl, fg_color="transparent")
filter_pills_frame.pack(side="left", padx=(0, 8))

for cat_label, cat_val in [("All", "All"), ("🎬 Video", "Video"), ("🎵 Audio", "Audio")]:
    ctk.CTkButton(
        filter_pills_frame, text=cat_label, width=68, height=32, font=("Segoe UI", 11, "bold"),
        fg_color=COL_CHECK, hover_color=COL_CHECKH,
        command=lambda c=cat_val: _set_hist_filter(c)
    ).pack(side="left", padx=2)

def clear_history():
    if messagebox.askyesno("Clear history", "Delete all download history?"):
        try:
            if os.path.exists(HISTORY_FILE):
                os.remove(HISTORY_FILE)
        except Exception:
            pass
        refresh_history_tab()

ctk.CTkButton(hist_ctrl, text="Refresh", width=75, height=32, font=BTN_SUB,
              command=refresh_history_tab).pack(side="right", padx=(4, 0))
ctk.CTkButton(hist_ctrl, text="Clear All", width=75, height=32, font=BTN_SUB,
              fg_color="#7F1D1D", hover_color="#450A0A",
              command=clear_history).pack(side="right")

history_box = ctk.CTkScrollableFrame(t7, fg_color=COL_DARK)
history_box.pack(fill="both", expand=True, padx=20, pady=(2, 14))
history_box_ref = history_box
refresh_history_tab()

# ==========================================
#  TAB 8 — SETTINGS
# ==========================================
t8 = tabview.tab("Settings")
# Scrollable wrapper — ensures About section is never cut off
t8_scroll = ctk.CTkScrollableFrame(t8, fg_color="transparent")
t8_scroll.pack(fill="both", expand=True, padx=0, pady=0)

make_section_label(t8_scroll, "About")
about_frame = ctk.CTkFrame(t8_scroll, fg_color=COL_PANEL, corner_radius=10)
about_frame.pack(fill="x", padx=20, pady=(4, 8))
reg_widget(about_frame, "panels")

# Display App Logo in About Card
_logo_png = os.path.join(os.path.dirname(os.path.abspath(__file__)) if '__file__' in globals() else os.getcwd(), "icon.png")
if hasattr(sys, '_MEIPASS'):
    _meipass_png = os.path.join(sys._MEIPASS, "icon.png")
    if os.path.isfile(_meipass_png):
        _logo_png = _meipass_png
if PIL_AVAILABLE and os.path.isfile(_logo_png):
    try:
        with Image.open(_logo_png) as _lim:
            _app_logo_ctk = ctk.CTkImage(light_image=_lim.copy(), dark_image=_lim.copy(), size=(64, 64))
        _logo_img_lbl = ctk.CTkLabel(about_frame, image=_app_logo_ctk, text="")
        _logo_img_lbl.image = _app_logo_ctk
        _logo_img_lbl.pack(pady=(12, 0))
    except Exception:
        pass

_about_title = ctk.CTkLabel(about_frame,
    text=f"Hedra Downloader PRO {APP_VERSION}",
    font=("Segoe UI", 15, "bold"), text_color=COL_TEXT
)
_about_title.pack(pady=(4, 2))
reg_widget(_about_title, "text_labels")

_about_author = ctk.CTkLabel(about_frame,
    text=f"Made by  {APP_AUTHOR}",
    font=("Segoe UI", 12, "bold"), text_color=COL_ACCENT
)
_about_author.pack(pady=(0, 4))
reg_widget(_about_author, "accent_labels")

_about_desc = ctk.CTkLabel(about_frame,
    text="Powered by yt-dlp  •  FFmpeg  •  customtkinter",
    font=("Segoe UI", 11), text_color=COL_MUTED
)
_about_desc.pack(pady=(0, 4))
reg_widget(_about_desc, "muted_labels")

_about_path = ctk.CTkLabel(about_frame,
    text=f"Downloads → {BASE_DIR}",
    font=("Consolas", 10), text_color=COL_MUTED
)
_about_path.pack(pady=(0, 12))
reg_widget(_about_path, "muted_labels")

make_divider(t8_scroll)

# ── Appearance section ────────────────────────────────────
make_section_label(t8_scroll, "Appearance & Theme")
_pal_outer = ctk.CTkFrame(t8_scroll, fg_color=COL_PANEL, corner_radius=8)
_pal_outer.pack(fill="x", padx=20, pady=6)
reg_widget(_pal_outer, "panels")

_pal_row = ctk.CTkFrame(_pal_outer, fg_color="transparent")
_pal_row.pack(fill="x", padx=12, pady=10)

def apply_palette(name):
    """Save palette choice and apply live in-memory instantly."""
    global _ACTIVE_PALETTE
    _ACTIVE_PALETTE = name
    try:
        save_settings()
    except Exception:
        pass
    recolor_ui_live(name)

_PAL_PREVIEWS = {
    "Default":   ("#38BDF8", "#0B0F19", "Sky blue / Midnight Navy"),
    "Pure Dark": ("#A78BFA", "#000000", "Violet / OLED Pure Black"),
}

for _pname, (_pacc, _pbg, _pdesc) in _PAL_PREVIEWS.items():
    _card = ctk.CTkFrame(_pal_row, fg_color=_pbg, corner_radius=10,
                         border_width=2 if _pname == _ACTIVE_PALETTE else 0,
                         border_color=_pacc)
    _card.pack(side="left", padx=8, pady=6, ipadx=10, ipady=8, fill="x", expand=True)
    _pal_cards_dict[_pname] = _card
    
    ctk.CTkLabel(_card, text=_pname, font=("Segoe UI", 12, "bold"),
                 text_color="#FFFFFF").pack(padx=12, pady=(6, 2))
    ctk.CTkLabel(_card, text=_pdesc, font=("Segoe UI", 9),
                 text_color="#94A3B8", wraplength=180).pack(padx=12, pady=(0, 6))
    _dot = ctk.CTkFrame(_card, width=24, height=24, corner_radius=12, fg_color=_pacc)
    _dot.pack(pady=(0, 8))
    ctk.CTkButton(_card, text="Apply Theme", width=110, height=28, font=BTN_SUB,
                  fg_color=_pacc,
                  hover_color="#1E3A8A",
                  text_color="#FFFFFF",
                  command=lambda n=_pname: apply_palette(n)
                  ).pack(pady=(0, 6), padx=12)

_pal_hint = ctk.CTkLabel(_pal_outer, text="* Theme switches live instantly without restarting and is saved as your default.",
             font=("Segoe UI", 11, "italic"), text_color=COL_MUTED)
_pal_hint.pack(pady=(0, 10))
reg_widget(_pal_hint, "muted_labels")

make_divider(t8_scroll)
make_section_label(t8_scroll, "Supported Websites")
websites_frame = ctk.CTkFrame(t8_scroll, fg_color=COL_PANEL, corner_radius=8)
websites_frame.pack(fill="x", padx=20, pady=6)
reg_widget(websites_frame, "panels")

# ── Logo badge grid ──────────────────────────────────────────────
_sites_grid = ctk.CTkFrame(websites_frame, fg_color="transparent")
_sites_grid.pack(fill="x", padx=12, pady=(10, 4))
COLS = 5
for _si, (_sname, _sdomain, _scolor) in enumerate(SUPPORTED_SITES):
    _scol = _si % COLS
    _srow = _si // COLS
    _sites_grid.columnconfigure(_scol, weight=1)
    _badge = ctk.CTkFrame(_sites_grid, fg_color=COL_DARK, corner_radius=10)
    _badge.grid(row=_srow, column=_scol, padx=5, pady=5, sticky="ew")
    # Logo label — starts as emoji globe, replaced with real brand icon
    _logo_lbl = ctk.CTkLabel(
        _badge, text="🌐",
        font=("Segoe UI", 18), width=28, height=28,
        text_color=_scolor if _scolor != "#000000" else COL_MUTED)
    _logo_lbl.pack(side="left", padx=(10, 6), pady=10)
    ctk.CTkLabel(
        _badge, text=_sname,
        font=("Segoe UI", 11, "bold"),
        text_color=COL_TEXT, anchor="w"
    ).pack(side="left", padx=(0, 10), pady=10)
    # Load site logo
    _load_site_logo(_sdomain, _logo_lbl, _scolor)
ctk.CTkLabel(
    websites_frame,
    text="...and 1,000+ more sites supported via yt-dlp",
    font=("Segoe UI", 10), text_color=COL_MUTED
).pack(pady=(2, 10))

make_divider(t8_scroll)
make_section_label(t8_scroll, "Tab guide")
tab_guide_frame = ctk.CTkFrame(t8_scroll, fg_color=COL_PANEL, corner_radius=8)
tab_guide_frame.pack(fill="x", padx=20, pady=6)
reg_widget(tab_guide_frame, "panels")

TAB_DESCRIPTIONS = [
    ("Single Video",   "Download one video from any URL. Check size and preview thumbnail first."),
    ("Single Audio",   "Extract audio from one URL and save as MP3, FLAC, WAV, or M4A."),
    ("Batch Video",    "Download multiple videos at once — paste one URL per line."),
    ("Batch Audio",    "Extract audio from multiple URLs at once — paste one URL per line."),
    ("Playlist Video", "Fetch a full playlist, check/uncheck individual videos, then download."),
    ("Playlist Audio", "Fetch a full playlist and extract all (or selected) tracks as audio."),
    ("Queue",          "Manage background downloads. Pause, resume, or cancel jobs sequentially."),
    ("History",        "View and manage your recent download history (last 200 entries)."),
    ("Settings",       "Global options that apply to every tab: cookies, speed limit, connections, and more."),
]

for i, (tab_name, desc) in enumerate(TAB_DESCRIPTIONS):
    row = ctk.CTkFrame(tab_guide_frame, fg_color="transparent")
    row.pack(fill="x", padx=12, pady=(8 if i == 0 else 4, 4 if i < len(TAB_DESCRIPTIONS)-1 else 10))
    _tg_lbl = ctk.CTkLabel(row, text=f"{tab_name}:", font=("Segoe UI", 12, "bold"),
                 text_color=COL_MUTED, width=130, anchor="w")
    _tg_lbl.pack(side="left", padx=(0, 8))
    reg_widget(_tg_lbl, "muted_labels")
    _tg_desc = ctk.CTkLabel(row, text=desc, font=("Segoe UI", 11),
                 text_color=COL_MUTED, anchor="w", wraplength=540,
                 justify="left")
    _tg_desc.pack(side="left", fill="x", expand=True)
    reg_widget(_tg_desc, "muted_labels")

make_divider(t8_scroll)
make_section_label(t8_scroll, "Global download settings")
gset = ctk.CTkFrame(t8_scroll, fg_color=COL_PANEL, corner_radius=8)
gset.pack(fill="x", padx=20, pady=6)
reg_widget(gset, "panels")

gr1 = ctk.CTkFrame(gset, fg_color="transparent")
gr1.pack(fill="x", padx=12, pady=(10, 4))
ctk.CTkLabel(gr1, text="Cookies from:", font=LABEL_FONT).pack(side="left", padx=(0, 5))
global_cookie_var = ctk.StringVar(value="None")
ctk.CTkOptionMenu(gr1, variable=global_cookie_var, width=110,
                  values=COOKIE_BROWSERS).pack(side="left", padx=(0, 20))

ctk.CTkLabel(gr1, text="Max Downloads:", font=LABEL_FONT).pack(side="left", padx=(0, 5))
global_max_downloads_var = ctk.StringVar(value="1")
ctk.CTkOptionMenu(gr1, variable=global_max_downloads_var, width=70,
                  values=["1", "2", "3", "4", "5"]).pack(side="left", padx=(0, 20))
ctk.CTkLabel(gr1, text="Speed limit:", font=LABEL_FONT).pack(side="left", padx=(0, 5))
global_ratelimit_entry = ctk.CTkEntry(gr1, width=90, font=ENTRY_FONT,
                                       placeholder_text="e.g. 5M")
global_ratelimit_entry.pack(side="left", padx=(0, 20))
ctk.CTkLabel(gr1, text="Retries:", font=LABEL_FONT).pack(side="left", padx=(0, 5))
global_retries_var = ctk.StringVar(value="3")
ctk.CTkOptionMenu(gr1, variable=global_retries_var, width=70,
                  values=[str(i) for i in range(1, 11)]).pack(side="left")

# ── Cookies .txt file selector (bypasses Windows Chrome/Edge DPAPI lock) ──
gr1b = ctk.CTkFrame(gset, fg_color="transparent")
gr1b.pack(fill="x", padx=12, pady=(2, 4))
ctk.CTkLabel(gr1b, text="Cookies File:", font=LABEL_FONT).pack(side="left", padx=(0, 5))
global_cookie_file_var = ctk.StringVar(value="")
cookie_file_entry = ctk.CTkEntry(gr1b, textvariable=global_cookie_file_var, font=ENTRY_FONT, placeholder_text="Select cookies.txt file (optional)")
cookie_file_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))

def _browse_cookie_file():
    f = ctk.filedialog.askopenfilename(
        title="Select cookies.txt file",
        filetypes=[("Text files", "*.txt"), ("All files", "*.*")])
    if f:
        global_cookie_file_var.set(f)

def _paste_cookie_clipboard():
    try:
        text = app.clipboard_get().strip()
        if not text:
            messagebox.showwarning("Clipboard Empty", "Clipboard does not contain any cookie text.")
            return
        target_path = os.path.join(DATA_DIR, "cookies.txt")
        with open(target_path, "w", encoding="utf-8") as f:
            f.write(text)
        global_cookie_file_var.set(target_path)
        save_settings()
        messagebox.showinfo("Cookies Saved", "✔ Cookies saved successfully! Instagram and restricted downloads are now enabled.")
    except Exception as e:
        messagebox.showerror("Error", f"Failed to save cookies: {e}")

def _clear_cookie_file():
    global_cookie_file_var.set("")

_btn_bcook = ctk.CTkButton(gr1b, text="Browse", width=65, font=BTN_SUB, fg_color=COL_CHECK, hover_color=COL_CHECKH, text_color=COL_TEXT, command=_browse_cookie_file)
_btn_bcook.pack(side="left", padx=(0, 4))
reg_widget(_btn_bcook, "check_btns")

ctk.CTkButton(gr1b, text="📋 Paste", width=65, font=BTN_SUB, fg_color="#0F766E", hover_color="#115E59", text_color="#FFFFFF", command=_paste_cookie_clipboard).pack(side="left", padx=(0, 4))
ctk.CTkButton(gr1b, text="✕", width=28, font=("Segoe UI", 12, "bold"), fg_color="#7F1D1D", hover_color="#450A0A", text_color="#FFFFFF", command=_clear_cookie_file).pack(side="left", padx=(0, 10))
_lbl_cook_hint = ctk.CTkLabel(gr1b, text="💡 Export via 'Get cookies.txt' extension to bypass Windows Chrome DPAPI lock", font=("Segoe UI", 10), text_color=COL_MUTED)
_lbl_cook_hint.pack(side="left")
reg_widget(_lbl_cook_hint, "muted_labels")

gr2 = ctk.CTkFrame(gset, fg_color="transparent")
gr2.pack(fill="x", padx=12, pady=(4, 4))
ctk.CTkLabel(gr2, text="Connections:", font=LABEL_FONT).pack(side="left", padx=(0, 5))
global_concurrent_var = ctk.StringVar(value="4")
ctk.CTkOptionMenu(gr2, variable=global_concurrent_var, width=70,
                  values=[str(i) for i in range(1, 9)]).pack(side="left", padx=(0, 20))
_lbl_con_hint = ctk.CTkLabel(gr2, text="(parallel fragment downloads — higher = faster for DASH/HLS)",
             font=("Segoe UI", 10), text_color=COL_MUTED)
_lbl_con_hint.pack(side="left")
reg_widget(_lbl_con_hint, "muted_labels")

gr2b = ctk.CTkFrame(gset, fg_color="transparent")
gr2b.pack(fill="x", padx=12, pady=(0, 4))
ctk.CTkLabel(gr2b, text="Proxy:", font=LABEL_FONT).pack(side="left", padx=(0, 5))
global_proxy_entry = ctk.CTkEntry(gr2b, width=220, font=ENTRY_FONT,
                                   placeholder_text="e.g. socks5://127.0.0.1:1080")
global_proxy_entry.pack(side="left", padx=(0, 14))
_lbl_prox_hint = ctk.CTkLabel(gr2b, text="HTTP or SOCKS5 — leave blank for direct",
             font=("Segoe UI", 10), text_color=COL_MUTED)
_lbl_prox_hint.pack(side="left")
reg_widget(_lbl_prox_hint, "muted_labels")

gr3 = ctk.CTkFrame(gset, fg_color="transparent")
gr3.pack(fill="x", padx=12, pady=(0, 6))
global_archive_var = ctk.BooleanVar(value=False)
ctk.CTkCheckBox(gr3, text="Skip already-downloaded  (maintains an archive file)",
                variable=global_archive_var, font=("Segoe UI", 12)).pack(side="left")

# ── Row 4: Subtitle mode & Notifications ──
gr4 = ctk.CTkFrame(gset, fg_color="transparent")
gr4.pack(fill="x", padx=12, pady=(0, 10))
ctk.CTkLabel(gr4, text="Subtitle Mode:", font=LABEL_FONT).pack(side="left", padx=(0, 5))
global_sub_mode_var = ctk.StringVar(value="Embed in Video")
ctk.CTkOptionMenu(gr4, variable=global_sub_mode_var, width=150,
                  values=SUBTITLE_MODES).pack(side="left", padx=(0, 20))

global_notify_toast_var = ctk.BooleanVar(value=True)
ctk.CTkCheckBox(gr4, text="Desktop Notifications", variable=global_notify_toast_var,
                font=("Segoe UI", 12)).pack(side="left", padx=(0, 16))

global_notify_sound_var = ctk.BooleanVar(value=True)
ctk.CTkCheckBox(gr4, text="Completion Sound", variable=global_notify_sound_var,
                font=("Segoe UI", 12)).pack(side="left")

make_divider(t8_scroll)
make_section_label(t8_scroll, "Advanced Integrations")
adv_set = ctk.CTkFrame(t8_scroll, fg_color=COL_PANEL, corner_radius=14)
adv_set.pack(fill="x", padx=20, pady=6)
reg_widget(adv_set, "panels")

global_sponsorblock_var = ctk.BooleanVar(value=False)
global_metadata_var = ctk.BooleanVar(value=True)

ar1 = ctk.CTkFrame(adv_set, fg_color="transparent")
ar1.pack(fill="x", padx=12, pady=(10, 4))
ctk.CTkCheckBox(ar1, text="SponsorBlock: Automatically remove sponsor segments from YouTube",
                variable=global_sponsorblock_var, font=("Segoe UI", 12)).pack(side="left")

ar2 = ctk.CTkFrame(adv_set, fg_color="transparent")
ar2.pack(fill="x", padx=12, pady=(4, 10))
ctk.CTkCheckBox(ar2, text="Embed Metadata: Embed chapters, thumbnails, and descriptions",
                variable=global_metadata_var, font=("Segoe UI", 12)).pack(side="left")

make_divider(t8_scroll)
make_section_label(t8_scroll, "Folders")
frow = ctk.CTkFrame(t8_scroll, fg_color="transparent")
frow.pack(padx=20, pady=4)
ctk.CTkButton(frow, text="📂  Open Video folder", width=200, height=38, font=BTN_SUB,
              command=lambda: open_folder(VID_DIR)).pack(side="left", padx=(0, 10))
ctk.CTkButton(frow, text="📂  Open Audio folder", width=200, height=38, font=BTN_SUB,
              command=lambda: open_folder(AUD_DIR)).pack(side="left")

make_divider(t8_scroll)
make_section_label(t8_scroll, "Keyboard shortcuts & gestures")

sc_card = ctk.CTkFrame(t8_scroll, fg_color=COL_PANEL, corner_radius=10)
sc_card.pack(fill="x", padx=20, pady=(4, 10))

SHORTCUTS = [
    ("Ctrl + V", "Universal Paste", "Paste video/audio URL reliably on any keyboard layout (Arabic, French, etc.)", "📋"),
    ("Ctrl + S", "Instant Download", "Start immediate download from any single URL entry field", "⬇"),
    ("Escape", "Emergency Stop", "Abort and cancel all active downloads cleanly", "⏹"),
    ("Drag & Drop", "Direct Drop Import", "Drop .txt link lists or URLs directly onto the window", "🎯"),
    ("Enter", "Quick Check", "Analyze link size, duration, and thumbnail preview", "🔍"),
    ("🧹 Clean", "Batch Deduplicator", "Remove duplicates, normalize URLs, and clean blank lines", "🧹"),
]

for key_combo, title_text, desc_text, icon in SHORTCUTS:
    sc_row = ctk.CTkFrame(sc_card, fg_color="transparent")
    sc_row.pack(fill="x", padx=14, pady=5)
    
    k_badge = ctk.CTkFrame(sc_row, fg_color=COL_DARK, corner_radius=6, height=28)
    k_badge.pack(side="left", padx=(0, 12))
    k_badge.pack_propagate(False)
    ctk.CTkLabel(k_badge, text=f" {key_combo} ", font=("Consolas", 11, "bold"), text_color=COL_ACCENT).pack(padx=8, pady=3)
    
    ctk.CTkLabel(sc_row, text=f"{icon}  {title_text}", font=("Segoe UI", 11, "bold"), text_color=COL_TEXT).pack(side="left", padx=(0, 8))
    ctk.CTkLabel(sc_row, text=f"—  {desc_text}", font=("Segoe UI", 11), text_color=COL_MUTED).pack(side="left", fill="x", expand=True, anchor="w")

app.bind_all("<Escape>", lambda e: trigger_stop())

make_divider(t8_scroll)
make_section_label(t8_scroll, "Maintenance")
btn_update_cli = ctk.CTkButton(
    t8_scroll, text="⟳  Update yt-dlp", width=200, height=38, font=BTN_SUB,
    fg_color="#1D4ED8", hover_color="#1E3A8A", command=act_update_cli)
btn_update_cli.pack(pady=(6, 4))
MANAGED_BUTTONS.append(btn_update_cli)

# ==========================================
#  STARTUP & DRAG-AND-DROP
# ==========================================
_install_paste_fix()
refresh_history_tab()
app.after(500, update_queue_ui_periodic)

# ── Drag and Drop Handler ──────────────────────────────────────────
def _on_window_drop(files):
    if not files: return
    try:
        current_tab = tabview.get()
        first_item = files[0]
        decoded = first_item.decode('utf-8', errors='ignore') if isinstance(first_item, bytes) else str(first_item)
        decoded = decoded.strip()
        
        # If a .txt file is dropped
        if decoded.lower().endswith(".txt") and os.path.isfile(decoded):
            with open(decoded, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read().strip()
            if current_tab == "Batch Video":
                bvid_text.configure(state="normal")
                bvid_text.delete("1.0", "end")
                bvid_text.insert("1.0", content)
                act_bvid_check()
            elif current_tab == "Batch Audio":
                baud_text.configure(state="normal")
                baud_text.delete("1.0", "end")
                baud_text.insert("1.0", content)
                act_baud_check()
            elif current_tab in ["Single Video", "Single Audio"]:
                urls = [l.strip() for l in content.splitlines() if l.strip()]
                if urls:
                    target_entry = vid_entry if current_tab == "Single Video" else aud_entry
                    target_entry.delete(0, "end")
                    target_entry.insert(0, urls[0])
                    if current_tab == "Single Video": act_svid_check()
                    else: act_saud_check()
            else:
                tabview.set("Batch Video")
                bvid_text.configure(state="normal")
                bvid_text.delete("1.0", "end")
                bvid_text.insert("1.0", content)
                act_bvid_check()
        else:
            # Dropped direct URL string or media file path
            if current_tab == "Single Video":
                vid_entry.delete(0, "end")
                vid_entry.insert(0, decoded)
                act_svid_check()
            elif current_tab == "Single Audio":
                aud_entry.delete(0, "end")
                aud_entry.insert(0, decoded)
                act_saud_check()
            elif current_tab == "Batch Video":
                bvid_text.configure(state="normal")
                bvid_text.insert("end", ("\n" if bvid_text.get("1.0", "end").strip() else "") + decoded)
                act_bvid_check()
            elif current_tab == "Batch Audio":
                baud_text.configure(state="normal")
                baud_text.insert("end", ("\n" if baud_text.get("1.0", "end").strip() else "") + decoded)
                act_baud_check()
            elif current_tab == "Playlist Video":
                pvid_entry.delete(0, "end")
                pvid_entry.insert(0, decoded)
                act_pvid_check()
            elif current_tab == "Playlist Audio":
                paud_entry.delete(0, "end")
                paud_entry.insert(0, decoded)
                act_paud_check()
    except Exception:
        pass

if WINDND_AVAILABLE:
    try:
        windnd.hook_dropfiles(app, func=_on_window_drop)
    except Exception:
        pass

# ── Load persisted settings and wire auto-save ───────────────────────
_saved = load_settings()
if _saved:
    if "cookie_browser" in _saved:  global_cookie_var.set(_saved["cookie_browser"])
    if "cookie_file" in _saved:     global_cookie_file_var.set(_saved["cookie_file"])
    if "max_downloads"  in _saved:  global_max_downloads_var.set(_saved["max_downloads"])
    if "retries"        in _saved:  global_retries_var.set(_saved["retries"])
    if "concurrent"     in _saved:  global_concurrent_var.set(_saved["concurrent"])
    if "archive"        in _saved:  global_archive_var.set(_saved["archive"])
    if "sponsorblock"   in _saved:  global_sponsorblock_var.set(_saved["sponsorblock"])
    if "embed_metadata" in _saved:  global_metadata_var.set(_saved["embed_metadata"])
    if "subtitle_mode"  in _saved:  global_sub_mode_var.set(_saved["subtitle_mode"])
    if "notify_toast"   in _saved:  global_notify_toast_var.set(_saved["notify_toast"])
    if "notify_sound"   in _saved:  global_notify_sound_var.set(_saved["notify_sound"])
    if _saved.get("ratelimit"):
        global_ratelimit_entry.delete(0, "end")
        global_ratelimit_entry.insert(0, _saved["ratelimit"])
    if _saved.get("proxy"):
        global_proxy_entry.delete(0, "end")
        global_proxy_entry.insert(0, _saved["proxy"])


def _autosave(*_):
    app.after(600, save_settings)
for _sv in [global_cookie_var, global_cookie_file_var, global_max_downloads_var, global_retries_var,
            global_concurrent_var, global_archive_var,
            global_sponsorblock_var, global_metadata_var,
            global_sub_mode_var, global_notify_toast_var, global_notify_sound_var]:
    _sv.trace_add("write", _autosave)
global_ratelimit_entry.bind("<FocusOut>", _autosave)
global_proxy_entry.bind("<FocusOut>", _autosave)

def on_app_close():
    try:
        cancel_event.set()
        global_queue.queue_cancel.set()
        for jid, ev in list(global_queue.cancel_events.items()):
            try: ev.set()
            except Exception: pass
        save_queue()
        save_settings()
        if '_thumb_pool' in globals():
            _thumb_pool.shutdown(wait=False, cancel_futures=True)
    except Exception:
        pass
    finally:
        app.destroy()

app.protocol("WM_DELETE_WINDOW", on_app_close)

load_queue()
app.mainloop()
