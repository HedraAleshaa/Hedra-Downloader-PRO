import os
import re
import sys
import json
import time
import shutil
import subprocess
import threading
import urllib.request

from config import (
    APP_VERSION, FFMPEG_DIR, QUALITY_HEIGHT_MAP,
    YTDLP_BIN_DIR, YTDLP_BIN_NAME, YTDLP_BIN_PATH, YTDLP_RELEASE_URL,
)

# ==========================================
#  STANDALONE yt-dlp BINARY MANAGER
# ==========================================
_ytdlp_setup_lock = threading.Lock()
_ACTIVE_YTDLP_PROCS = set()
_ACTIVE_PROCS_LOCK = threading.Lock()

def _find_bundled_ytdlp():
    """Locate a valid standalone yt-dlp binary bundled with the app (> 1 MB)."""
    candidates = []
    if hasattr(sys, '_MEIPASS'):
        candidates.append(os.path.join(sys._MEIPASS, YTDLP_BIN_NAME))
    if getattr(sys, 'frozen', False):
        exe_d = os.path.dirname(os.path.abspath(sys.executable))
        candidates.extend([os.path.join(exe_d, YTDLP_BIN_NAME), os.path.join(os.path.dirname(exe_d), YTDLP_BIN_NAME)])
    if '__file__' in globals():
        file_d = os.path.dirname(os.path.abspath(__file__))
        candidates.extend([os.path.join(file_d, YTDLP_BIN_NAME), os.path.join(os.path.dirname(file_d), YTDLP_BIN_NAME)])
    candidates.append(os.path.join(os.getcwd(), YTDLP_BIN_NAME))

    for cand in candidates:
        try:
            if cand and os.path.isfile(cand) and os.path.getsize(cand) > 1_000_000:
                return cand
        except Exception:
            pass
    return None

