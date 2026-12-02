import os
import re
import sys
import shutil

APP_VERSION = "2.2"
APP_AUTHOR  = "Hedra Aleshaa"

def get_ffmpeg_path():
    bin_name = "ffmpeg.exe"
    if hasattr(sys, '_MEIPASS') and os.path.isfile(os.path.join(sys._MEIPASS, bin_name)):
        return sys._MEIPASS

    candidates = []
    if getattr(sys, 'frozen', False):
        exe_d = os.path.dirname(os.path.abspath(sys.executable))
        candidates.extend([exe_d, os.path.dirname(exe_d)])
    if '__file__' in globals():
        file_d = os.path.dirname(os.path.abspath(__file__))
        candidates.extend([file_d, os.path.dirname(file_d)])
    candidates.append(os.getcwd())
    candidates.extend([
        r"C:\ffmpeg\bin",
        r"C:\ffmpeg",
        r"C:\Program Files\ffmpeg\bin",
        r"C:\Program Files\ffmpeg",
    ])

    for d in candidates:
        if d and os.path.isdir(d):
            if os.path.isfile(os.path.join(d, bin_name)):
                return os.path.abspath(d)

    which_p = shutil.which("ffmpeg")
    if which_p:
        return os.path.dirname(os.path.abspath(which_p))

    return candidates[0] if candidates else os.getcwd()

FFMPEG_DIR = get_ffmpeg_path()
if FFMPEG_DIR and os.path.isdir(FFMPEG_DIR):
    if FFMPEG_DIR not in os.environ.get("PATH", ""):
        os.environ["PATH"] = FFMPEG_DIR + os.pathsep + os.environ.get("PATH", "")

BASE_DIR      = os.path.join(os.path.expanduser("~"), "Downloads", "YT Downloader")
VID_DIR       = os.path.join(BASE_DIR, "Video")
AUD_DIR       = os.path.join(BASE_DIR, "Audio")
DATA_DIR      = os.path.join(os.path.expanduser("~"), ".hedra_downloader")
HISTORY_FILE  = os.path.join(DATA_DIR, "history.json")
ARCHIVE_FILE  = os.path.join(DATA_DIR, "downloaded_archive.txt")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
QUEUE_FILE    = os.path.join(DATA_DIR, "queue.json")
THUMBS_DIR    = os.path.join(DATA_DIR, "thumbs")
ICONS_DIR     = os.path.join(DATA_DIR, "site_icons")

for _d in (VID_DIR, AUD_DIR, DATA_DIR, THUMBS_DIR, ICONS_DIR):
    os.makedirs(_d, exist_ok=True)

_LOCAL_APP = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
YTDLP_BIN_DIR     = os.path.join(_LOCAL_APP, "HedraDownloader", "bin")
YTDLP_BIN_NAME    = "yt-dlp.exe"
YTDLP_RELEASE_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe"
YTDLP_BIN_PATH    = os.path.join(YTDLP_BIN_DIR, YTDLP_BIN_NAME)

try:
    old_hist = os.path.join(BASE_DIR, "history.json")
    if os.path.exists(old_hist) and not os.path.exists(HISTORY_FILE):
        shutil.move(old_hist, HISTORY_FILE)
    old_arch = os.path.join(BASE_DIR, "downloaded_archive.txt")
    if os.path.exists(old_arch) and not os.path.exists(ARCHIVE_FILE):
        shutil.move(old_arch, ARCHIVE_FILE)
except Exception:
    pass

# ==========================================
#  QUALITY, FORMAT & SUBTITLE MAPS
# ==========================================
QUALITY_HEIGHT_MAP = {
    "Max 8K (4320p)": 4320,
    "Max 4K (2160p)": 2160,
    "Max 1440p":      1440,
    "Max 1080p":      1080,
    "Max 720p":       720,
    "Max 480p":       480,
    "Max 360p":       360,
}

def build_video_format_selector(q_name):
    target_res = QUALITY_HEIGHT_MAP.get(q_name)
    if not target_res or q_name == "Best Available":
        return "bestvideo+bestaudio/best"
    long_res = int(target_res * 16 / 9) + 80
    return (
        f"bestvideo[height<={target_res}][width<={long_res}]+bestaudio/"
        f"bestvideo[width<={target_res}][height<={long_res}]+bestaudio/"
        f"best[height<={target_res}][width<={long_res}]/"
        f"best[width<={target_res}][height<={long_res}]/"
        f"bestvideo[height<={target_res}]+bestaudio/"
        f"bestvideo[width<={target_res}]+bestaudio/"
        f"best[height<={target_res}]/best[width<={target_res}]/"
        f"sd/best"
    )

VIDEO_QUALITY_MAP = {
    "Best Available": "bestvideo+bestaudio/best",
    "Max 8K (4320p)": build_video_format_selector("Max 8K (4320p)"),
    "Max 4K (2160p)": build_video_format_selector("Max 4K (2160p)"),
    "Max 1440p":      build_video_format_selector("Max 1440p"),
    "Max 1080p":      build_video_format_selector("Max 1080p"),
    "Max 720p":       build_video_format_selector("Max 720p"),
    "Max 480p":       build_video_format_selector("Max 480p"),
    "Max 360p":       build_video_format_selector("Max 360p"),
}

AUDIO_BITRATE_MAP = {
    "Best — Highest bitrate": 256,
    "High — ~192 kbps":       192,
    "Medium — ~128 kbps":     128,
    "Low — Smallest file":     64,
}

AUDIO_QUALITY_MAP = {
    "Best — Highest bitrate": "0",
    "High — ~192 kbps":       "2",
    "Medium — ~128 kbps":     "5",
    "Low — Smallest file":    "9",
}

