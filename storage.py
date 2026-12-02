import os
import re
import sys
import json
import time
import subprocess

from config import (
    AUD_DIR, VID_DIR, FFMPEG_DIR, HISTORY_FILE, SETTINGS_FILE,
)

# ==========================================
#  DOWNLOAD HISTORY
# ==========================================
def load_history():
    try:
        if os.path.exists(HISTORY_FILE):
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return []

def save_history_entry(title, url, mode, size_str, quality="—", file_type="—",
                       file_path="", thumbnail="", segment="", duration=""):
    history = load_history()
    history.insert(0, {
        "time":      time.strftime("%Y-%m-%d %H:%M"),
        "title":     title,
        "url":       url,
        "mode":      mode,
        "size":      size_str,
        "quality":   quality,
        "file_type": file_type,
        "file_path": file_path or "",
        "thumbnail": thumbnail or "",
        "segment":   segment or "",
        "duration":  duration or "",
    })
    history = history[:200]
    try:
        with open(HISTORY_FILE, "w", encoding="utf-8") as f:
            json.dump(history, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

# ==========================================
#  PERSISTENT SETTINGS
# ==========================================
def load_settings():
    try:
        if os.path.exists(SETTINGS_FILE):
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {}

# ==========================================
#  WINDOWS LAUNCHERS & MEDIA INSPECTION
# ==========================================
def open_folder(path):
    if not path:
        return
    try:
        os.makedirs(path, exist_ok=True)
    except Exception:
        pass
    try:
        os.startfile(os.path.normpath(path))
    except Exception:
        pass

def open_file_direct(path):
    """Launch file directly in user's default Windows media player."""
    if not path or not os.path.exists(path):
        return False
    try:
        os.startfile(os.path.normpath(path))
        return True
    except Exception:
        return False

def show_in_explorer(path):
    """Select and highlight the file inside Windows Explorer without falling back to Documents."""
    if not path:
        return False
    path = os.path.normpath(path)
    if not os.path.exists(path):
        folder = os.path.dirname(path)
        if os.path.isdir(folder):
            open_folder(folder)
            return True
        return False
    try:
        subprocess.Popen(f'explorer /select,"{path}"')
        return True
    except Exception:
        try:
            open_folder(os.path.dirname(path))
            return True
        except Exception:
            return False

def get_media_duration_seconds(file_path):
    """Extract exact media duration in seconds via ffprobe safely."""
    if not file_path or not os.path.isfile(file_path):
        return None
    ffprobe_candidates = []
    if FFMPEG_DIR and os.path.isdir(FFMPEG_DIR):
        ffprobe_candidates.append(os.path.join(FFMPEG_DIR, "ffprobe.exe"))
    if hasattr(sys, '_MEIPASS'):
        ffprobe_candidates.append(os.path.join(sys._MEIPASS, "ffprobe.exe"))
    ffprobe_candidates.append("ffprobe")

    probe_bin = "ffprobe"
    for cand in ffprobe_candidates:
        if os.path.isfile(cand):
            probe_bin = cand
            break

    try:
        res = subprocess.run(
            [probe_bin, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", file_path],
            capture_output=True, text=True, timeout=3, creationflags=0x08000000
        )
        if res.returncode == 0 and res.stdout.strip():
            return float(res.stdout.strip())
    except Exception:
        pass
    return None

def find_downloaded_file(title, mode=""):
    """Fallback locator to find downloaded file in target folders if path was modified."""
    if not title or title in ("—", "Unknown"):
        return None
    search_dirs = [AUD_DIR if "Audio" in mode else VID_DIR, VID_DIR, AUD_DIR]
    clean_title = re.sub(r'[^\w\s-]', '', title).lower()
    for sdir in search_dirs:
        if not os.path.exists(sdir):
            continue
        for root, _, files in os.walk(sdir):
            for f in files:
                f_clean = re.sub(r'[^\w\s-]', '', f).lower()
                if clean_title and (clean_title in f_clean or f_clean.startswith(clean_title[:18])):
                    return os.path.join(root, f)
    return None