def download_ytdlp_release(dest_path=YTDLP_BIN_PATH, timeout=60):
    """Download the latest standalone yt-dlp binary from GitHub releases atomically."""
    os.makedirs(os.path.dirname(dest_path), exist_ok=True)
    tmp_path = dest_path + ".tmp"
    req = urllib.request.Request(
        YTDLP_RELEASE_URL,
        headers={"User-Agent": f"HedraDownloaderPRO/{APP_VERSION}"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(tmp_path, "wb") as out:
        shutil.copyfileobj(resp, out)
    if not os.path.isfile(tmp_path) or os.path.getsize(tmp_path) < 1_000_000:
        try: os.remove(tmp_path)
        except Exception: pass
        raise RuntimeError("Downloaded yt-dlp binary is incomplete or invalid.")
    os.replace(tmp_path, dest_path)
    return dest_path

def ensure_ytdlp_binary():
    """Ensure standalone yt-dlp.exe exists in persistent user bin dir; extract or download if missing."""
    with _ytdlp_setup_lock:
        try:
            if os.path.isfile(YTDLP_BIN_PATH) and os.path.getsize(YTDLP_BIN_PATH) > 1_000_000:
                return YTDLP_BIN_PATH
        except Exception:
            pass

        os.makedirs(YTDLP_BIN_DIR, exist_ok=True)
        bundled = _find_bundled_ytdlp()
        if bundled:
            tmp_path = YTDLP_BIN_PATH + ".tmp"
            try:
                shutil.copy2(bundled, tmp_path)
                os.replace(tmp_path, YTDLP_BIN_PATH)
                return YTDLP_BIN_PATH
            except Exception:
                try: os.remove(tmp_path)
                except Exception: pass

        return download_ytdlp_release(YTDLP_BIN_PATH, timeout=60)

def _terminate_proc_tree(proc):
    """Forcefully terminate a subprocess and any child processes."""
    if not proc:
        return
    try:
        if proc.poll() is None:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True, creationflags=0x08000000
            )
    except Exception:
        try: proc.kill()
        except Exception: pass

def kill_active_job_children():
    """Instantly terminate any active yt-dlp, ffmpeg, ffprobe, or external downloader child processes."""
    with _ACTIVE_PROCS_LOCK:
        procs = list(_ACTIVE_YTDLP_PROCS)
    for p in procs:
        _terminate_proc_tree(p)
    try:
        import psutil
        cur = psutil.Process()
        for child in cur.children(recursive=True):
            try:
                cname = child.name().lower()
                if any(x in cname for x in ["yt-dlp", "ffmpeg", "ffprobe"]):
                    child.kill()
            except Exception:
                pass
    except Exception:
        pass

def build_ytdlp_cmd(opts, url=None, extra_args=None):
    """Translate an internal yt-dlp options dictionary into standalone yt-dlp.exe CLI arguments."""
    bin_path = ensure_ytdlp_binary()
    cmd = [bin_path]

    if opts.get('noplaylist', True):
        cmd.append('--no-playlist')
    else:
        cmd.append('--yes-playlist')

    if opts.get('extract_flat'):
        cmd.append('--flat-playlist')

    if opts.get('format'):
        cmd.extend(['-f', str(opts['format'])])

    if opts.get('format_sort'):
        sort = opts['format_sort']
        cmd.extend(['-S', ','.join(sort) if isinstance(sort, (list, tuple)) else str(sort)])

    ffmpeg_loc = opts.get('ffmpeg_location') or FFMPEG_DIR
    if ffmpeg_loc and os.path.exists(ffmpeg_loc):
        cmd.extend(['--ffmpeg-location', str(ffmpeg_loc)])

    if opts.get('windowsfilenames'):
        cmd.append('--windows-filenames')
    if opts.get('nocolor'):
        cmd.append('--no-color')
    if opts.get('ignoreerrors'):
        cmd.append('--ignore-errors')

    if opts.get('playlist_items'):
        cmd.extend(['--playlist-items', str(opts['playlist_items'])])
    if opts.get('outtmpl'):
        cmd.extend(['-o', str(opts['outtmpl'])])

    if opts.get('cookiefile'):
        cmd.extend(['--cookies', str(opts['cookiefile'])])
    elif opts.get('cookiesfrombrowser'):
        browsers = opts['cookiesfrombrowser']
        b_name = browsers[0] if isinstance(browsers, (list, tuple)) and browsers else str(browsers)
        if b_name and b_name != "None":
            cmd.extend(['--cookies-from-browser', str(b_name)])

    if opts.get('ratelimit'):
        cmd.extend(['--limit-rate', str(opts['ratelimit'])])
    if opts.get('retries') is not None:
        cmd.extend(['--retries', str(opts['retries'])])
    if opts.get('concurrent_fragment_downloads'):
        cmd.extend(['-N', str(opts['concurrent_fragment_downloads'])])
    if opts.get('download_archive'):
        cmd.extend(['--download-archive', str(opts['download_archive'])])
    if opts.get('proxy'):
        cmd.extend(['--proxy', str(opts['proxy'])])

    if opts.get('download_sections'):
        cmd.extend(['--download-sections', str(opts['download_sections'])])
    if opts.get('force_keyframes_at_cuts'):
        cmd.append('--force-keyframes-at-cuts')

    if opts.get('writesubtitles'):
        cmd.append('--write-subs')
    if opts.get('writeautomaticsub'):
        cmd.append('--write-auto-subs')
    if opts.get('subtitleslangs'):
        langs = opts['subtitleslangs']
        cmd.extend(['--sub-langs', ','.join(langs) if isinstance(langs, (list, tuple)) else str(langs)])
    if opts.get('subtitlesformat'):
        cmd.extend(['--sub-format', str(opts['subtitlesformat'])])

    if opts.get('merge_output_format'):
        cmd.extend(['--merge-output-format', str(opts['merge_output_format'])])
    if opts.get('writethumbnail'):
        cmd.append('--write-thumbnail')

    for pp in opts.get('postprocessors', []):
        key = pp.get('key')
        if key == 'FFmpegExtractAudio':
            cmd.append('-x')
            if pp.get('preferredcodec'):
                cmd.extend(['--audio-format', str(pp['preferredcodec'])])
            if pp.get('preferredquality') is not None:
                cmd.extend(['--audio-quality', str(pp['preferredquality'])])
        elif key == 'FFmpegSubtitlesConvertor':
            if pp.get('format'):
                cmd.extend(['--convert-subs', str(pp['format'])])
        elif key == 'FFmpegEmbedSubtitle':
            cmd.append('--embed-subs')
        elif key == 'SponsorBlock':
            cats = pp.get('categories') or ['sponsor', 'intro', 'outro']
            cmd.extend(['--sponsorblock-remove', ','.join(cats)])
        elif key == 'FFmpegMetadata':
            cmd.extend(['--embed-metadata', '--embed-chapters'])
        elif key == 'EmbedThumbnail':
            cmd.append('--embed-thumbnail')

    if extra_args:
        cmd.extend(extra_args)
    if url:
        cmd.append(url)
    return cmd

def run_ytdlp_json(opts, url, cancel_ev=None, global_cancel_ev=None):
    """Run standalone yt-dlp.exe --dump-single-json and return parsed metadata dict."""
    cmd = build_ytdlp_cmd(opts, url=url, extra_args=['--dump-single-json', '--no-warnings'])
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding='utf-8', errors='replace', creationflags=0x08000000
    )
    with _ACTIVE_PROCS_LOCK:
        _ACTIVE_YTDLP_PROCS.add(proc)
    try:
        while True:
            try:
                out, err = proc.communicate(timeout=0.15)
                break
            except subprocess.TimeoutExpired:
                if (cancel_ev and cancel_ev.is_set()) or (global_cancel_ev and global_cancel_ev.is_set()):
                    _terminate_proc_tree(proc)
                    try: proc.communicate(timeout=1)
                    except Exception: pass
                    raise ValueError("PROCESS_CANCELLED")
        if (cancel_ev and cancel_ev.is_set()) or (global_cancel_ev and global_cancel_ev.is_set()):
            raise ValueError("PROCESS_CANCELLED")
        if proc.returncode != 0:
            err_msg = (err or out or "yt-dlp failed").strip()
            raise RuntimeError(err_msg)
        for line in reversed(out.splitlines()):
            s = line.strip()
            if s.startswith('{') and s.endswith('}'):
                return json.loads(s)
        return json.loads(out)
    finally:
        with _ACTIVE_PROCS_LOCK:
            _ACTIVE_YTDLP_PROCS.discard(proc)