SUBTITLE_LANG_MAP = {
    "English":                 ["en", "en-US", "en-GB"],
    "Arabic (العربية)":        ["ar"],
    "Spanish (Español)":       ["es"],
    "French (Français)":       ["fr"],
    "German (Deutsch)":        ["de"],
    "Japanese (日本語)":        ["ja"],
    "Chinese (中文)":          ["zh", "zh-Hans", "zh-Hant"],
    "Portuguese (Português)":  ["pt", "pt-BR"],
    "Russian (Русский)":       ["ru"],
    "Korean (한국어)":          ["ko"],
    "Italian (Italiano)":      ["it"],
    "Turkish (Türkçe)":        ["tr"],
    "Hindi (हिन्दी)":           ["hi"],
    "All Available Languages": ["all"],
}

SUBTITLE_MODES = [
    "Embed in Video",
    "Separate .srt file",
    "Separate .vtt file",
    "Embed + .srt file",
]

COOKIE_BROWSERS = ["None", "chrome", "firefox", "edge", "brave"]

SUPPORTED_SITES = [
    ("YouTube",     "youtube.com",     "#FF0000"),
    ("Facebook",    "facebook.com",    "#1877F2"),
    ("Twitter / X", "x.com",           "#000000"),
    ("Instagram",   "instagram.com",   "#E1306C"),
    ("TikTok",      "tiktok.com",      "#010101"),
    ("Twitch",      "twitch.tv",       "#9146FF"),
    ("Reddit",      "reddit.com",      "#FF4500"),
    ("Vimeo",       "vimeo.com",       "#1AB7EA"),
    ("SoundCloud",  "soundcloud.com",  "#FF5500"),
    ("Dailymotion", "dailymotion.com", "#0066DC"),
]

TAB_NAMES = [
    "Single Video", "Single Audio",
    "Batch Video",  "Batch Audio",
    "Playlist Video", "Playlist Audio",
    "Queue", "History", "Settings",
]

# ==========================================
#  COLOR PALETTES
# ==========================================
PALETTES = {
    "Default": {
        "appearance":  "dark",
        "COL_CHECK":   "#1E293B",
        "COL_CHECKH":  "#0F172A",
        "COL_DL":      "#2563EB",
        "COL_DLH":     "#1D4ED8",
        "COL_DARK":    "#0B0F19",
        "COL_PANEL":   "#151B2B",
        "COL_TEXT":    "#E2E8F0",
        "COL_MUTED":   "#94A3B8",
        "COL_ACCENT":  "#38BDF8",
        "COL_SUCCESS": "#34D399",
        "COL_WARN":    "#FBBF24",
        "COL_ERR":     "#F87171",
        "COL_FOOTER":  "#020617",
    },
    "Pure Dark": {
        "appearance":  "dark",
        "COL_CHECK":   "#18181B",
        "COL_CHECKH":  "#09090B",
        "COL_DL":      "#7C3AED",
        "COL_DLH":     "#6D28D9",
        "COL_DARK":    "#000000",
        "COL_PANEL":   "#0D0D0D",
        "COL_TEXT":    "#FFFFFF",
        "COL_MUTED":   "#9CA3AF",
        "COL_ACCENT":  "#A78BFA",
        "COL_SUCCESS": "#34D399",
        "COL_WARN":    "#FBBF24",
        "COL_ERR":     "#F87171",
        "COL_FOOTER":  "#000000",
    },
}

# ==========================================
#  FORMATTING & PARSING HELPERS
# ==========================================
def format_duration(seconds):
    if seconds is None:
        return "00:00"
    try:
        s = int(round(float(seconds)))
    except (ValueError, TypeError):
        return "00:00"
    if s < 0:
        s = 0
    h = s // 3600
    m = (s % 3600) // 60
    sec = s % 60
    if h > 0:
        return f"{h:02d}:{m:02d}:{sec:02d}"
    return f"{m:02d}:{sec:02d}"

def format_seconds_to_time(seconds):
    """Convert float/int seconds into clean mm:ss or hh:mm:ss string."""
    if seconds is None or seconds < 0:
        return "00:00"
    sec = int(round(seconds))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"

def format_size(bytes_size):
    if not bytes_size:
        return "Unknown"
    size = float(bytes_size)
    for unit in ['B', 'KB', 'MB', 'GB']:
        if size < 1024.0:
            return f"{size:.2f} {unit}"
        size /= 1024.0
    return f"{size:.2f} TB"

def parse_timestamp(text):
    """Convert hh:mm:ss, mm:ss, raw seconds, or '1m 30s' string to float seconds."""
    if text is None:
        return None
    text = str(text).strip().lower()
    if not text:
        return None
    if text in ("0", "00:00", "00:00:00", "0.0"):
        return 0.0

    if re.search(r'[hms]', text):
        total = 0.0
        h = re.search(r'(\d+)\s*h', text)
        m = re.search(r'(\d+)\s*m', text)
        s = re.search(r'(\d+(?:\.\d+)?)\s*s', text)
        if h: total += int(h.group(1)) * 3600
        if m: total += int(m.group(1)) * 60
        if s: total += float(s.group(1))
        return total

    parts = text.split(":")
    try:
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
        elif len(parts) == 2:
            return int(parts[0]) * 60 + float(parts[1])
        return float(text)
    except (ValueError, IndexError):
        return None

def parse_rate_limit(text):
    text = text.strip().upper()
    if not text:
        return None
    try:
        if text.endswith('M'):
            return int(float(text[:-1]) * 1024 * 1024)
        if text.endswith('K'):
            return int(float(text[:-1]) * 1024)
        return int(text)
    except ValueError:
        return None
