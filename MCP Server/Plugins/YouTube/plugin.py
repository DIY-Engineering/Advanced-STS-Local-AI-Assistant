"""
YouTube Plugin
YouTube search, play in the browser, and background download (yt-dlp, ffmpeg, and Deno).
No API key needed. All three dependencies (yt-dlp, ffmpeg, Deno) are required.
"""

import os
import re
import json
import time
import shutil
import threading
import webbrowser
from urllib.parse import urlparse, parse_qs, quote_plus
import yt_dlp

# ====== YOUTUBE SEARCH CONFIG (yt-dlp) ======
MAX_RESULTS_DEFAULT       = 5
MAX_RESULTS_CAP           = 5      # === Keeps the prompt small for local models ===
MAX_QUERY_CHARS           = 200
YT_SEARCH_DEADLINE_SEC    = 8      # === Hard limit per search (the client's MCP request timeout is 10 s) ===
YT_SOCKET_TIMEOUT_SEC     = 6      # === Network timeout used inside yt-dlp ===
YT_ALLOWED_HOSTS          = ("youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be")
YT_SEARCH_PAGE_URL        = "https://www.youtube.com/results?search_query="

# ====== YOUTUBE DOWNLOAD CONFIG (yt-dlp + ffmpeg + Deno) ======
DOWNLOAD_DIR               = os.path.join(os.path.expanduser("~"), "Videos", "YouTube Downloads")
DOWNLOAD_FORMAT            = "bestvideo*+bestaudio/best"        # === Max resolution + max audio quality ===
DOWNLOAD_MERGE_FORMAT      = "mkv"                              # === Keeps VP9/AV1 + Opus without re-encoding (mp4 cannot hold them in all cases) ===
DOWNLOAD_FILENAME_TEMPLATE = "%(title).120B [%(id)s].%(ext)s"   # === Title cut at 120 bytes: keeps the full Windows path far below the 260-character limit ===
DOWNLOAD_ALLOW_PLAYLISTS   = False                              # === Single videos only: playlist/channel URLs are rejected ===
DOWNLOAD_MAX_CONCURRENT    = 1
DOWNLOAD_MIN_FREE_GB       = 5     # === Refuse to start if the target drive has less free space ===
DOWNLOAD_RETRIES           = 5
DOWNLOAD_KEEP_JOBS         = 20    # === Finished jobs kept in memory for youtube_download_status ===
DOWNLOAD_STARTED_MESSAGE   = "Video Download Started in Background"
FFMPEG_PATH                = ""    # === Folder or full path of ffmpeg; empty = auto-detect (PATH, then the imageio-ffmpeg package) ===
JS_RUNTIME_PATH            = ""    # === Full path of deno(.exe); empty = auto-detect from PATH ===

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _clean_ytdlp_message(message, limit=300):
    """Strip ANSI colors and the 'ERROR:' prefix from a yt-dlp message and shorten it."""
    message = _ANSI_RE.sub("", str(message)).strip()
    if message.startswith("ERROR:"):
        message = message[len("ERROR:"):].strip()
    return message[:limit]


class _SilentYtdlpLogger:
    """Swallows yt-dlp console output (results are reported through tool responses and the plugin log)."""
    def debug(self, msg): pass
    def info(self, msg): pass
    def warning(self, msg): pass
    def error(self, msg): pass


class _JobLogger:
    """yt-dlp logger of one download job: keeps the last warnings for youtube_download_status and the plugin log."""
    def __init__(self, plugin, job):
        self.plugin = plugin
        self.job = job

    def debug(self, msg): pass
    def info(self, msg): pass

    def warning(self, msg):
        msg = _clean_ytdlp_message(msg)
        with self.plugin._jobs_lock:
            if msg and msg not in self.job["warnings"] and len(self.job["warnings"]) < 5:
                self.job["warnings"].append(msg)
        self.plugin.log(f"⚠️ yt-dlp Warning: {msg}", "warning")

    def error(self, msg):
        self.plugin.log(f"❌ yt-dlp Error: {_clean_ytdlp_message(msg)}", "error")