# ==========================================
#  URL & METADATA HELPERS
# ==========================================
def is_within_resolution(w, h, max_res):
    if not max_res or max_res >= 99999:
        return True
    if not w and not h:
        return True
    short_dim = min(w, h) if (w and h) else (h or w)
    long_dim = max(w, h) if (w and h) else (h or w)
    max_long = int(max_res * 16 / 9) + 80
    return (short_dim <= max_res and long_dim <= max_long)

def extract_size_from_info(info, is_audio=False, audio_bitrate=None, target_quality=None):
    if not info:
        return 0
    if 'entries' in info:
        total = 0
        for entry in info['entries']:
            if entry:
                total += extract_size_from_info(entry, is_audio, audio_bitrate, target_quality)
        return total

    duration = info.get('duration')
    target_res = QUALITY_HEIGHT_MAP.get(target_quality) if target_quality else None

    if is_audio and audio_bitrate and duration:
        return int((audio_bitrate * 1000 / 8) * duration)

    if not is_audio and (target_res is None or target_quality == "Best Available"):
        if 'requested_formats' in info:
            sz = sum(f.get('filesize', 0) or f.get('filesize_approx', 0) or 0
                     for f in info['requested_formats'])
            if sz > 0:
                return sz
        sz = info.get('filesize', 0) or info.get('filesize_approx', 0) or 0
        if sz > 0:
            return sz

    formats = info.get('formats', [])
    if formats:
        a_rate = audio_bitrate or 0
        for f in formats:
            if f.get('acodec') not in ('none', None):
                a_rate = max(a_rate, f.get('abr') or f.get('tbr') or 48)
        if not a_rate:
            a_rate = 128

        if is_audio:
            return int((a_rate * 1000 * duration) / 8) if duration else 0

        best_v = None
        best_combo = None
        for f in formats:
            v_ok = f.get('vcodec') not in ('none', None)
            a_ok = f.get('acodec') not in ('none', None)
            w = f.get('width') or 0
            h = f.get('height') or 0
            within = is_within_resolution(w, h, target_res)

            if within:
                if v_ok and a_ok:
                    tbr = f.get('tbr') or 0
                    if not best_combo or tbr > (best_combo.get('tbr') or 0):
                        best_combo = f
                elif v_ok:
                    vbr = f.get('vbr') or f.get('tbr') or 0
                    if not best_v or vbr > (best_v.get('vbr') or best_v.get('tbr') or 0):
                        best_v = f

        if best_combo and best_combo.get('tbr'):
            total_bitrate = best_combo.get('tbr')
        else:
            v_rate = (best_v.get('vbr') or best_v.get('tbr') or 0) if best_v else 0
            total_bitrate = v_rate + a_rate

        if duration and total_bitrate:
            return int((total_bitrate * 1000 * duration) / 8)

    return info.get('filesize', 0) or info.get('filesize_approx', 0) or 0

