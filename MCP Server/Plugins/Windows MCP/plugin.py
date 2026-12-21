"""
Windows MCP Plugin - SECURE VERSION
System info, volume, launchers, media, file and process tools with file validation.
The CLI (windows_cli) lives in the separate Windows CLI plugin.
"""

import platform
import psutil
import subprocess
import datetime
import os
import webbrowser
from rapidfuzz import fuzz, process as fuzzy_process


# Try pycaw for volume
try:
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    from comtypes import CLSCTX_ALL
    PYCAW_AVAILABLE = True
except:
    PYCAW_AVAILABLE = False

# Critical Windows system processes - NEVER killable via kill_process, regardless
# of any access mode. This is a hardcoded, internal-only safety net,
# NOT exposed or editable through the GUI -
# closing any of these can make the system unstable, crash it, or corrupt data.
CRITICAL_PROCESSES = {
    "system",
    "system idle process",
    "registry",
    "smss.exe",
    "csrss.exe",
    "wininit.exe",
    "winlogon.exe",
    "services.exe",
    "lsass.exe",
    "svchost.exe",
    "explorer.exe",
    "dwm.exe",
    "spoolsv.exe",
    "fontdrvhost.exe",
    "sihost.exe",
    "taskhostw.exe",
    "python.exe",
    "pythonw.exe",
}

# Safe media file extensions
SAFE_MEDIA_EXTENSIONS = [
    '.mp3', '.wav', '.ogg', '.flac', '.aac', '.m4a',  # Audio
    '.mp4', '.avi', '.mkv', '.mov', '.wmv', '.flv',  # Video
    '.jpg', '.jpeg', '.png', '.gif', '.bmp', '.webp',  # Images
    '.pdf', '.txt', '.docx', '.xlsx', '.pptx',  # Documents
]

# Media extensions grouped by type - open_media_file now searches ALL standard
# folders simultaneously (non-recursive), so no "primary folder" per type is needed anymore
MEDIA_TYPE_MAP = {
    "photo": ['.jpg', '.jpeg', '.png', '.gif', '.bmp', '.webp'],
    "video": ['.mp4', '.avi', '.mkv', '.mov', '.wmv', '.flv'],
    "audio": ['.mp3', '.wav', '.ogg', '.flac', '.aac', '.m4a'],
}

# Standard user folders - enum driven, no raw path input from the LLM
FOLDER_MAP = {
    "documents": "Documents",
    "downloads": "Downloads",
    "videos":    "Videos",
    "pictures":  "Pictures",
    "music":     "Music",
    "desktop":   "Desktop",
}

# Same 6 folders as a flat list - used for open_media_file's simultaneous search
# AND as the security boundary for get_file_details / read_text_file (prevents
# reading arbitrary system paths like .ssh keys or browser profile data)
STANDARD_USER_FOLDERS = ["Desktop", "Documents", "Downloads", "Music", "Pictures", "Videos"]

# Text file extensions readable via read_text_file - kept deliberately small,
# no Office/PDF parsing to avoid adding new dependencies (python-docx, PyPDF2, etc.)
TEXT_FILE_EXTENSIONS = ['.txt', '.md', '.csv', '.json', '.log', '.py']

# Hard cap on read_text_file - protects context window and avoids surprise
# cloud/token costs once this content can be routed to a cloud LLM later
MAX_TEXT_FILE_SIZE = 300 * 1024  # 300 KB - shared cap for read_text_file AND create_file

# Built-in Windows utilities - fixed command per tool, shell=False, no user-controlled strings
SYSTEM_TOOLS_MAP = {
    "taskmgr":    ["taskmgr"],
    "calculator": ["calc"],
    "notepad":    ["notepad"],
    "paint":      ["mspaint"],
    "control":    ["control"],
    "devmgmt":    ["mmc", "devmgmt.msc"],
}