class YouTubePlugin(BasePlugin):
    """YouTube - search, play in the browser, background download."""

    def __init__(self, plugin_dir, config_manager):
        super().__init__(plugin_dir, config_manager)

        # === Background YouTube downloads ===
        self._jobs        = {}
        self._jobs_lock   = threading.Lock()
        self._job_counter = 0

    # ============ LIFECYCLE ============

    def activate(self):
        self.log("Activating...")
        self._log_toolchain()
        self.log("Activated", "info")
        return True

    def deactivate(self):
        return True

    def _log_toolchain(self):
        """Log the status of all required dependencies (yt-dlp, ffmpeg, Deno)."""
        if yt_dlp is None:
            self.log("yt-dlp NOT installed (required dependency missing)", "error")
        else:
            self.log(f"yt-dlp {yt_dlp.version.__version__} available", "info")

        ffmpeg = self._resolve_ffmpeg()
        if ffmpeg:
            self.log(f"ffmpeg: {ffmpeg}", "info")
        else:
            self.log("ffmpeg NOT found (required dependency missing; set FFMPEG_PATH or install ffmpeg)", "error")

        runtime = self._resolve_js_runtime()
        if runtime:
            self.log(f"JS runtime (Deno): {runtime}", "info")
        else:
            self.log("Deno NOT found (required dependency missing; set JS_RUNTIME_PATH or install Deno)", "error")

    def _dependency_summary(self):
        """Return (text, color) for the compact GUI status label (all 3 dependencies required)."""
        missing = []
        if yt_dlp is None:
            missing.append("yt-dlp")
        if not self._resolve_ffmpeg():
            missing.append("ffmpeg")
        if not self._resolve_js_runtime():
            missing.append("Deno")

        if not missing:
            return "All dependencies present", "#00FF00"

        joined = ", ".join(missing)
        return f"Missing {joined} Dependency", "#FF6666"

    # ============ GUI METHODS ============

    def get_frame_size(self):
        """Standard 380x80 frame"""
        return (380, 80)

    def create_gui_frame(self, parent, x, y):
        """Create YouTube GUI frame: dependencies summary + button that opens the download folder"""
        from PyQt5.QtWidgets import QGroupBox, QLabel, QPushButton
        from PyQt5.QtGui import QPixmap
        from PyQt5.QtCore import Qt

        GROUP_STYLE = """
            QGroupBox {
                background-color: #191919;
                border: 2px solid #FFFFFF;
                border-radius: 10px;
                margin-top: 0px;
                font-weight: bold;
                color: #FFFFFF;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                subcontrol-position: top left;
                padding: 0 5px;
                color: #FFFFFF;
                left: 6px;
                top: 8px;
                background-color: #191919;
            }
        """
        BUTTON_STYLE = """
            QPushButton {
                background-color: #787878;
                color: #FFFFFF;
                border-radius: 10px;
                font-weight: bold;
                padding: 1px;
            }
            QPushButton:hover { background-color: #8C8C8C; }
            QPushButton:pressed { background-color: #666666; }
        """

        frame = QGroupBox("YouTube", parent)
        frame.setGeometry(x, y, 380, 80)
        frame.setStyleSheet(GROUP_STYLE)

        # === Logo (PNG if present, emoji fallback) ===
        logo = QLabel(frame)
        logo.setGeometry(8, 38, 32, 32)
        plugin_graphics = os.path.join(self.plugin_dir, "Graphics", "YouTube.png")
        if os.path.exists(plugin_graphics):
            logo.setPixmap(QPixmap(plugin_graphics).scaled(32, 32, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        else:
            logo.setText("▶️")
            logo.setStyleSheet("color: #FFFFFF; border: none; font-size: 16pt;")

        # === Dependencies summary (2 lines) ===
        deps_title = QLabel("= Dependencies Status =", frame)
        deps_title.setGeometry(46, 30, 160, 18)
        deps_title.setAlignment(Qt.AlignHCenter | Qt.AlignVCenter)
        deps_title.setStyleSheet("color: #FFFFFF; border: none; padding: 0px; font-size: 9pt;")

        deps_text, deps_color = self._dependency_summary()
        deps_status = QLabel(deps_text, frame)
        deps_status.setGeometry(46, 46, 160, 24)
        deps_status.setAlignment(Qt.AlignHCenter | Qt.AlignVCenter)
        deps_status.setWordWrap(True)
        deps_status.setStyleSheet(f"color: {deps_color}; border: none; padding: 0px; font-size: 9pt; font-weight: bold;")

        # === Open download folder ===
        open_btn = QPushButton("Open Folder", frame)
        open_btn.setGeometry(212, 50, 160, 20)
        open_btn.setStyleSheet(BUTTON_STYLE)
        open_btn.clicked.connect(self._open_download_folder)

        return frame

    def _open_download_folder(self):
        try:
            os.makedirs(DOWNLOAD_DIR, exist_ok=True)
            if hasattr(os, "startfile"):
                os.startfile(DOWNLOAD_DIR)
            else:
                import subprocess
                subprocess.Popen(["xdg-open", DOWNLOAD_DIR])
        except Exception as e:
            self.log(f"Could not open the download folder: {e}", "error")

    # ============ MCP TOOLS ============

    def get_tools(self):
        """youtube_play always works (falls back to the YouTube search page); search and downloads need yt-dlp"""
        tools = []

        if yt_dlp is not None:
            tools.append({
                "name": "youtube_search",
                "description": "Search YouTube videos and return titles, channels, durations and URLs",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "query":       {"type": "string"},
                        "max_results": {"type": "integer", "default": MAX_RESULTS_DEFAULT}
                    },
                    "required": ["query"]
                }
            })

        tools.append({
            "name": "youtube_play",
            "description": "Open a YouTube video in the browser: by search query (plays the first result) or by YouTube URL",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "What to play (first search result is opened)"},
                    "url":   {"type": "string", "description": "A YouTube URL (use instead of query)"}
                }
            }
        })

        if yt_dlp is not None:
            tools.extend([
                {
                    "name": "youtube_download",
                    "description": "Download a YouTube video in the highest quality (runs in the background)",
                    "inputSchema": {
                        "type": "object",
                        "properties": {"url": {"type": "string"}},
                        "required": ["url"]
                    }
                },
                {
                    "name": "youtube_download_status",
                    "description": "Check the progress of a background YouTube download (latest one if job_id is omitted)",
                    "inputSchema": {
                        "type": "object",
                        "properties": {"job_id": {"type": "string"}}
                    }
                }
            ])

        return tools

    def get_prompt_section(self):
        """Return the prompt section - only the tools that are actually available are documented"""
        has_ytdlp = yt_dlp is not None

        prompt = "=== YOUTUBE ===\n\n"
        if has_ytdlp:
            prompt += "- youtube_search: Search YouTube videos (arguments: query, max_results)\n"
        prompt += "- youtube_play: Open a YouTube video in the user's browser - by search query (plays the first result) or by URL (arguments: query OR url)\n"
        if has_ytdlp:
            prompt += "- youtube_download: Download a YouTube video in the highest quality, in the background (arguments: url)\n"
            prompt += "- youtube_download_status: Check a background download (arguments: job_id - optional, latest if omitted)\n"
        else:
            prompt += "\nNOTE: youtube_search and downloads are unavailable until yt-dlp is installed.\n"

        prompt += """
YOUTUBE EXAMPLES:
User: "Play some lo-fi music on YouTube"
→ {"id": "call_1", "tool": "youtube_play", "arguments": {"query": "lo-fi music"}}
"""
        if has_ytdlp:
            prompt += """
User: "Find cat videos on YouTube"
→ {"id": "call_2", "tool": "youtube_search", "arguments": {"query": "funny cats", "max_results": 5}}

User: "Play the second one"
→ {"id": "call_3", "tool": "youtube_play", "arguments": {"url": "https://www.youtube.com/watch?v=abc123xyz00"}}

User: "Download the first video"
→ {"id": "call_4", "tool": "youtube_download", "arguments": {"url": "https://www.youtube.com/watch?v=abc123xyz00"}}

User: "How is the download going?"
→ {"id": "call_5", "tool": "youtube_download_status", "arguments": {}}
"""
        prompt += "\nIMPORTANT: Never invent a video URL or id - use only URLs from youtube_search results or given by the user.\n"
        return prompt

    def handle_tool_call(self, tool_name, arguments):
        """Route tool calls - every tool returns {"ok": bool, ...} like the other plugins"""
        try:
            arguments = arguments or {}

            if tool_name == "youtube_search":
                result = self._youtube_search(arguments)
            elif tool_name == "youtube_play":
                result = self._youtube_play(arguments)
            elif tool_name == "youtube_download":
                result = self._youtube_download(arguments)
            elif tool_name == "youtube_download_status":
                result = self._youtube_download_status(arguments)
            else:
                result = {"ok": False, "error": f"Unknown tool: {tool_name}"}

            text = json.dumps(result, indent=2, ensure_ascii=False)
            if result.get("ok"):
                return {"content": [{"type": "text", "text": text}]}
            return {"content": [{"type": "text", "text": text}], "isError": True}

        except Exception as e:
            self.log(f"Error in {tool_name}: {e}", "error")
            return {"content": [{"type": "text", "text": f"Error: {str(e)}"}], "isError": True}

    # ============ HELPERS ============

    @staticmethod
    def _clamp_results(value):
        try:
            value = int(value)
        except (TypeError, ValueError):
            value = MAX_RESULTS_DEFAULT
        return max(1, min(value, MAX_RESULTS_CAP))

    @staticmethod
    def _format_duration(seconds):
        """Seconds -> 'M:SS' or 'H:MM:SS' (empty string if unknown)"""
        try:
            seconds = int(seconds)
        except (TypeError, ValueError):
            return ""
        hours, rest = divmod(seconds, 3600)
        minutes, secs = divmod(rest, 60)
        return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"

    @staticmethod
    def _resolve_ffmpeg():
        """ffmpeg location (folder or executable) or None. Order: FFMPEG_PATH -> PATH -> imageio-ffmpeg package."""
        if FFMPEG_PATH and os.path.exists(FFMPEG_PATH):
            return FFMPEG_PATH
        found = shutil.which("ffmpeg")
        if found:
            return found
        try:
            import imageio_ffmpeg
            return imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            return None

    @staticmethod
    def _resolve_js_runtime():
        """Deno executable path or None. Order: JS_RUNTIME_PATH -> PATH."""
        if JS_RUNTIME_PATH and os.path.isfile(JS_RUNTIME_PATH):
            return JS_RUNTIME_PATH
        return shutil.which("deno")

    @staticmethod
    def _is_youtube_url(url):
        """True only for http/https URLs on the allowed YouTube hosts"""
        try:
            parsed = urlparse(url)
        except Exception:
            return False
        return parsed.scheme in ("http", "https") and (parsed.hostname or "").lower() in YT_ALLOWED_HOSTS

    @staticmethod
    def _extract_video_id(url):
        """11-char video id of a single-video YouTube URL, or None (playlist / channel / home URLs)"""
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        path = parsed.path or ""
        candidate = None

        if host == "youtu.be":
            candidate = path.strip("/").split("/")[0]
        elif path == "/watch":
            candidate = (parse_qs(parsed.query).get("v") or [None])[0]
        else:
            match = re.match(r"^/(?:shorts|live|embed|v)/([^/?#]+)", path)
            if match:
                candidate = match.group(1)

        if candidate and re.fullmatch(r"[A-Za-z0-9_-]{11}", candidate):
            return candidate
        return None

    # ============ SEARCH + PLAY ============

    def _youtube_search(self, args):
        """YouTube search through yt-dlp (the real YouTube search)"""
        query = (args.get("query") or "").strip()[:MAX_QUERY_CHARS]
        if not query:
            return {"ok": False, "error": "Missing 'query'."}
        if yt_dlp is None:
            return {"ok": False, "error": "yt-dlp is not installed."}

        max_results = self._clamp_results(args.get("max_results", MAX_RESULTS_DEFAULT))
        videos, error = self._ytdlp_search(query, max_results)
        if videos:
            return {"ok": True, "videos": videos}
        if error is None:
            return {"ok": False, "error": "No YouTube videos found for this query."}
        self.log(f"⚠️ {error}", "warning")
        return {"ok": False, "error": error}

    def _ytdlp_search(self, query, max_results):
        """
        Run yt-dlp 'ytsearch' in a worker thread with a hard deadline (the client's MCP timeout is 10 s).
        Returns: (videos, None) on success (videos may be empty) or ([], error_message) on failure.
        """
        box = {}

        def worker():
            try:
                opts = {
                    "quiet": True,
                    "no_warnings": True,
                    "extract_flat": True,
                    "skip_download": True,
                    "socket_timeout": YT_SOCKET_TIMEOUT_SEC,
                    "logger": _SilentYtdlpLogger(),
                }
                with yt_dlp.YoutubeDL(opts) as ydl:
                    box["info"] = ydl.extract_info(f"ytsearch{max_results}:{query}", download=False)
            except Exception as e:
                box["error"] = str(e)

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        thread.join(timeout=YT_SEARCH_DEADLINE_SEC)

        if thread.is_alive():
            return [], f"yt-dlp search timed out after {YT_SEARCH_DEADLINE_SEC}s."
        if "error" in box:
            return [], f"yt-dlp search failed: {_clean_ytdlp_message(box['error'])}"

        videos = []
        for entry in ((box.get("info") or {}).get("entries") or []):
            video_id = (entry or {}).get("id")
            if not video_id:
                continue
            videos.append({
                "title":    (entry.get("title") or "").strip(),
                "channel":  (entry.get("channel") or entry.get("uploader") or "").strip(),
                "duration": self._format_duration(entry.get("duration")),
                "url":      f"https://www.youtube.com/watch?v={video_id}"
            })
            if len(videos) >= max_results:
                break

        return videos, None

    def _open_in_browser(self, url):
        """Open a URL in the default browser. Returns an error string or None."""
        try:
            if not webbrowser.open(url):
                return "Could not open the default browser."
        except Exception as e:
            return str(e)
        return None

    def _youtube_play(self, args):
        """Open a video in the browser: by URL (YouTube hosts only) or by query (first search result)"""
        url   = (args.get("url") or "").strip()
        query = (args.get("query") or "").strip()[:MAX_QUERY_CHARS]

        if not url and not query:
            return {"ok": False, "error": "Provide 'query' (what to play) or 'url' (a YouTube link)."}

        # === By URL: only YouTube hosts; a single video is normalized to the canonical watch URL ===
        if url:
            if not self._is_youtube_url(url):
                return {"ok": False, "error": "Only http/https YouTube URLs are allowed."}
            video_id = self._extract_video_id(url)
            target = f"https://www.youtube.com/watch?v={video_id}" if video_id else url
            error = self._open_in_browser(target)
            if error:
                return {"ok": False, "error": error}
            return {"ok": True, "message": "Opening the video in the browser...", "url": target}

        # === By query: the first yt-dlp result, or the YouTube search page if no video can be picked ===
        video, note = None, None
        if yt_dlp is not None:
            videos, error = self._ytdlp_search(query, 1)
            if videos:
                video = videos[0]
            else:
                note = error or "No video found for this query."
                self.log(f"⚠️ {note}", "warning")
        else:
            note = "yt-dlp is not installed, so no video could be picked."

        if video:
            error = self._open_in_browser(video["url"])
            if error:
                return {"ok": False, "error": error}
            return {"ok": True, "message": "Opening the video in the browser...", "video": video}

        results_url = YT_SEARCH_PAGE_URL + quote_plus(query)
        error = self._open_in_browser(results_url)
        if error:
            return {"ok": False, "error": error}
        return {"ok": True, "fallback": True, "url": results_url,
                "message": f"{note} Opened the YouTube search results for '{query}' instead."}

    # ============ DOWNLOAD (yt-dlp + ffmpeg + Deno) ============

    def _trim_jobs(self):
        """Forget the oldest finished jobs (call with _jobs_lock held)"""
        finished = sorted((j for j in self._jobs.values() if j["status"] in ("finished", "error")),
                          key=lambda j: j["started"])
        while len(self._jobs) > DOWNLOAD_KEEP_JOBS and finished:
            self._jobs.pop(finished.pop(0)["job_id"], None)

    def _youtube_download(self, args):
        """Validate, then start the download in a background thread and return immediately"""
        if yt_dlp is None:
            return {"ok": False, "error": "yt-dlp is not installed."}

        url = (args.get("url") or "").strip()
        if not self._is_youtube_url(url):
            return {"ok": False, "error": "Only http/https YouTube URLs are allowed."}

        video_id = self._extract_video_id(url)
        if video_id:
            target = f"https://www.youtube.com/watch?v={video_id}"    # === Canonical single-video URL (drops list=, t= ...) ===
        elif DOWNLOAD_ALLOW_PLAYLISTS:
            target = url
        else:
            return {"ok": False, "error": "This URL is not a single video (playlists and channels are not allowed)."}

        ffmpeg = self._resolve_ffmpeg()
        if not ffmpeg:
            return {"ok": False, "error": "ffmpeg not found - it is required to merge the best video and audio streams. "
                                          "Set FFMPEG_PATH in the plugin or install ffmpeg."}

        try:
            os.makedirs(DOWNLOAD_DIR, exist_ok=True)
            free_gb = shutil.disk_usage(DOWNLOAD_DIR).free / (1024 ** 3)
        except Exception as e:
            return {"ok": False, "error": f"Download folder is not usable: {e}"}
        if free_gb < DOWNLOAD_MIN_FREE_GB:
            return {"ok": False, "error": f"Not enough free disk space ({free_gb:.1f} GB free, {DOWNLOAD_MIN_FREE_GB} GB required)."}

        with self._jobs_lock:
            running = [j for j in self._jobs.values() if j["status"] in ("starting", "downloading", "merging")]
            if len(running) >= DOWNLOAD_MAX_CONCURRENT:
                return {"ok": False, "error": f"A download is already running ({running[0]['job_id']}). Wait for it to finish."}

            self._job_counter += 1
            job = {
                "job_id":       f"dl{self._job_counter}",
                "url":          target,
                "status":       "starting",
                "title":        None,
                "percent":      None,       # === Progress of the CURRENT stream (video and audio are downloaded one after another) ===
                "streams_done": 0,
                "speed_mb_s":   None,
                "eta_sec":      None,
                "file":         None,
                "error":        None,
                "warnings":     [],
                "started":      time.time(),
            }
            self._jobs[job["job_id"]] = job
            self._trim_jobs()

        js_runtime = self._resolve_js_runtime()
        threading.Thread(target=self._download_worker, args=(job, target, ffmpeg, js_runtime), daemon=True).start()
        self.log(f"⬇️ Video Download Started In Background: {target} ({job['job_id']})", "info")

        result = {"ok": True, "message": DOWNLOAD_STARTED_MESSAGE, "job_id": job["job_id"], "folder": DOWNLOAD_DIR}
        if not js_runtime:
            result["warning"] = "Deno (JavaScript runtime) not found - required dependency missing."
        return result

    def _download_worker(self, job, url, ffmpeg, js_runtime):
        """Runs in a background thread: downloads the best video + best audio and merges them (mkv)"""

        def progress_hook(d):
            status = d.get("status")
            with self._jobs_lock:
                if status == "downloading":
                    total = d.get("total_bytes") or d.get("total_bytes_estimate")
                    done = d.get("downloaded_bytes") or 0
                    job["status"] = "downloading"
                    job["percent"] = round(done * 100 / total, 1) if total else None
                    job["speed_mb_s"] = round(d["speed"] / (1024 * 1024), 2) if d.get("speed") else None
                    job["eta_sec"] = d.get("eta")
                elif status == "finished":
                    job["streams_done"] += 1

        def postprocessor_hook(d):
            if d.get("status") == "started" and "merger" in str(d.get("postprocessor", "")).lower():
                with self._jobs_lock:
                    job["status"] = "merging"
                    job["percent"] = 100.0
                    job["speed_mb_s"] = None
                    job["eta_sec"] = None

        opts = {
            "format":              DOWNLOAD_FORMAT,
            "merge_output_format": DOWNLOAD_MERGE_FORMAT,
            "outtmpl":             os.path.join(DOWNLOAD_DIR, DOWNLOAD_FILENAME_TEMPLATE),
            "noplaylist":          not DOWNLOAD_ALLOW_PLAYLISTS,
            "windowsfilenames":    True,
            "ffmpeg_location":     ffmpeg,
            "socket_timeout":      YT_SOCKET_TIMEOUT_SEC,
            "retries":             DOWNLOAD_RETRIES,
            "fragment_retries":    DOWNLOAD_RETRIES,
            "noprogress":          True,
            "quiet":               True,
            "logger":              _JobLogger(self, job),
            "progress_hooks":      [progress_hook],
            "postprocessor_hooks": [postprocessor_hook],
        }
        if js_runtime:
            opts["js_runtimes"] = {"deno": {"path": js_runtime}}

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True) or {}

                path = None
                downloads = info.get("requested_downloads") or []
                if downloads:
                    path = downloads[0].get("filepath")
                if not path:
                    path = os.path.splitext(ydl.prepare_filename(info))[0] + "." + DOWNLOAD_MERGE_FORMAT

            size_gb = os.path.getsize(path) / (1024 ** 3) if path and os.path.exists(path) else None
            with self._jobs_lock:
                job["status"]  = "finished"
                job["title"]   = info.get("title")
                job["percent"] = 100.0
                job["file"]    = path
                job["size_gb"] = round(size_gb, 2) if size_gb is not None else None
            self.log(f"✅ Video Download Finished: {info.get('title')} → {path}", "info")

        except Exception as e:
            message = _clean_ytdlp_message(e)
            with self._jobs_lock:
                job["status"] = "error"
                job["error"]  = message
            self.log(f"❌ Video Download Failed: {message}", "error")

        finally:
            with self._jobs_lock:
                job["finished"] = time.time()

    def _youtube_download_status(self, args):
        """Progress of a background download (the latest one when job_id is omitted)"""
        job_id = (args.get("job_id") or "").strip()

        with self._jobs_lock:
            if job_id:
                job = self._jobs.get(job_id)
            else:
                job = max(self._jobs.values(), key=lambda j: j["started"]) if self._jobs else None
            snapshot = dict(job, warnings=list(job["warnings"])) if job else None

        if snapshot is None:
            return {"ok": False, "error": f"No download with id '{job_id}'." if job_id else "No downloads started yet."}

        report = {
            "job_id":           snapshot["job_id"],
            "status":           snapshot["status"],
            "title":            snapshot["title"],
            "progress_percent": snapshot["percent"],
            "streams_done":     snapshot["streams_done"],
            "speed_mb_s":       snapshot["speed_mb_s"],
            "eta_sec":          snapshot["eta_sec"],
            "file":             snapshot["file"],
            "size_gb":          snapshot.get("size_gb"),
            "folder":           DOWNLOAD_DIR,
            "error":            snapshot["error"],
            "warnings":         snapshot["warnings"] or None,
        }
        return {"ok": True, "download": {k: v for k, v in report.items() if v is not None}}