def normalize_media_url(url):
    """Normalize and clean various site URLs (TikTok, Twitter/X, Instagram, Facebook, Reddit, Pinterest, YouTube Music)."""
    if not url or not isinstance(url, str):
        return ""
    u = url.strip()

    u = re.sub(r'https?://(?:www\.)?(?:dd|kk|ee)?instagram(?:ez)?\.com', 'https://www.instagram.com', u, flags=re.IGNORECASE)
    u = re.sub(r'(https?://(?:www\.)?instagram\.com)/share/(?:video|reel|reels)/([^/?#&]+)/?', r'\1/reel/\2', u, flags=re.IGNORECASE)
    u = re.sub(r'(https?://(?:www\.)?instagram\.com)/share/p/([^/?#&]+)/?', r'\1/p/\2', u, flags=re.IGNORECASE)
    u = re.sub(r'(https?://(?:www\.)?instagram\.com)/share/tv/([^/?#&]+)/?', r'\1/tv/\2', u, flags=re.IGNORECASE)
    u = re.sub(r'(https?://(?:www\.)?instagram\.com)/share/([^/?#&]+)/?', r'\1/p/\2', u, flags=re.IGNORECASE)

    u = re.sub(r'https?://(?:www\.)?(?:vx|fx)?twitter\.com', 'https://twitter.com', u, flags=re.IGNORECASE)
    u = re.sub(r'https?://(?:www\.)?(?:fixupx|twittpr|x)\.com', 'https://twitter.com', u, flags=re.IGNORECASE)

    u = re.sub(r'https?://(?:www\.)?(?:vx-?tiktok|tiktxk|vxtik)\.com', 'https://www.tiktok.com', u, flags=re.IGNORECASE)
    u = re.sub(r'https?://m\.tiktok\.com/v/([^/?#&]+)/?', r'https://www.tiktok.com/@user/video/\1', u, flags=re.IGNORECASE)

    u = re.sub(r'https?://m\.facebook\.com', 'https://www.facebook.com', u, flags=re.IGNORECASE)
    u = re.sub(r'https?://(?:web|touch|mbasic)\.facebook\.com', 'https://www.facebook.com', u, flags=re.IGNORECASE)

    u = re.sub(r'https?://music\.youtube\.com/watch\?v=([^&#]+)', r'https://www.youtube.com/watch?v=\1', u, flags=re.IGNORECASE)
    u = re.sub(r'https?://(?:www\.)?redd\.it/([^/?#&]+)/?', r'https://www.reddit.com/comments/\1', u, flags=re.IGNORECASE)

    track_pattern = r'[?&](utm_[a-zA-Z_]+|igsh|ig_mid|ig_rid|mibextid|rdid|si|fbclid|gclid|feature|ref|ref_src|source|is_from_webapp|sender_device|_r|_t|share_item_id|s)=[^&#]*'
    while re.search(track_pattern, u, flags=re.IGNORECASE):
        u = re.sub(track_pattern, '', u, flags=re.IGNORECASE)
        u = re.sub(r'\?&+', '?', u)
        u = re.sub(r'[?&]$', '', u)

    return u

def detect_url_type(url):
    if not url:
        return "unknown"
    u = normalize_media_url(url).lower()
    if "list=" in u:
        return "playlist"
    if any(x in u for x in ["youtu.be/", "watch?v=", "youtube.com/shorts/", "tiktok.com/", "twitter.com/", "x.com/", "fb.watch/", "facebook.com/reel/", "facebook.com/watch", "facebook.com/share/", "facebook.com/story.php", "facebook.com/video.php", "vimeo.com/", "reddit.com/", "pin.it/"]):
        return "video"
    if any(x in u for x in ["instagram.com/p/", "instagram.com/reel/", "instagram.com/reels/", "instagram.com/tv/", "instagram.com/stories/"]):
        return "video"
    return "unknown"

def extract_better_metadata(info, default_title="Unknown"):
    title = info.get('title') or info.get('id')
    thumb = info.get('thumbnail')

    if not thumb and info.get('thumbnails'):
        thumb = info['thumbnails'][-1].get('url')

    if not title and 'entries' in info and info['entries']:
        first = info['entries'][0]
        if first:
            title = first.get('title') or first.get('id')
            if not thumb:
                thumb = first.get('thumbnail')
                if not thumb and first.get('thumbnails'):
                    thumb = first['thumbnails'][-1].get('url')

    return title or default_title, thumb