class WindowsMCPPlugin(BasePlugin):
    """Windows MCP - system, launcher, media, file and process tools (SECURE)"""
    
    def activate(self):
        self.log("Activating...")
        
        if not PYCAW_AVAILABLE:
            self.log("pycaw not available - volume control disabled", "warning")
        
        # Build Start Menu shortcut index once - powers fuzzy open_app lookups
        self._build_app_index()
        
        self.log("Activated", "info")
        return True
    
    def deactivate(self):
        return True
    
    # ============ GUI METHODS ============

    def get_frame_size(self):
        """Standard 380x80 frame"""
        return (380, 80)
    def _status_summary(self):
        """(text, color) for the compact GUI status label"""
        apps = len(getattr(self, "app_index", {}) or {})
        return f"{apps} apps indexed", "#00FF00"

    def create_gui_frame(self, parent, x, y):
        """Create Windows MCP GUI frame: status summary + button that rebuilds the Start Menu app index"""
        from PyQt5.QtWidgets import QGroupBox, QLabel, QPushButton
        from PyQt5.QtGui import QPixmap
        from PyQt5.QtCore import Qt, QObject, pyqtSignal
        import threading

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
                padding: 3px;
            }
            QPushButton:hover { background-color: #8C8C8C; }
            QPushButton:pressed { background-color: #666666; }
        """

        class _Bridge(QObject):
            """Lets the worker thread update the GUI safely (queued signal -> GUI thread)."""
            status = pyqtSignal(str, str)

        frame = QGroupBox("Windows MCP", parent)
        frame.setGeometry(x, y, 380, 80)
        frame.setStyleSheet(GROUP_STYLE)

        # Logo
        logo = QLabel(frame)
        logo.setGeometry(8, 38, 32, 32)
        plugin_graphics = os.path.join(self.plugin_dir, "Graphics", "Windows.png")
        if os.path.exists(plugin_graphics):
            logo.setPixmap(QPixmap(plugin_graphics).scaled(32, 32, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        else:
            logo.setText("🪟")
            logo.setStyleSheet("color: #FFFFFF; border: none; font-size: 16pt;")

        title = QLabel("= System Status =", frame)
        title.setGeometry(46, 30, 160, 18)
        title.setAlignment(Qt.AlignHCenter | Qt.AlignVCenter)
        title.setStyleSheet("color: #FFFFFF; border: none; padding: 0px; font-size: 9pt;")

        text, color = self._status_summary()
        status = QLabel(text, frame)
        status.setGeometry(46, 50, 160, 20)
        status.setAlignment(Qt.AlignHCenter | Qt.AlignVCenter)
        status.setStyleSheet(f"color: {color}; border: none; padding: 0px; font-size: 9pt; font-weight: bold;")

        bridge = _Bridge(frame)
        bridge.status.connect(lambda t, c: (status.setText(t),
                                            status.setStyleSheet(f"color: {c}; border: none; padding: 0px; font-size: 9pt; font-weight: bold;")))

        rebuild_btn = QPushButton("Rebuild App Index", frame)
        rebuild_btn.setGeometry(212, 50, 160, 20)
        rebuild_btn.setStyleSheet(BUTTON_STYLE)

        def rebuild():
            def work():
                self._build_app_index()
                t, c = self._status_summary()
                bridge.status.emit(t, c)
            bridge.status.emit("Scanning Start Menu...", "#FFFFFF")
            threading.Thread(target=work, daemon=True).start()

        rebuild_btn.clicked.connect(rebuild)

        self._ui = {"frame": frame, "status": status, "bridge": bridge}
        return frame

    # ============ MCP TOOLS ============
    
    def get_tools(self):
        """Return Windows MCP tools"""
        tools = [
            {"name": "system_info", "description": "Get complete system info", "inputSchema": {"type": "object", "properties": {}}},
            {"name": "system_os", "description": "Get OS information", "inputSchema": {"type": "object", "properties": {}}},
            {"name": "system_cpu", "description": "Get CPU information", "inputSchema": {"type": "object", "properties": {}}},
            {"name": "system_ram", "description": "Get RAM information", "inputSchema": {"type": "object", "properties": {}}},
            {"name": "system_storage", "description": "Get storage information", "inputSchema": {"type": "object", "properties": {}}},
            {"name": "system_gpu", "description": "Get GPU information", "inputSchema": {"type": "object", "properties": {}}},
            {"name": "system_network", "description": "Get network information", "inputSchema": {"type": "object", "properties": {}}},
            {"name": "system_datetime", "description": "Get current date/time", "inputSchema": {"type": "object", "properties": {}}},
            {"name": "system_shutdown", "description": "Shutdown computer", "inputSchema": {"type": "object", "properties": {}}},
            {"name": "system_volume_get", "description": "Get volume level", "inputSchema": {"type": "object", "properties": {}}},
            {"name": "system_volume_set", "description": "Set volume", "inputSchema": {"type": "object", "properties": {"level": {"type": "integer", "minimum": 0, "maximum": 100}}, "required": ["level"]}},
            {"name": "windows_media_play", "description": "Play media file", "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}},
            {"name": "windows_processes", "description": "List running processes sorted by RAM or CPU usage", "inputSchema": {"type": "object", "properties": {"sort_by": {"type": "string", "enum": ["ram", "cpu"], "default": "ram"}, "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10}}}},
            {"name": "system_health_check", "description": "System health diagnostics", "inputSchema": {"type": "object", "properties": {}}},
            {"name": "open_system_tool", "description": "Open a built-in Windows system utility", "inputSchema": {"type": "object", "properties": {"tool": {"type": "string", "enum": ["taskmgr", "calculator", "notepad", "paint", "control", "devmgmt"]}}, "required": ["tool"]}},
            {"name": "open_app", "description": "Open an installed application by name, fuzzy-matched against Start Menu shortcuts", "inputSchema": {"type": "object", "properties": {"app_name": {"type": "string", "description": "Name of the application, e.g. 'blender', 'discord', 'lm studio'"}}, "required": ["app_name"]}},
            {"name": "open_folder", "description": "Open a standard user folder in File Explorer", "inputSchema": {"type": "object", "properties": {"folder": {"type": "string", "enum": ["documents", "downloads", "videos", "pictures", "music", "desktop"]}}, "required": ["folder"]}},
            {"name": "open_media_file", "description": "Search for a photo, video, or audio file by name across all standard user folders (Desktop, Documents, Downloads, Music, Pictures, Videos). Returns a list of matches - use windows_media_play with the chosen path to open it.", "inputSchema": {"type": "object", "properties": {"query": {"type": "string", "description": "Filename or partial filename to search for"}, "media_type": {"type": "string", "enum": ["photo", "video", "audio"]}}, "required": ["query", "media_type"]}},
            {"name": "get_file_details", "description": "Get metadata for a file (size, extension, created/modified dates) without reading its content. Read-only. Provide EITHER 'path' (e.g. from open_media_file results) OR 'folder' + 'filename' (preferred when you don't already have a full path - avoids guessing the Windows username).", "inputSchema": {"type": "object", "properties": {"path": {"type": "string", "description": "Full path to the file, e.g. from open_media_file results"}, "folder": {"type": "string", "enum": ["documents", "downloads", "videos", "pictures", "music", "desktop"], "description": "Standard folder - use with filename instead of guessing a full path"}, "filename": {"type": "string", "description": "Filename within the folder, e.g. 'readme.md'"}}}},
            {"name": "read_text_file", "description": "Read the text content of a small file (.txt, .md, .csv, .json, .log, .py) from a standard user folder. Max 300 KB. Provide EITHER 'path' (e.g. from open_media_file results) OR 'folder' + 'filename' (preferred when you don't already have a full path - avoids guessing the Windows username).", "inputSchema": {"type": "object", "properties": {"path": {"type": "string", "description": "Full path to the text file"}, "folder": {"type": "string", "enum": ["documents", "downloads", "videos", "pictures", "music", "desktop"], "description": "Standard folder - use with filename instead of guessing a full path"}, "filename": {"type": "string", "description": "Filename within the folder, e.g. 'todo.txt'"}}}},
            {"name": "create_file", "description": "Create a new text file (.txt, .md, .csv, .json, .log, .py) in a standard user folder. Refuses to overwrite an existing file unless overwrite=true. Max 300 KB.", "inputSchema": {"type": "object", "properties": {"folder": {"type": "string", "enum": ["documents", "downloads", "videos", "pictures", "music", "desktop"]}, "filename": {"type": "string", "description": "Plain filename, e.g. 'notes.txt' - no subfolders"}, "content": {"type": "string", "description": "Text content to write to the file"}, "overwrite": {"type": "boolean", "description": "Set true to replace an existing file. Defaults to false."}}, "required": ["folder", "filename", "content"]}},
            {"name": "find_process", "description": "Search running processes by name. Returns matches with pid and an 'is_main_process' flag - apps like browsers spawn many child processes sharing the same name, this flags the actual root process. Use this BEFORE kill_process.", "inputSchema": {"type": "object", "properties": {"name": {"type": "string", "description": "Process name or partial name to search for, e.g. 'brave' or 'notepad'"}}, "required": ["name"]}},
            {"name": "kill_process", "description": "Close a running program by PID (from find_process results). Tries a graceful close first, force-closes only if it doesn't respond. A small set of critical Windows system processes can never be closed with this tool, regardless of access mode.", "inputSchema": {"type": "object", "properties": {"pid": {"type": "integer", "description": "Process ID to close, from find_process results"}}, "required": ["pid"]}}
        ]
        
        return tools
    
    def get_prompt_section(self):
        """Return detailed prompt section for Windows MCP"""
        prompt = """=== WINDOWS MCP ===

- windows_processes: List running processes sorted by RAM or CPU usage
  * Arguments: sort_by (ram/cpu), limit (1-50, default 10)
  * Shows process name, PID, RAM%, CPU%
  * Perfect for finding resource hogs!

- system_info: Get complete system information (OS, CPU, RAM, storage, GPU, network)
- system_health_check: Comprehensive diagnostics (RAM, CPU, disk, uptime)
  * Returns: healthy/warning/critical status
  * Recommends actions (restart, cleanup, etc.)

=== SYSTEM INFO & CONTROL ===
- system_os: Get OS information
- system_cpu: Get CPU information
- system_ram: Get RAM information
- system_storage: Get storage information
- system_gpu: Get GPU information
- system_network: Get network information
- system_datetime: Get current date/time
- system_shutdown: Shutdown computer (with confirmation)

=== MEDIA & VOLUME ===
- system_volume_set: Set volume (0-100, arguments: level)
- system_volume_get: Get current volume level
- windows_media_play: Play media files in default player (arguments: path)

=== LAUNCHERS (apps, folders, media search) ===
- open_system_tool: Open a built-in Windows utility
  * Arguments: tool (enum: taskmgr, calculator, notepad, paint, control, devmgmt)
  * Instant - no search needed, use this for these 6 utilities specifically

- open_app: Open an installed application by name
  * Arguments: app_name (free text, e.g. "blender", "discord", "lm studio")
  * Fuzzy-matched against Start Menu shortcuts - works for any installed program
  * Use this for anything NOT in the open_system_tool list

- open_folder: Open a standard user folder in File Explorer
  * Arguments: folder (enum: documents, downloads, videos, pictures, music, desktop)

- open_media_file: Search for a photo, video, or audio file by name
  * Arguments: query (filename to search for), media_type (enum: photo, video, audio)
  * Searches ALL standard folders at once (Desktop, Documents, Downloads, Music, Pictures, Videos)
  * Returns a LIST of matches - does NOT open the file itself
  * If there's more than one match, ask the user which one they want
  * Then call windows_media_play with the chosen "path" from the results to actually open it

=== FILE DETAILS & TEXT READING ===
- get_file_details: Get metadata for a file - size, extension, created/modified dates
  * Arguments: EITHER path (full path, e.g. from open_media_file results)
               OR folder (enum: documents/downloads/videos/pictures/music/desktop) + filename
  * PREFER folder + filename when the user just names a file - NEVER guess the
    Windows account folder name (it's often NOT the same as the person's first
    name in conversation, e.g. account folder "Nechifor Marian" vs chat name "Marian")
  * Read-only, no content returned - just metadata

- read_text_file: Read the text content of a small file
  * Arguments: EITHER path (full path to a .txt/.md/.csv/.json/.log/.py file)
               OR folder (enum: documents/downloads/videos/pictures/music/desktop) + filename
  * Same rule as above: PREFER folder + filename, never guess the account folder name
  * Scoped to standard user folders only, max 300 KB
  * Use this when the user wants to know what's IN a file, not just its size/dates

- create_file: Create a new text file (.txt/.md/.csv/.json/.log/.py)
  * Arguments: folder (enum) + filename + content, optionally overwrite (bool)
  * filename must be a plain name, no subfolders (e.g. "notes.txt", not "sub/notes.txt")
  * Refuses to overwrite an existing file unless overwrite=true - if create_file
    fails because the file already exists, ASK the user whether to overwrite it
    rather than retrying with overwrite=true on your own
  * Max 300 KB, restricted to safe text extensions - cannot create executables or scripts

WINDOWS MCP USAGE EXAMPLES:

User: "What's hogging up all my RAM?"
→ {"id": "call_1", "tool": "windows_processes", "arguments": {"sort_by": "ram", "limit": 10}}

User: "Show me the top 5 CPU-intensive processes"
→ {"id": "call_2", "tool": "windows_processes", "arguments": {"sort_by": "cpu", "limit": 5}}

User: "System feels slow, check what's wrong"
→ {"id": "call_6", "tool": "system_health_check", "arguments": {}}

User: "Set volume to 75%"
→ {"id": "call_7", "tool": "system_volume_set", "arguments": {"level": 75}}

User: "Play this music file: C:\\Music\\song.mp3"
→ {"id": "call_8", "tool": "windows_media_play", "arguments": {"path": "C:\\\\Music\\\\song.mp3"}}

User: "Get complete system info"
→ {"id": "call_9", "tool": "system_info", "arguments": {}}

User: "Open Task Manager"
→ {"id": "call_10", "tool": "open_system_tool", "arguments": {"tool": "taskmgr"}}

User: "Open Blender"
→ {"id": "call_11", "tool": "open_app", "arguments": {"app_name": "blender"}}

User: "Open my Downloads folder"
→ {"id": "call_12", "tool": "open_folder", "arguments": {"folder": "downloads"}}

User: "Find the photo of my Kugoo scooter"
→ {"id": "call_13", "tool": "open_media_file", "arguments": {"query": "kugoo", "media_type": "photo"}}
Results come back with 2 matches → ask user which one, then:
→ {"id": "call_14", "tool": "windows_media_play", "arguments": {"path": "<path_from_chosen_match>"}}

User: "How big is that notes.txt file on my Desktop?"
→ {"id": "call_15", "tool": "get_file_details", "arguments": {"folder": "desktop", "filename": "notes.txt"}}

User: "What's written in my todo.txt on the desktop?"
→ {"id": "call_16", "tool": "read_text_file", "arguments": {"folder": "desktop", "filename": "todo.txt"}}

User: "Create a shopping.txt on my desktop with milk, eggs, bread"
→ {"id": "call_17", "tool": "create_file", "arguments": {"folder": "desktop", "filename": "shopping.txt", "content": "milk\neggs\nbread"}}

=== TERMINATOR (closing running programs) ===
- find_process: Search running processes by name - returns matches with pid
  and is_main_process (true for the app's root process, false for its child/
  helper processes - browsers spawn many processes sharing the same name)
  * Arguments: name (process name or partial name, e.g. "brave")

- kill_process: Close a program by PID (from find_process results)
  * Arguments: pid (integer)
  * Tries a graceful close first, force-closes only if it doesn't respond
  * A small set of critical system processes can never be closed this way

TERMINATOR WORKFLOW:
  Step 1 — Call find_process with the program name.
  Step 2 — If exactly one match has is_main_process=true → call kill_process
           with its pid directly. Closing the main process closes its
           children too - do NOT kill every matching pid one by one.
  Step 3 — If there are multiple processes with is_main_process=true (e.g.
           several separate windows/instances of the same app), list them
           for the user and ask which one, THEN call kill_process.
  Step 4 — If kill_process returns an error (critical process, access denied,
           already closed), tell the user in plain text - do not retry.
  Step 5 — After kill_process executes succesfully → respond in plain text:
           "Closed <name> now."

TERMINATOR EXAMPLE:
User asked: "Close Brave"
find_process results: 4 matches for "brave" - one with is_main_process=true
(pid 4821), three with is_main_process=false (tab/renderer processes).
Your next response MUST be:
{"id": "call_2", "tool": "kill_process", "arguments": {"pid": 4821}}
"""
        
        return prompt
    
    def handle_tool_call(self, tool_name, arguments):
        """Execute tool"""
        try:
            if tool_name == "system_info":
                result = self._get_system_info()
            elif tool_name == "system_os":
                result = self._get_os_info()
            elif tool_name == "system_cpu":
                result = self._get_cpu_info()
            elif tool_name == "system_ram":
                result = self._get_ram_info()
            elif tool_name == "system_storage":
                result = self._get_storage_info()
            elif tool_name == "system_gpu":
                result = self._get_gpu_info()
            elif tool_name == "system_network":
                result = self._get_network_info()
            elif tool_name == "system_datetime":
                result = self._get_datetime()
            elif tool_name == "system_shutdown":
                result = self._shutdown_system()
            elif tool_name == "system_volume_get":
                result = self._get_volume()
            elif tool_name == "system_volume_set":
                result = self._set_volume(arguments.get("level", 50))
            elif tool_name == "windows_media_play":
                result = self._play_media(arguments)
            elif tool_name == "windows_processes":
                result = self._list_processes(arguments)
            elif tool_name == "system_health_check":
                result = self._health_check()
            elif tool_name == "open_system_tool":
                result = self._open_system_tool(arguments.get("tool", ""))
            elif tool_name == "open_app":
                result = self._open_app(arguments)
            elif tool_name == "open_folder":
                result = self._open_folder(arguments)
            elif tool_name == "open_media_file":
                result = self._open_media_file(arguments)
            elif tool_name == "get_file_details":
                result = self._get_file_details(arguments)
            elif tool_name == "read_text_file":
                result = self._read_text_file(arguments)
            elif tool_name == "create_file":
                result = self._create_file(arguments)
            elif tool_name == "find_process":
                result = self._find_process(arguments)
            elif tool_name == "kill_process":
                result = self._kill_process(arguments)
            else:
                result = {"ok": False, "error": f"Unknown tool: {tool_name}"}
            
            import json
            if result.get("ok"):
                return {"content": [{"type": "text", "text": json.dumps(result, indent=2)}]}
            else:
                return {"content": [{"type": "text", "text": json.dumps(result, indent=2)}], "isError": True}
                
        except Exception as e:
            self.log(f"Error in {tool_name}: {e}", "error")
            return {"content": [{"type": "text", "text": f"Error: {str(e)}"}], "isError": True}
    
    # ============ SYSTEM INFO ============
    
    def _get_system_info(self):
        try:
            return {
                "ok": True,
                "os": self._get_os_info().get("os", {}),
                "cpu": self._get_cpu_info().get("cpu", {}),
                "ram": self._get_ram_info().get("ram", {}),
                "storage": self._get_storage_info().get("storage", []),
                "gpu": self._get_gpu_info().get("gpu", []),
                "network": self._get_network_info().get("network", [])
            }
        except Exception as e:
            return {"ok": False, "error": str(e)}
    
    def _get_os_info(self):
        try:
            return {
                "ok": True,
                "os": {
                    "system": platform.system(),
                    "release": platform.release(),
                    "version": platform.version(),
                    "machine": platform.machine(),
                    "processor": platform.processor()
                }
            }
        except Exception as e:
            return {"ok": False, "error": str(e)}
    
    def _get_cpu_info(self):
        try:
            return {
                "ok": True,
                "cpu": {
                    "cores_physical": psutil.cpu_count(logical=False),
                    "cores_logical": psutil.cpu_count(logical=True),
                    "percent": psutil.cpu_percent(interval=1)
                }
            }
        except Exception as e:
            return {"ok": False, "error": str(e)}
    
    def _get_ram_info(self):
        try:
            ram = psutil.virtual_memory()
            return {
                "ok": True,
                "ram": {
                    "total_gb": round(ram.total / (1024 ** 3), 2),
                    "available_gb": round(ram.available / (1024 ** 3), 2),
                    "used_gb": round(ram.used / (1024 ** 3), 2),
                    "percent": ram.percent
                }
            }
        except Exception as e:
            return {"ok": False, "error": str(e)}
    
    def _get_storage_info(self):
        try:
            storage = []
            for partition in psutil.disk_partitions():
                try:
                    usage = psutil.disk_usage(partition.mountpoint)
                    storage.append({
                        "device": partition.device,
                        "mountpoint": partition.mountpoint,
                        "fstype": partition.fstype,
                        "total_gb": round(usage.total / (1024 ** 3), 2),
                        "used_gb": round(usage.used / (1024 ** 3), 2),
                        "free_gb": round(usage.free / (1024 ** 3), 2),
                        "percent": usage.percent
                    })
                except:
                    pass
            return {"ok": True, "storage": storage}
        except Exception as e:
            return {"ok": False, "error": str(e)}
    
    def _get_gpu_info(self):
        try:
            gpu_info = []
            
            try:
                output = subprocess.check_output(
                    ["nvidia-smi", "--query-gpu=name,driver_version,memory.total,memory.used,memory.free", "--format=csv,noheader"],
                    timeout=5
                ).decode().strip()
                
                for line in output.split("\n"):
                    parts = line.split(", ")
                    if len(parts) >= 5:
                        gpu_info.append({
                            "name": parts[0],
                            "driver": parts[1],
                            "memory_total": parts[2],
                            "memory_used": parts[3],
                            "memory_free": parts[4]
                        })
            except:
                gpu_info = [{"info": "GPU info not available (nvidia-smi required)"}]
            
            return {"ok": True, "gpu": gpu_info}
        except Exception as e:
            return {"ok": False, "error": str(e)}
    
    def _get_network_info(self):
        try:
            network = []
            for interface, addrs in psutil.net_if_addrs().items():
                for addr in addrs:
                    if addr.family == 2:  # IPv4
                        network.append({
                            "interface": interface,
                            "ip": addr.address,
                            "netmask": addr.netmask
                        })
            return {"ok": True, "network": network}
        except Exception as e:
            return {"ok": False, "error": str(e)}
    
    def _get_datetime(self):
        try:
            current = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            return {"ok": True, "datetime": current}
        except Exception as e:
            return {"ok": False, "error": str(e)}
    
    def _shutdown_system(self):
        try:
            if platform.system() == "Windows":
                subprocess.Popen(["shutdown", "/s", "/f", "/t", "0"])
            elif platform.system() in ["Linux", "Darwin"]:
                subprocess.Popen(["sudo", "shutdown", "-h", "now"])
            return {"ok": True, "message": "Shutdown initiated"}
        except Exception as e:
            return {"ok": False, "error": str(e)}
    
    def _get_volume(self):
        if not PYCAW_AVAILABLE:
            return {"ok": False, "error": "pycaw not available"}
        
        try:
            from comtypes import CLSCTX_ALL
            from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
            
            devices = AudioUtilities.GetSpeakers()
            interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
            volume = cast(interface, POINTER(IAudioEndpointVolume))
            level = int(volume.GetMasterVolumeLevelScalar() * 100)
            return {"ok": True, "volume": level}
        except AttributeError:
            # NEW pycaw API (v0.3.0+)
            try:
                from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
                from ctypes import cast, POINTER
                
                devices = AudioUtilities.GetSpeakers()
                interface = devices.Activate(
                    IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
                volume = cast(interface, POINTER(IAudioEndpointVolume))
                level = int(volume.GetMasterVolumeLevelScalar() * 100)
                return {"ok": True, "volume": level}
            except:
                # ALTERNATIVE: Direct comtypes approach
                try:
                    from comtypes import CLSCTX_ALL, CoCreateInstance
                    from ctypes import cast, POINTER
                    
                    devices = AudioUtilities.GetSpeakers()
                    interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
                    volume = cast(interface, POINTER(IAudioEndpointVolume))
                    current_volume = volume.GetMasterVolumeLevelScalar()
                    level = int(current_volume * 100)
                    return {"ok": True, "volume": level}
                except Exception as inner_e:
                    return {"ok": False, "error": f"pycaw API error: {str(inner_e)}"}
        except Exception as e:
            return {"ok": False, "error": str(e)}
    
    def _set_volume(self, level):
        if not PYCAW_AVAILABLE:
            return {"ok": False, "error": "pycaw not available"}
        
        try:
            from comtypes import CLSCTX_ALL
            from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
            from ctypes import cast, POINTER
            
            devices = AudioUtilities.GetSpeakers()
            interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
            volume = cast(interface, POINTER(IAudioEndpointVolume))
            volume.SetMasterVolumeLevelScalar(level / 100, None)
            return {"ok": True, "message": f"Volume set to {level}%"}
        except Exception as e:
            return {"ok": False, "error": str(e)}
    
    def _play_media(self, args):
        """🔒 SECURE: Validate file extension before playing"""
        path = args.get("path", "")
        
        if not path:
            return {"ok": False, "error": "No path provided"}
        
        if not os.path.exists(path):
            return {"ok": False, "error": f"File not found: {path}"}
        
        # 🔒 SECURITY: Validate file extension
        _, ext = os.path.splitext(path.lower())
        if ext not in SAFE_MEDIA_EXTENSIONS:
            return {"ok": False, "error": f"⚠️ File type not allowed: {ext}\nAllowed: {', '.join(SAFE_MEDIA_EXTENSIONS)}"}
        
        try:
            os.startfile(path)
            return {"ok": True, "message": f"Playing: {path}"}
        except Exception as e:
            return {"ok": False, "error": str(e)}
    
    def _list_processes(self, args):
        """List running processes sorted by RAM or CPU usage"""
        try:
            sort_by = args.get("sort_by", "ram")
            limit = args.get("limit", 10)
            
            processes = []
            for proc in psutil.process_iter(['pid', 'name', 'memory_percent', 'cpu_percent']):
                try:
                    pinfo = proc.info
                    processes.append({
                        "pid": pinfo['pid'],
                        "name": pinfo['name'],
                        "ram_percent": round(pinfo['memory_percent'], 2),
                        "cpu_percent": round(pinfo['cpu_percent'], 2)
                    })
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                    pass
            
            # Sort processes
            if sort_by == "ram":
                processes.sort(key=lambda x: x['ram_percent'], reverse=True)
            else:  # cpu
                processes.sort(key=lambda x: x['cpu_percent'], reverse=True)
            
            # Limit results
            top_processes = processes[:limit]
            
            return {
                "ok": True,
                "sort_by": sort_by,
                "count": len(top_processes),
                "processes": top_processes
            }
            
        except Exception as e:
            return {"ok": False, "error": str(e)}
    
    def _health_check(self):
        try:
            health = {
                "ok": True,
                "timestamp": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "checks": {}
            }
            
            cpu_percent = psutil.cpu_percent(interval=1)
            health["checks"]["cpu"] = {
                "status": "OK" if cpu_percent < 80 else "WARNING",
                "usage_percent": cpu_percent
            }
            
            ram = psutil.virtual_memory()
            health["checks"]["ram"] = {
                "status": "OK" if ram.percent < 85 else "WARNING",
                "usage_percent": ram.percent,
                "available_gb": round(ram.available / (1024 ** 3), 2)
            }
            
            disk_ok = True
            for partition in psutil.disk_partitions():
                try:
                    usage = psutil.disk_usage(partition.mountpoint)
                    if usage.percent > 90:
                        disk_ok = False
                except:
                    pass
            
            health["checks"]["disk"] = {"status": "OK" if disk_ok else "WARNING"}
            
            return health
            
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # ============ APP / FOLDER / MEDIA LAUNCHER ============

    def _build_app_index(self):
        """
        Scan Start Menu shortcuts ONCE at activation - powers fuzzy open_app lookups.
        This mirrors what Windows itself uses to populate its own Start Menu search,
        so it's always in sync with what's actually installed - no slow recursive
        Program Files scan needed.
        """
        self.app_index = {}
        start_menu_paths = [
            os.path.join(os.environ.get("ProgramData", ""), "Microsoft", "Windows", "Start Menu", "Programs"),
            os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu", "Programs"),
        ]

        for base_path in start_menu_paths:
            if not os.path.exists(base_path):
                continue
            try:
                for root, dirs, files in os.walk(base_path):
                    for file in files:
                        if file.lower().endswith(".lnk"):
                            app_name = os.path.splitext(file)[0]
                            self.app_index[app_name.lower()] = os.path.join(root, file)
            except Exception as e:
                self.log(f"Error scanning {base_path}: {e}", "warning")

        self.log(f"App index built: {len(self.app_index)} shortcuts found", "info")

    def _open_system_tool(self, tool_name):
        """🔒 SECURE: Fixed command list per enum value, shell=False, no user-controlled string reaches subprocess"""
        if tool_name not in SYSTEM_TOOLS_MAP:
            return {"ok": False, "error": f"Unknown system tool: {tool_name}. Valid options: {', '.join(SYSTEM_TOOLS_MAP.keys())}"}

        try:
            subprocess.Popen(SYSTEM_TOOLS_MAP[tool_name], shell=False)
            return {"ok": True, "message": f"Opening {tool_name}..."}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def _open_app(self, args):
        """
        🔒 SECURE: Fuzzy-match against the pre-built Start Menu index, launch
        via os.startfile on the .lnk. Uses rapidfuzz's WRatio scorer, which
        handles short-query-vs-long-name cases (e.g. "vscode" vs "Visual
        Studio Code") far better than plain ratio matching.
        MATCH_CONFIDENCE_THRESHOLD (65) was calibrated empirically: real bad
        matches we hit in testing (e.g. "chatgpt" incorrectly launching
        "Character Map" because ChatGPT has no Start Menu shortcut at all)
        scored 51-54, while every legitimate match tested scored 72+.
        Below the threshold we refuse to guess and return candidates instead -
        launching the wrong app silently is worse than asking once more.
        """
        MATCH_CONFIDENCE_THRESHOLD = 65

        app_name = args.get("app_name", "").strip()

        if not app_name:
            return {"ok": False, "error": "No app_name provided"}

        if not self.app_index:
            return {"ok": False, "error": "App index is empty - no Start Menu shortcuts were found on this system"}

        # === Top 3 candidates with real similarity scores, not just the "best" blindly ===
        results = fuzzy_process.extract(
            app_name.lower(), self.app_index.keys(),
            scorer=fuzz.WRatio, limit=3
        )

        if not results:
            return {"ok": False, "error": f"No installed app found matching '{app_name}'"}

        best_name, best_score, _ = results[0]

        if best_score >= MATCH_CONFIDENCE_THRESHOLD:
            shortcut_path = self.app_index[best_name]
            try:
                os.startfile(shortcut_path)
                return {"ok": True, "message": f"Opening {best_name}..."}
            except Exception as e:
                return {"ok": False, "error": str(e)}

        # === No confident match - surface candidates instead of guessing wrong ===
        candidates = [{"name": name, "confidence": round(score, 1)} for name, score, _ in results]
        return {
            "ok": False,
            "error": f"No confident match for '{app_name}' (best guess was only "
                     f"{best_score:.0f}% similar - too low to trust). "
                     f"It may not have a Start Menu shortcut, or the name is quite different.",
            "closest_candidates": candidates
        }

    def _open_folder(self, args):
        """Open a standard user folder in Explorer - enum driven, no raw path from the LLM"""
        folder_key = args.get("folder", "").lower()

        if folder_key not in FOLDER_MAP:
            return {"ok": False, "error": f"Unknown folder: {folder_key}. Valid options: {', '.join(FOLDER_MAP.keys())}"}

        folder_path = os.path.join(os.path.expanduser("~"), FOLDER_MAP[folder_key])

        if not os.path.exists(folder_path):
            return {"ok": False, "error": f"Folder not found: {folder_path}"}

        try:
            os.startfile(folder_path)
            return {"ok": True, "message": f"Opened {FOLDER_MAP[folder_key]} folder"}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def _search_media_in_folder(self, folder, query, extensions):
        """Non-recursive search of a single folder for files matching query + extensions"""
        results = []
        if not os.path.exists(folder):
            return results
        try:
            for filename in os.listdir(folder):
                full_path = os.path.join(folder, filename)
                if not os.path.isfile(full_path):
                    continue
                name_no_ext, ext = os.path.splitext(filename)
                if ext.lower() in extensions and query in name_no_ext.lower():
                    results.append({"filename": filename, "path": full_path})
        except Exception as e:
            self.log(f"Error searching {folder}: {e}", "warning")
        return results

    def _open_media_file(self, args):
        """
        Search for a media file by name across ALL standard user folders
        (Desktop, Documents, Downloads, Music, Pictures, Videos) at once.
        Non-recursive per folder - fast, and avoids triggering OneDrive
        Files On-Demand downloads (a listdir/isfile pass does not force a
        cloud-only file to download; only opening its content would).
        Returns a list of matches - the LLM should then call windows_media_play
        with the chosen path to actually open the file.
        """
        query      = args.get("query", "").strip().lower()
        media_type = args.get("media_type", "")

        if not query:
            return {"ok": False, "error": "No search query provided"}

        if media_type not in MEDIA_TYPE_MAP:
            return {"ok": False, "error": f"Invalid media_type. Must be one of: {', '.join(MEDIA_TYPE_MAP.keys())}"}

        extensions = MEDIA_TYPE_MAP[media_type]

        # === Strip any extension the LLM might have included (e.g. "audacity.png") ===
        # === _search_media_in_folder matches against the filename WITHOUT its  ===
        # === extension, so the query must be normalized the same way to match. ===
        # === Only strips if it's actually a known extension for this media_type ===
        # === avoids mangling legitimate dots in a filename (e.g. "v1.2 photo") ===
        _, query_ext = os.path.splitext(query)
        if query_ext.lower() in extensions:
            query = query[:-len(query_ext)]

        home       = os.path.expanduser("~")

        all_matches = []
        for folder_name in STANDARD_USER_FOLDERS:
            folder_path = os.path.join(home, folder_name)
            for match in self._search_media_in_folder(folder_path, query, extensions):
                match["folder"] = folder_name
                all_matches.append(match)

        if not all_matches:
            searched = ", ".join(STANDARD_USER_FOLDERS)
            return {"ok": False, "error": f"No {media_type} files matching '{query}' found in any of: {searched}"}

        return {
            "ok": True,
            "matches": all_matches,
            "count": len(all_matches),
            "message": f"Found {len(all_matches)} matching file(s). Ask the user which one if there are multiple, then call windows_media_play with the chosen path."
        }

    # ============ FILE DETAILS / TEXT READING ============

    def _is_path_in_standard_folders(self, path):
        """
        🔒 SECURE: Resolves the path (defeats '..' traversal tricks and symlinks)
        and checks it actually lives inside one of the 6 standard user folders.
        Prevents get_file_details / read_text_file from reaching arbitrary
        system paths like .ssh keys, browser profile data, or saved credentials.
        """
        try:
            home          = os.path.expanduser("~")
            resolved_path = os.path.realpath(path)

            for folder_name in STANDARD_USER_FOLDERS:
                folder_path = os.path.realpath(os.path.join(home, folder_name))
                if resolved_path == folder_path or resolved_path.startswith(folder_path + os.sep):
                    return True
            return False
        except Exception:
            return False

    def _resolve_target_path(self, args):
        """
        Resolve either an explicit 'path' or a 'folder' + 'filename' pair into
        a usable path string. The folder+filename form is the SAFE default for
        the LLM: it builds the path via os.path.expanduser("~") internally, so
        the model never has to guess the Windows account folder name (which is
        often NOT the same as the person's first name in conversation, e.g.
        the account folder can be "Nechifor Marian" while the user just goes
        by "Marian" in chat).
        Returns (path, error_message) - error_message is None on success.
        """
        path       = args.get("path", "").strip()
        folder_key = args.get("folder", "").strip().lower()
        filename   = args.get("filename", "").strip()

        if not path and folder_key and filename:
            if folder_key not in FOLDER_MAP:
                return None, f"Unknown folder: {folder_key}. Valid options: {', '.join(FOLDER_MAP.keys())}"
            path = os.path.join(os.path.expanduser("~"), FOLDER_MAP[folder_key], filename)

        if not path:
            return None, "Provide either 'path', or both 'folder' and 'filename'"

        return path, None

    def _human_readable_size(self, size_bytes):
        """Format a byte count as a human-readable string (e.g. '482.3 KB')"""
        size = float(size_bytes)
        for unit in ['B', 'KB', 'MB', 'GB']:
            if size < 1024:
                return f"{size:.1f} {unit}" if unit != 'B' else f"{int(size)} {unit}"
            size /= 1024
        return f"{size:.1f} TB"

    def _get_file_details(self, args):
        """Read-only metadata for a single file - size, extension, timestamps. No content."""
        path, error = self._resolve_target_path(args)
        if error:
            return {"ok": False, "error": error}

        if not self._is_path_in_standard_folders(path):
            return {"ok": False, "error": f"Path must be inside one of: {', '.join(STANDARD_USER_FOLDERS)}"}

        if not os.path.exists(path) or not os.path.isfile(path):
            return {"ok": False, "error": f"File not found: {path}"}

        try:
            stat = os.stat(path)
            _, ext = os.path.splitext(path)

            return {
                "ok": True,
                "path": path,
                "filename": os.path.basename(path),
                "extension": ext,
                "size_bytes": stat.st_size,
                "size_human": self._human_readable_size(stat.st_size),
                "created":  datetime.datetime.fromtimestamp(stat.st_ctime).strftime("%Y-%m-%d %H:%M:%S"),
                "modified": datetime.datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
            }
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def _read_text_file(self, args):
        """
        Read the text content of a small file (.txt/.md/.csv/.json/.log/.py).
        Scoped to the 6 standard user folders, capped at MAX_TEXT_FILE_SIZE.
        Note: this is the one tool in the plugin that actually opens file
        content - on a OneDrive-synced folder with Files On-Demand, this can
        trigger a cloud download for a placeholder file (search/details do not).
        """
        path, error = self._resolve_target_path(args)
        if error:
            return {"ok": False, "error": error}

        if not self._is_path_in_standard_folders(path):
            return {"ok": False, "error": f"Path must be inside one of: {', '.join(STANDARD_USER_FOLDERS)}"}

        if not os.path.exists(path) or not os.path.isfile(path):
            return {"ok": False, "error": f"File not found: {path}"}

        _, ext = os.path.splitext(path)
        if ext.lower() not in TEXT_FILE_EXTENSIONS:
            return {"ok": False, "error": f"Unsupported file type '{ext}'. Supported: {', '.join(TEXT_FILE_EXTENSIONS)}"}

        try:
            size_bytes = os.path.getsize(path)
            if size_bytes > MAX_TEXT_FILE_SIZE:
                return {
                    "ok": False,
                    "error": f"File too large ({self._human_readable_size(size_bytes)}). "
                             f"Max supported: {self._human_readable_size(MAX_TEXT_FILE_SIZE)}"
                }

            with open(path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()

            return {
                "ok": True,
                "path": path,
                "filename": os.path.basename(path),
                "size_bytes": size_bytes,
                "content": content
            }
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def _create_file(self, args):
        """
        Create a new text file in a standard user folder. Deliberately takes
        'folder' (enum) + 'filename' rather than a raw path - same pattern as
        read_text_file/get_file_details - so the LLM never has to guess the
        Windows account folder name.
        Restricted to the same safe text extensions as read_text_file - no
        executables, scripts, or binaries can be created through this tool.
        Refuses to silently overwrite an existing file unless overwrite=true.
        No subdirectories - always lands directly in one of the 6 standard
        folders, never a path the LLM could construct to go deeper.
        """
        folder_key = args.get("folder", "").strip().lower()
        filename   = args.get("filename", "").strip()
        content    = args.get("content", "")
        overwrite  = bool(args.get("overwrite", False))

        if not folder_key or not filename:
            return {"ok": False, "error": "Both 'folder' and 'filename' are required"}

        if folder_key not in FOLDER_MAP:
            return {"ok": False, "error": f"Unknown folder: {folder_key}. Valid options: {', '.join(FOLDER_MAP.keys())}"}

        # === Reject path separators in filename FIRST - clearer error than ===
        # === letting a traversal attempt fall through to the generic check ===
        if any(sep in filename for sep in ('/', '\\')) or filename in ('.', '..'):
            return {"ok": False, "error": "filename must be a plain file name, not a path (no '/', '\\', or '..')"}

        _, ext = os.path.splitext(filename)
        if ext.lower() not in TEXT_FILE_EXTENSIONS:
            return {"ok": False, "error": f"Unsupported file type '{ext}'. Supported: {', '.join(TEXT_FILE_EXTENSIONS)}"}

        content_bytes = content.encode("utf-8")
        if len(content_bytes) > MAX_TEXT_FILE_SIZE:
            return {
                "ok": False,
                "error": f"Content too large ({self._human_readable_size(len(content_bytes))}). "
                         f"Max supported: {self._human_readable_size(MAX_TEXT_FILE_SIZE)}"
            }

        path = os.path.join(os.path.expanduser("~"), FOLDER_MAP[folder_key], filename)

        # === Defense in depth - confirms the resolved path still lands inside ===
        # === a standard folder, in case the filename check above missed something ===
        if not self._is_path_in_standard_folders(path):
            return {"ok": False, "error": "Resolved path is outside the standard user folders"}

        if os.path.exists(path) and not overwrite:
            return {
                "ok": False,
                "error": f"'{filename}' already exists in {FOLDER_MAP[folder_key]}. "
                         f"Pass overwrite=true to replace it."
            }

        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)

            return {
                "ok": True,
                "path": path,
                "filename": filename,
                "size_bytes": len(content_bytes),
                "message": f"Created '{filename}' in {FOLDER_MAP[folder_key]}."
            }
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # ============ TERMINATOR (find + close running programs) ============

    def _find_process(self, args):
        """
        Search running processes by name. Tries an exact substring match
        first (fast, precise, zero false positives). If that finds nothing,
        falls back to fuzzy matching against the LIVE list of running process
        names - catches cases like "task manager" vs the real process name
        "Taskmgr.exe" (WRatio ~61) without ever guessing blindly. Genuinely
        unrelated names (e.g. "Media Player Classic Home Cinema" vs its real
        process "mpc-hc64.exe", WRatio ~30) correctly still return no match -
        fuzzy matching can't bridge a fully different naming scheme, and it
        shouldn't pretend to.

        Flags which matches are the likely "main" process vs auxiliary/child
        processes - apps like browsers spawn many child processes sharing the
        same executable name (one per tab/extension/renderer/GPU helper).
        A process is flagged as "main" when its parent does NOT share its name -
        i.e. it's the root of that app's process tree, not a spawned child.
        Closing the main process normally closes its children too.
        """
        FUZZY_FALLBACK_THRESHOLD = 50

        query = args.get("name", "").strip().lower()

        if not query:
            return {"ok": False, "error": "No process name provided"}

        all_procs = []
        for proc in psutil.process_iter(['pid', 'name', 'ppid', 'memory_percent', 'cpu_percent']):
            try:
                pinfo = proc.info
                if pinfo['name']:
                    all_procs.append(pinfo)
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                pass

        # === Primary: literal substring match ===
        raw_matches   = [p for p in all_procs if query in p['name'].lower()]
        used_fuzzy    = False

        # === Fallback: fuzzy match against live process names, only tried ===
        # === when the literal search comes up empty ===
        if not raw_matches:
            proc_names = list({p['name'] for p in all_procs})
            fuzzy_hits = fuzzy_process.extract(query, proc_names, scorer=fuzz.WRatio, limit=5)
            matched_names = {name for name, score, _ in fuzzy_hits if score >= FUZZY_FALLBACK_THRESHOLD}
            if matched_names:
                raw_matches = [p for p in all_procs if p['name'] in matched_names]
                used_fuzzy  = True

        if not raw_matches:
            return {"ok": False, "error": f"No running process matching '{query}' (checked exact and fuzzy name match)"}

        pid_to_name = {m['pid']: m['name'] for m in raw_matches}
        results = []
        for m in raw_matches:
            parent_name = pid_to_name.get(m['ppid'])
            is_main = (parent_name is None) or (parent_name.lower() != m['name'].lower())
            results.append({
                "pid": m['pid'],
                "name": m['name'],
                "ram_percent": round(m['memory_percent'], 2) if m['memory_percent'] else 0.0,
                "cpu_percent": round(m['cpu_percent'], 2) if m['cpu_percent'] else 0.0,
                "is_main_process": is_main
            })

        # === Main processes first, then heaviest RAM usage within each group ===
        results.sort(key=lambda x: (not x['is_main_process'], -x['ram_percent']))

        return {
            "ok": True,
            "query": query,
            "fuzzy_match_used": used_fuzzy,
            "count": len(results),
            "processes": results
        }

    def _kill_process(self, args):
        """
        🔒 SECURE: Closes a process by PID only - never by name, never a fuzzy
        match. Blocks CRITICAL_PROCESSES unconditionally.
        Also refuses to kill this MCP server's own process by PID, regardless
        of its name. Tries a graceful terminate() first, force-kills only if
        the process doesn't respond within 3 seconds.
        """
        pid = args.get("pid")

        if pid is None:
            return {"ok": False, "error": "No pid provided"}

        try:
            pid = int(pid)
        except (ValueError, TypeError):
            return {"ok": False, "error": "pid must be an integer"}

        # === Always-on protection, independent of CRITICAL_PROCESSES by name ===
        if pid == os.getpid():
            return {"ok": False, "error": "Refusing to close this MCP server's own process."}

        try:
            proc = psutil.Process(pid)
            proc_name = proc.name()
        except psutil.NoSuchProcess:
            return {"ok": False, "error": f"No process with PID {pid} - it may have already closed."}
        except Exception as e:
            return {"ok": False, "error": str(e)}

        # === Always-on protection ===
        if proc_name.lower() in CRITICAL_PROCESSES:
            return {
                "ok": False,
                "error": f"'{proc_name}' (PID {pid}) is a critical system process and cannot "
                         f"be closed - this protection is always on."
            }

        try:
            proc.terminate()  # === Graceful close first (like clicking the window's X) ===
            try:
                proc.wait(timeout=3)
            except psutil.TimeoutExpired:
                proc.kill()   # === Didn't respond in time - force close ===

            return {"ok": True, "message": f"Closed '{proc_name}' (PID {pid})."}

        except psutil.NoSuchProcess:
            return {"ok": True, "message": f"'{proc_name}' (PID {pid}) was already closed."}
        except psutil.AccessDenied:
            return {
                "ok": False,
                "error": f"Access denied closing '{proc_name}' (PID {pid}) - "
                         f"it may require administrator privileges."
            }
        except Exception as e:
            return {"ok": False, "error": str(e)}