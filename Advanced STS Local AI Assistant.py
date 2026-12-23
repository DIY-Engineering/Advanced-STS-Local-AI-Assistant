import os
import subprocess
import tempfile
import threading
import time
import numpy as np
import pyaudio
import wave
import emoji
import torch
import glob
import gc
import traceback
import requests
import json
from datetime import datetime
import logging
import contextlib
import re
import logging.handlers
from faster_whisper import WhisperModel
from TTS.api import TTS
from TTS.utils.manage import ModelManager
from TTS.tts.configs.xtts_config import XttsConfig  
from TTS.tts.models.xtts import Xtts  
import queue
import sys
import shutil
import psutil
from sentence_transformers import SentenceTransformer
import chromadb
from chromadb.config import Settings 

from PyQt5.QtWidgets import (QApplication, QMainWindow, QWidget, QLabel, QComboBox, 
                             QPushButton, QTextEdit, QSlider, QRadioButton, QLineEdit,
                             QGroupBox, QFileDialog, QMessageBox, QButtonGroup, QDialog)
from PyQt5.QtCore import Qt, pyqtSignal, QObject, QTimer, QThread
from PyQt5.QtGui import QFont, QPalette, QColor, QPixmap, QPainter, QBrush, QTextCursor, QPen

# === AEC libraries (optional — without them Real Talk works only with headphones) ===
try:
    from pywebrtc_audio import AudioProcessor as WebRTCAudioProcessor   # === WebRTC AEC3: pip install pywebrtc-audio ===
    import soxr                                                           # === Streaming resampler 24 kHz -> 16 kHz: pip install soxr ===
    AEC_LIBS_AVAILABLE = True
except ImportError:
    AEC_LIBS_AVAILABLE = False

# === Fix encoding for console ===
sys.stdout.reconfigure(encoding='utf-8')
sys.stderr.reconfigure(encoding='utf-8')

# ====== FOLDER STRUCTURE ======
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

def create_folder_structure():
    """
    Creates all required folders at startup if they don't already exist.
    This ensures the project structure is always intact, regardless of
    where the script is run from or if folders were accidentally deleted.
    """
    folders = [
        "Chat History",
        "Coqui TTS",
        os.path.join("Coqui TTS", "Models"),
        os.path.join("Coqui TTS", "Samples"),
        "Debug Logs",
        "Dependencies",
        "Graphics",
        "MCP Server",
        "MCP Skills",
        os.path.join("MCP Server", "Graphics"),
        os.path.join("MCP Server", "Plugins"),
        "Profiles",
        "RAG Embedder",
        os.path.join("RAG Embedder", "MiniLM-L6-v2"),
        "RAG Vector Database",
        "Silero VAD",
        os.path.join("Silero VAD", "Models"),
        "System Prompt",
        "Whisper STT",
        os.path.join("Whisper STT", "Models"),
        os.path.join("Whisper STT", "Models", "tiny"),
        os.path.join("Whisper STT", "Models", "base"),
        os.path.join("Whisper STT", "Models", "small"),
        os.path.join("Whisper STT", "Models", "medium"),
        os.path.join("Whisper STT", "Models", "large-v3"),
    ]

    created = 0
    for folder in folders:
        full_path = os.path.join(BASE_DIR, folder)
        if not os.path.exists(full_path):
            os.makedirs(full_path, exist_ok=True)
            created += 1

    return created

# === Create all folders at startup ===
_created = create_folder_structure()

# ====== GLOBAL CONFIG ======
MCP_SERVER_DIR     = os.path.join(BASE_DIR, "MCP Server")
MCP_SERVER_FILE    = os.path.join(MCP_SERVER_DIR, "MCP Server.py")
LOG_DIR            = os.path.join(BASE_DIR, "Debug Logs")
PROMPTS_DIR        = os.path.join(BASE_DIR, "System Prompt")
HISTORY_DIR        = os.path.join(BASE_DIR, "Chat History")
CHAT_LOG           = os.path.join(HISTORY_DIR, "Jarvis.txt") # === Jarvis is the Default Profile with hardcoded settings ===
SETTINGS_DIR       = os.path.join(BASE_DIR, "Profiles")
COQUI_MODELS_DIR   = os.path.join(BASE_DIR, "Coqui TTS", "Models")
COQUI_SAMPLES_DIR  = os.path.join(BASE_DIR, "Coqui TTS", "Samples")
WHISPER_MODELS_DIR = os.path.join(BASE_DIR, "Whisper STT", "Models")
GRAPHICS_DIR       = os.path.join(BASE_DIR, "Graphics")
RAG_EMBEDDER_DIR   = os.path.join(BASE_DIR, "RAG Embedder", "MiniLM-L6-v2")
RAG_DATABASE_DIR   = os.path.join(BASE_DIR, "RAG Vector Database")

# ====== VAD CONFIG ======
CHUNK                    = 512
FORMAT                   = pyaudio.paInt16
CHANNELS                 = 1
RATE                     = 16000
VAD_THRESHOLD            = 0.5
VAD_WINDOW_SIZE          = 512
VAD_MIN_SPEECH_DURATION  = 0.5
VAD_MIN_SILENCE_DURATION = 0.5

# ====== AEC CONFIG (Acoustic Echo Cancellation — lets Real Talk work on speakers) ======
AEC_ENABLED                = True    # === Master switch. Active only while Real Talk is On. Needs: pip install pywebrtc-audio soxr ===
AEC_FRAME_SAMPLES          = 160     # === WebRTC works on 10 ms frames: 160 samples @ 16 kHz — do not change ===
AEC_STREAM_DELAY_MS        = 0       # === Speaker->mic delay hint. 0 = AEC3 estimates it itself; set_output_latency() may raise this at runtime ===
AEC_REFERENCE_RATE         = 24000   # === Sample rate of the TTS audio written to the speakers (resampled to RATE for the AEC) ===
AEC_REFERENCE_RING_SEC     = 8.0     # === Length of the reference timeline buffer (headroom for capture stalls + driver buffering) ===
AEC_REANCHOR_TOLERANCE_SEC = 0.05    # === If TTS playback falls behind the mic clock by more than this (underrun), the reference is re-anchored (0.20 lost up to 9 s of reference in lag tests) ===
AEC_STATS_FAR_MIN_RMS      = 50      # === A 10 ms frame counts as "TTS playing" in the echo-reduction log when the reference RMS (int16 units) is above this ===
AEC_STATS_MIN_SEC          = 0.5     # === Minimum measured TTS time (reference playing) before the echo-reduction line is logged ===
BARGE_IN_MIN_CHUNKS        = 3       # === Consecutive VAD chunks (32 ms each) above threshold needed to interrupt the TTS (1 = instant, the old behaviour) ===
BARGE_IN_VAD_THRESHOLD     = 0.5     # === Barge-in needs VAD probability above max(VAD slider, this) WHILE the AEC is active (measured: voice detection 47.7% at 0.5 vs 52.8% at 0.2, so little is lost) ===
MIC_BACKLOG_WARN_MS        = 150     # === Warn (max once per 5 s) when the capture loop is this far behind real time (GPU busy?) ===

# ====== TTS PLAYBACK CONFIG ======
TTS_STALL_TIMEOUT_SEC    = 10     # === Playback is aborted only if NO audio chunk was written for this long (no total time limit) ===
TTS_WAIT_POLL_SEC        = 0.25   # === Polling interval while waiting for playback / completion ===
TTS_MIC_RESUME_DELAY_SEC = 0.18   # === Safety margin after playback ends, before the microphone is resumed (Standard Mode) ===

# ====== LLM CONTEXT CONFIG (recent conversation + RAG memory injected on every LLM query) ======
RECENT_CONTEXT_PAIRS  = 32     # === Recent User->Assistant pairs injected into the system prompt (32 pairs = 64 messages) ===
RECENT_MSG_MAX_CHARS  = 1000   # === Max characters kept per recent message (User or Assistant) ===
RAG_TOP_K             = 4      # === RAG message budget: RAG_TOP_K // 2 semantic pairs are injected ===
RAG_DOC_MAX_CHARS     = 1000   # === Max characters kept per RAG message ===
RAG_CONTEXT_MAX_CHARS = 4500   # === Hard cap for the whole RAG block (2 pairs x 2 messages x ~1000 chars + labels) ===
CONTEXT_STRIP_RE      = re.compile(r"[^\w\s,.!?\-'\":/\\(){}\[\]]", re.UNICODE)    # === Characters kept when cleaning messages for the LLM context — everything else (emoji, symbols) is stripped ===


def count_context_messages(context):
    """Count the real pairs/messages in a context string made of 'User: ...' / 'Assistant: ...' lines."""
    if not context:
        return 0, 0
    lines = [line for line in context.split("\n") if line.strip()]
    pairs = sum(1 for line in lines if line.startswith("User: "))
    return pairs, len(lines)

# ====== LOGGING CONFIG (needs LOG_DIR above; must run before the first logging call) ======
class Utf8StreamHandler(logging.StreamHandler):
    def __init__(self, stream=None):
        super().__init__(stream)
        if stream is None:
            self.stream = sys.stdout

logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(os.path.join(LOG_DIR, "Debug Log.txt"), mode='w', encoding="utf-8"),
        Utf8StreamHandler()
    ]
)

# === Third-party libraries log through the same root logger — quiet the chatty ones ===
for noisy_logger in ("sentence_transformers", "chromadb", "urllib3"):
    logging.getLogger(noisy_logger).setLevel(logging.WARNING)

ModelManager.models_dir = COQUI_MODELS_DIR
logging.info(f"✅ Folder Structure Initialized — {_created} New Folder(s) Created")
logging.info(f"✅ Coqui TTS Models Will Be Stored In: {COQUI_MODELS_DIR}")

# ====== CSS STYLES ======
SCROLLBAR_STYLE = """
    QScrollBar:vertical {
        border: none;
        background: #191919;
        width: 6px;
        margin: 0px 0px 0px 0px;
        border-radius: 3px;
    }
    QScrollBar::handle:vertical {
        background: #555555;
        min-height: 20px;
        border-radius: 5px;
    }
    QScrollBar::handle:vertical:hover {
        background: #787878;
    }
    QScrollBar::add-line:vertical {
        height: 0px;
        subcontrol-position: bottom;
        subcontrol-origin: margin;
    }
    QScrollBar::sub-line:vertical {
        height: 0px;
        subcontrol-position: top;
        subcontrol-origin: margin;
    }
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
        background: none;
    }
"""

class LogEmitter(QObject):
    log_signal = pyqtSignal(str, str)

class VUMeter(QWidget):
    """Vintage Style VU-Meter with 14 LED"""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.level = 0
        self.segment_width = 20
        self.segment_height = 10
        self.gap = 2
        self.num_segments = 14
        self.setMinimumSize(self.num_segments * (self.segment_width + self.gap), self.segment_height)
        
    def set_level(self, level):
        """Set VU-Meter Level (0-14)"""
        self.level = min(max(int(level), 0), 14)
        self.update()
    
    def paintEvent(self, event):
        """Draws VU-Meter Segments - Vintage LED Style"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, False)  # === Antialiass off for a crisper look ===
        
        for i in range(self.num_segments):
            x = i * (self.segment_width + self.gap)
            
            # === Determines color based on level and position ===
            if i < self.level:
                if i < 10:
                    color = QColor("#00FF00")  # Green
                elif i < 12:
                    color = QColor("#FFFF00")  # Yellow
                else:
                    color = QColor("#FF0000")  # Red
            else:
                color = QColor("#0A0A0A")  # Black (off) - Darker
            
            # === Draw the segment with a solid white frame ===
            painter.setPen(QPen(QColor("#FFFFFF"), 1, Qt.SolidLine))  # === Solid 1 pixel white frame ===
            painter.setBrush(QBrush(color, Qt.SolidPattern))  # === Fill solid ===
            painter.drawRect(x, 0, self.segment_width, self.segment_height)

class SystemMonitorWorker(QObject):
    """
    Worker thread for system resource monitoring.
    Runs independently from GUI thread — emits metrics via signal every 0.5s.
    GPU is queried every 4th tick (~2s) to avoid blocking on nvidia-smi.
    """
    metrics_ready = pyqtSignal(float, float, float, float, float, float)
    # args: cpu_percent, sram_percent, sram_total_gb,
    #       gpu_util, vram_percent, vram_total_gb

    def __init__(self):
        super().__init__()
        self._running = False
        self._tick = 0

        # === nvidia-smi availability — checked once, GPU metrics disabled if missing ===
        self._smi_available = shutil.which('nvidia-smi') is not None
        self._smi_warned    = False
        if not self._smi_available:
            logging.info("nvidia-smi not found — GPU metrics disabled")

        # === Cached GPU values — updated every 4th tick ===
        self._gpu_util     = -1.0   # -1 = N/A
        self._vram_percent = -1.0
        self._vram_total   = -1.0

    @staticmethod
    def _parse_nvidia_smi(output):
        """
        Parses 'utilization.gpu,memory.used,memory.total' CSV (nounits) — uses the FIRST line (GPU 0).
        Returns (gpu_util_percent, vram_percent, vram_total_mb). Raises ValueError on unusable output
        (empty output, too few fields, '[N/A]' / '[Not Supported]' values).
        """
        lines = [ln.strip() for ln in output.strip().splitlines() if ln.strip()]
        if not lines:
            raise ValueError("empty nvidia-smi output")
        parts = [p.strip() for p in lines[0].split(',')]
        if len(parts) < 3:
            raise ValueError(f"unexpected nvidia-smi line: {lines[0]!r}")
        gpu_util, vram_used, vram_total = (float(p) for p in parts[:3])
        vram_percent = (vram_used / vram_total * 100) if vram_total > 0 else 0.0
        return gpu_util, vram_percent, vram_total

    def start_monitoring(self):
        """Entry point — called by QThread.started signal"""
        self._running = True
        while self._running:
            try:
                # ====== CPU & RAM — every tick (0.5s) ======
                cpu_percent   = psutil.cpu_percent(interval=None)
                ram           = psutil.virtual_memory()
                sram_percent  = ram.percent
                sram_total_gb = ram.total / (1024 ** 3)

                # ====== GPU — every 4th tick (~2s) ======
                self._tick += 1
                if self._tick >= 4:
                    self._tick = 0
                    if self._smi_available:
                        try:
                            output = subprocess.check_output(
                                ['nvidia-smi', '-i', '0',
                                 '--query-gpu=utilization.gpu,memory.used,memory.total',
                                 '--format=csv,noheader,nounits'],
                                timeout=2
                            ).decode(errors="replace")
                            gpu_util, vram_percent, vram_total_mb = self._parse_nvidia_smi(output)
                            self._gpu_util     = gpu_util
                            self._vram_percent = vram_percent
                            self._vram_total   = vram_total_mb / 1024  # MB → GB
                            self._smi_warned   = False
                        except subprocess.TimeoutExpired:
                            pass   # === GPU busy (e.g. XTTS generating) — keep the cached values, try again on the next tick ===
                        except Exception as e:
                            # === Keep previous cached values, log only once per failure streak ===
                            if not self._smi_warned:
                                logging.warning(f"nvidia-smi query failed: {type(e).__name__}: {e}")
                                self._smi_warned = True

                self.metrics_ready.emit(
                    cpu_percent, sram_percent, sram_total_gb,
                    self._gpu_util, self._vram_percent, self._vram_total
                )

            except Exception as e:
                logging.error(f"SystemMonitorWorker error: {e}")

            time.sleep(0.5)

    def stop(self):
        self._running = False


class ProfileFrame(QWidget):
    """
    Custom widget — displays profile image inside a rounded frame.
    Frame: 64x64px, 2px white border, 10px corner radius.
    Image is drawn centered inside the frame with alpha transparency preserved.
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(64, 64)
        self._pixmap = None

    def set_pixmap(self, pixmap):
        """Set the image to display — pass None to clear"""
        self._pixmap = pixmap
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        # === Draw rounded frame ===
        from PyQt5.QtGui import QPainterPath
        border    = 2
        radius    = 10
        rect      = self.rect().adjusted(border, border, -border, -border)

        # === Frame border ===
        pen = QPen(QColor("#FFFFFF"), border)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(rect, radius, radius)

        # === Draw image clipped to rounded rect ===
        if self._pixmap and not self._pixmap.isNull():
            path = QPainterPath()
            path.addRoundedRect(
                rect.x() + 1, rect.y() + 1,
                rect.width() - 2, rect.height() - 2,
                radius - 1, radius - 1
            )
            painter.setClipPath(path)
            img_rect = rect.adjusted(1, 1, -1, -1)
            scaled = self._pixmap.scaled(
                img_rect.width(), img_rect.height(),
                Qt.KeepAspectRatioByExpanding,
                Qt.SmoothTransformation
            )
            # === Center image in frame ===
            x = img_rect.x() + (img_rect.width()  - scaled.width())  // 2
            y = img_rect.y() + (img_rect.height() - scaled.height()) // 2
            painter.drawPixmap(x, y, scaled)


class RefreshableComboBox(QComboBox):
    """QComboBox calls refresh function when open"""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.refresh_callback = None

    def set_refresh_callback(self, callback):
        self.refresh_callback = callback

    def showPopup(self):
        if self.refresh_callback:
            # === Call refresh function before opening menu ===
            self.refresh_callback()
        super().showPopup()

class TextHandler(logging.Handler):
    def __init__(self, text_widget, emitter):
        super().__init__()
        self.text_widget = text_widget
        self.emitter = emitter

    def emit(self, record):
        try:
            msg = self.format(record)
            self.emitter.log_signal.emit(msg, record.levelname)
        except Exception as e:
            print(f"Error in TextHandler: {str(e)}")

class ProfileManager:
    """
    ProfileManager — Profile JSON I/O and path management
    Pure file I/O — no GUI widgets, no dialogs
    GUI dialogs (QMessageBox/QFileDialog) and widget reads stay in AIAssistantGUI
    """

    RESERVED_PROFILE_NAMES = {"Jarvis"}

    def __init__(self, settings_dir, history_dir, rag_database_dir):
        self.settings_dir     = settings_dir
        self.history_dir      = history_dir
        self.rag_database_dir = rag_database_dir

    # ===================
    # === PROFILE I/O ===
    # ===================

    def save_profile(self, file_path, settings_dict):
        """Write settings dict as JSON to file_path."""
        with open(file_path, 'w', encoding='utf-8') as f:
            json.dump(settings_dict, f, indent=2, ensure_ascii=False)
        logging.info(f"✅ Settings Saved To {file_path}")

    def load_profile(self, file_path):
        """Read settings dict from JSON file_path. Returns None on failure."""
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception as e:
            logging.error(f"Error loading profile '{file_path}': {str(e)}")
            return None

    def list_profiles(self):
        """Return list of available profile names (without .json extension)."""
        try:
            if not os.path.exists(self.settings_dir):
                return []
            files = [f for f in os.listdir(self.settings_dir) if f.endswith('.json')]
            return [os.path.splitext(f)[0] for f in files]
        except Exception as e:
            logging.error(f"Error listing profiles: {str(e)}")
            return []

    def is_reserved_name(self, name):
        """Check if a profile name is reserved (e.g. 'Jarvis')."""
        return name in self.RESERVED_PROFILE_NAMES

    def validate_profile_name(self, file_path):
        """Returns True if profile name (from file_path) is NOT reserved."""
        name = os.path.splitext(os.path.basename(file_path))[0]
        return not self.is_reserved_name(name)

    # ====================
    # === PATH HELPERS ===
    # ====================

    def get_chat_log_path(self, profile_name):
        """Return chat log .txt path for a given profile."""
        return os.path.join(self.history_dir, f"{profile_name}.txt")

    def get_rag_dir_path(self, profile_name):
        """Return RAG database directory path for a given profile."""
        return os.path.join(self.rag_database_dir, profile_name)

    def ensure_profile_directories(self, profile_name):
        """Create chat history and RAG directories for a profile if missing."""
        os.makedirs(self.history_dir, exist_ok=True)
        rag_dir = self.get_rag_dir_path(profile_name)
        os.makedirs(rag_dir, exist_ok=True)
        return rag_dir

    def delete_profile(self, profile_name):
        """Delete a profile's JSON file. Returns True on success."""
        if self.is_reserved_name(profile_name):
            logging.warning(f"Cannot delete reserved profile: {profile_name}")
            return False
        try:
            file_path = os.path.join(self.settings_dir, f"{profile_name}.json")
            if os.path.exists(file_path):
                os.remove(file_path)
                logging.info(f"✅ Profile Deleted: {profile_name}")
                return True
            return False
        except Exception as e:
            logging.error(f"Error deleting profile '{profile_name}': {str(e)}")
            return False

    # =========================
    # === CHAT LOG PARSING ===
    # =========================

    def is_timestamp_line(self, line):
        """Check if line begins with a valid timestamp (YYYY-MM-DD HH:MM:SS)."""
        pattern = r'^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} '
        return bool(re.match(pattern, line))

    def parse_chat_file(self, lines):
        """
        Parses a list of chat log lines into a list of message dicts.
        Single source of truth for chat log parsing — pure function, no GUI dependency.
        Only User/Assistant entries are returned — any other role (e.g. old MCP entries in existing logs) is skipped.

        Args:
            lines: readlines() output from a chat log file
        Returns:
            List of message dicts, sorted chronologically
        """
        valid_roles = ["User", "Assistant"]
        messages = []
        i = 0

        while i < len(lines):
            line = lines[i].strip()

            if not line:
                i += 1
                continue

            if self.is_timestamp_line(line):
                try:
                    parts = line.split(" ", 2)
                    if len(parts) >= 3:
                        timestamp = f"{parts[0]} {parts[1]}"
                        rest = parts[2]

                        if ": " in rest:
                            role, text = rest.split(": ", 1)

                            if role in valid_roles:
                                full_text = text
                                i += 1

                                # === Accumulate continuation lines ===
                                while i < len(lines):
                                    next_line = lines[i]
                                    if next_line.strip() and self.is_timestamp_line(next_line.strip()):
                                        break
                                    full_text += "\n" + next_line.rstrip()
                                    i += 1

                                full_text = full_text.strip()

                                messages.append({"timestamp": timestamp, "role": role, "text": full_text})
                                continue

                except Exception as e:
                    logging.warning(f"Skipping malformed line: {line[:50]}... Error: {e}")

            i += 1

        messages.sort(key=lambda x: x.get('timestamp', ''))
        return messages


class RAGManager:
    """
    RAGManager — ChromaDB + MiniLM-L6-v2 Semantic Memory
    Handles: indexing, semantic search, recent conversation context
    Decoupled from GUI via callbacks and config_getter
    """

    def __init__(self, show_warning_signal, get_chat_history, config_getter):
        """
        Args:
            show_warning_signal : pyqtSignal(str, str) — thread-safe warning dialog
            get_chat_history    : callable() -> list — returns current chat_history
            config_getter       : callable() -> dict — rag_memory_enabled, current_rag_dir
        """
        # === Callbacks ===
        self.show_warning    = show_warning_signal
        self.get_chat_history = get_chat_history
        self.get_config      = config_getter

        # === Internal state ===
        self.rag_embedder    = None
        self.rag_client      = None
        self.rag_collection  = None

        # === Threading ===
        self.rag_queue       = queue.Queue()
        self.rag_event       = threading.Event()
        self.rag_thread      = None

    # ==================
    # === PUBLIC API ===
    # ==================

    def start(self):
        """Initialize RAG system and start worker thread."""
        self.init_rag_system()
        self.rag_thread = threading.Thread(target=self.rag_worker, daemon=True)
        self.rag_thread.start()
        logging.info("✅ RAG Worker Thread Started.")

    def stop(self):
        """Graceful shutdown — signal worker thread to exit."""
        self.rag_event.set()
        self.rag_queue.put(None)

    def index_message(self, role, text, timestamp):
        """Queue a message for async indexing into ChromaDB."""
        self.rag_queue.put((role, text, timestamp))

    def switch_profile(self, new_rag_dir):
        """
        Switch RAG database to a different profile directory.
        Closes current client and reinitializes pointing to new path.
        """
        try:
            self.rag_collection = None
            self.rag_client     = None
            gc.collect()

            self.rag_client = chromadb.PersistentClient(
                path=new_rag_dir,
                settings=Settings(anonymized_telemetry=False, allow_reset=True)
            )
            self.rag_collection = self.rag_client.get_or_create_collection(
                name="chat_memory",
                metadata={"hnsw:space": "cosine"}
            )
            self._cleanup_orphaned_rag_folders(new_rag_dir)
            logging.info(f"✅ RAG Reinitialized → '{new_rag_dir}' → Docs: {self.rag_collection.count()}")

        except Exception as e:
            logging.error(f"RAG reinit error: {str(e)}")
            self.show_warning.emit("RAG Warning",
                f"RAG could not be reinitialized:\n{str(e)}")

    def document_count(self):
        """Return current number of documents in the RAG collection (0 if unavailable)."""
        try:
            return self.rag_collection.count() if self.rag_collection else 0
        except Exception:
            return 0

    def is_ready(self):
        """Return True if embedder + collection are both initialized."""
        return bool(self.rag_embedder and self.rag_collection is not None)

    def rebuild(self, chat_history=None):
        """
        Rebuild RAG database from chat history (User/Assistant messages only).
        Args:
            chat_history : list | None — defaults to self.get_chat_history() if not provided
        Returns: int — number of messages queued for indexing
        """
        try:
            if not self.rag_client:
                logging.warning("RAG client not initialized — cannot rebuild.")
                return 0

            allowed_roles = {"User", "Assistant"}

            # === Clear existing documents ===
            self.rag_collection = self.rag_client.get_or_create_collection(
                name="chat_memory",
                metadata={"hnsw:space": "cosine"}
            )
            existing = self.rag_collection.get()
            existing_ids = existing.get('ids', [])
            if existing_ids:
                self.rag_collection.delete(ids=existing_ids)
                logging.info(f"✅ Cleared {len(existing_ids)} Existing Documents")

            history = chat_history if chat_history is not None else self.get_chat_history()
            count = 0
            for entry in history:
                role      = entry.get("role", "")
                text      = entry.get("text", "").strip()
                timestamp = entry.get("timestamp", "")
                if role in allowed_roles and text:
                    self.index_message(role, text, timestamp)
                    count += 1

            logging.info(f"✅ RAG Rebuild Queued: {count} Messages")
            return count

        except Exception as e:
            logging.error(f"RAG rebuild error: {str(e)}")
            return 0

    def release_for_move(self):
        """
        Stop worker + release all ChromaDB file handles (client.reset()).
        Used before moving/deleting the RAG directory on disk (profile rename).
        Caller is responsible for restarting via start_worker() after the move.
        """
        # === Stop RAG worker thread ===
        if self.rag_thread and self.rag_thread.is_alive():
            self.rag_queue.put(None)
            self.rag_thread.join(timeout=2)
            logging.info("✅ RAG Worker Thread Stopped.")

        # === client.reset() — explicitly releases ALL file handles (mmap + SQLite WAL) ===
        # === This is the only reliable way to unlock chroma.sqlite3 and HNSW .bin files on Windows ===
        try:
            if self.rag_client is not None:
                self.rag_client.reset()
                logging.info("✅ ChromaDB Reset() Called → All File Handles Released.")
        except Exception as e:
            logging.error(f"Error during ChromaDB reset: {str(e)}")
        finally:
            self.rag_collection = None
            self.rag_client     = None
            gc.collect()
            time.sleep(0.3)
            logging.info("✅ ChromaDB Client Closed.")

    def start_worker(self):
        """Restart the RAG worker thread (after release_for_move + switch_profile)."""
        self.rag_event.clear()
        self.rag_thread = threading.Thread(target=self.rag_worker, daemon=True)
        self.rag_thread.start()
        logging.info("✅ RAG Worker Thread Restarted.")

    def clear(self):
        """
        Full RAG reset — stops worker, deletes + recreates collection,
        VACUUMs the SQLite file to reclaim disk space, restarts worker.
        Used by 'Clear Chat History' — encapsulates ChromaDB internals
        so GUI never touches rag_client / rag_collection directly.
        """
        cfg = self.get_config()
        current_rag_dir = cfg["current_rag_dir"]

        # === 1. Stop RAG worker thread — it holds a lock on chroma.sqlite3 ===
        try:
            if self.rag_thread and self.rag_thread.is_alive():
                self.rag_queue.put(None)
                self.rag_thread.join(timeout=2)
                logging.info("✅ RAG Worker Thread Stopped.")
        except Exception as e:
            logging.error(f"Error stopping RAG thread: {str(e)}")

        # === 2. Delete + recreate collection + explicit VACUUM ===
        # === ChromaDB holds a SQLite connection pool for the entire process lifetime. ===
        # === shutil.rmtree() will always fail with WinError 32 while the process runs. ===
        # === We delete the collection, recreate it fresh, then run VACUUM directly on ===
        # === chroma.sqlite3 via Python's sqlite3 module to reclaim the physical space. ===
        try:
            if self.rag_client is not None:
                self.rag_client.delete_collection("chat_memory")
                logging.info("🗑️ RAG Collection Deleted.")

                self.rag_collection = self.rag_client.create_collection(
                    name="chat_memory",
                    metadata={"hnsw:space": "cosine"}
                )
                self._cleanup_orphaned_rag_folders(current_rag_dir)
                logging.info("✅ Fresh RAG Collection Created.")

                # === VACUUM directly on chroma.sqlite3 to reclaim disk space ===
                # === SQLite marks deleted pages as free but keeps file size without VACUUM ===
                import sqlite3 as _sqlite3
                sqlite_path = os.path.join(current_rag_dir, "chroma.sqlite3")
                if os.path.exists(sqlite_path):
                    try:
                        conn = _sqlite3.connect(sqlite_path)
                        conn.execute("VACUUM")
                        conn.close()
                        size_kb = os.path.getsize(sqlite_path) / 1024
                        logging.info(f"✅ SQLite VACUUM Complete → File Size: {size_kb:.1f} KB")
                    except Exception as ve:
                        logging.warning(f"VACUUM failed (non-critical): {str(ve)}")
            else:
                # === Client not available — full reinit as fallback ===
                self.switch_profile(current_rag_dir)
                logging.info("🔄️ RAG Reinitialized (fallback).")
        except Exception as e:
            logging.error(f"Error resetting RAG collection: {str(e)}")
            self.switch_profile(current_rag_dir)

        # === 3. Restart RAG worker thread ===
        try:
            self.rag_event.clear()
            self.rag_thread = threading.Thread(target=self.rag_worker, daemon=True)
            self.rag_thread.start()
            logging.info("♻️ RAG Worker Thread Restarted.")
        except Exception as e:
            logging.error(f"Error restarting RAG thread: {str(e)}")

    # =====================
    # === WORKER THREAD ===
    # =====================

    def rag_worker(self):
        """Background thread for async vector indexing."""
        try:
            while not self.rag_event.is_set():
                try:
                    item = self.rag_queue.get(timeout=0.5)
                    if item is None:
                        break

                    role, text, timestamp = item

                    cfg = self.get_config()
                    if not cfg["rag_memory_enabled"] or not self.rag_embedder:
                        continue

                    # === Embedding generation ===
                    embedding = self.rag_embedder.encode(text).tolist()

                    # === Unique ID based on timestamp ===
                    doc_id = f"{role}_{timestamp.replace(' ', '_').replace(':', '-')}"

                    # === Add to ChromaDB ===
                    self.rag_collection.add(
                        embeddings=[embedding],
                        documents=[text],
                        metadatas=[{"role": role, "timestamp": timestamp}],
                        ids=[doc_id]
                    )

                    logging.info(f"📚 RAG: Indexed {role} Message (ID: {doc_id})")

                except queue.Empty:
                    continue
                except Exception as e:
                    logging.error(f"RAG Worker Error: {str(e)}")

        except Exception as e:
            logging.error(f"Critical RAG Worker Error: {str(e)}")

    # =============
    # === QUERY ===
    # =============

    def query(self, query_text, top_k=RAG_TOP_K, recent_lines=None):
        """
        Semantic memory query — returns relevant past messages.
        Args:
            query_text   : current user message
            top_k        : max messages to return
            recent_lines : set of normalized texts already in recent_context (dedup)
        Returns: formatted string with relevant past messages
        """
        try:
            cfg = self.get_config()
            if not cfg["rag_memory_enabled"] or not self.rag_embedder or self.rag_collection.count() == 0:
                return ""

            if recent_lines is None:
                recent_lines = set()

            query_embedding = self.rag_embedder.encode(query_text).tolist()

            results = self.rag_collection.query(
                query_embeddings=[query_embedding],
                n_results=min(top_k * 3, self.rag_collection.count())
            )

            if not results['documents'] or not results['documents'][0]:
                return ""

            candidates = []
            seen_texts = set()

            for doc, meta in zip(results['documents'][0], results['metadatas'][0]):
                role      = meta.get('role', 'Unknown')
                timestamp = meta.get('timestamp', '')

                # === Guard for legacy entries still stored in old RAG databases (purged by Rebuild RAG) ===
                if role not in ('User', 'Assistant'):
                    continue

                doc_clean = CONTEXT_STRIP_RE.sub('', doc)
                doc_clean = ' '.join(doc_clean.split())

                if not doc_clean.strip() or len(doc_clean.strip()) < 5:
                    continue

                if len(doc_clean) > RAG_DOC_MAX_CHARS:
                    doc_clean = doc_clean[:RAG_DOC_MAX_CHARS] + "..."

                doc_normalized = doc_clean.lower()[:80]
                if doc_normalized in recent_lines:
                    continue

                if doc_clean in seen_texts:
                    continue
                seen_texts.add(doc_clean)

                candidates.append((timestamp, role, doc_clean))

            candidates.sort(key=lambda x: x[0])

            pairs = []
            i = 0
            while i < len(candidates) and len(pairs) < (top_k // 2):
                ts, role, text = candidates[i]
                if role == 'User':
                    if i + 1 < len(candidates) and candidates[i + 1][1] == 'Assistant':
                        pairs.append((text, candidates[i + 1][2]))
                        i += 2
                    else:
                        i += 1
                else:
                    i += 1

            context_parts = []
            for user_text, assistant_text in pairs:
                context_parts.append(f"User: {user_text}")
                context_parts.append(f"Assistant: {assistant_text}")

            context = "\n".join(context_parts)

            max_chars = RAG_CONTEXT_MAX_CHARS
            if len(context) > max_chars:
                context = context[:max_chars]
                last_newline = context.rfind('\n')
                if last_newline > 0:
                    context = context[:last_newline]

            built_pairs, built_msgs = count_context_messages(context)
            logging.info(f"📚 RAG: {built_pairs}/{top_k // 2} Pairs Built ({built_msgs} Messages, {len(context)} Chars)")
            return context

        except Exception as e:
            logging.error(f"RAG Query Error: {str(e)}")
            return ""

    def get_recent_conversation(self, max_pairs=RECENT_CONTEXT_PAIRS):
        """
        Extract last N User→Assistant pairs from chat history.
        Returns formatted string in chronological order.
        """
        try:
            chat_history = self.get_chat_history()
            if not chat_history:
                return ""

            pairs = []

            i = len(chat_history) - 1
            while i >= 0 and len(pairs) < max_pairs:
                entry = chat_history[i]
                role  = entry.get('role', '')
                text  = entry.get('text', '').strip()

                if role == 'Assistant' and text and len(text) >= 5:
                    assistant_text = CONTEXT_STRIP_RE.sub('', text)
                    assistant_text = ' '.join(assistant_text.split())
                    if len(assistant_text) > RECENT_MSG_MAX_CHARS:
                        assistant_text = assistant_text[:RECENT_MSG_MAX_CHARS] + "..."

                    j = i - 1
                    while j >= 0:
                        prev = chat_history[j]
                        if prev.get('role') == 'User':
                            user_text = prev.get('text', '').strip()
                            user_text = CONTEXT_STRIP_RE.sub('', user_text)
                            user_text = ' '.join(user_text.split())
                            if len(user_text) > RECENT_MSG_MAX_CHARS:
                                user_text = user_text[:RECENT_MSG_MAX_CHARS] + "..."
                            if len(user_text) >= 5:
                                pairs.append((user_text, assistant_text))
                            i = j - 1
                            break
                        j -= 1
                    else:
                        i -= 1
                else:
                    i -= 1

            pairs.reverse()

            context_parts = []
            for user_text, assistant_text in pairs:
                context_parts.append(f"User: {user_text}")
                context_parts.append(f"Assistant: {assistant_text}")

            result = "\n".join(context_parts)
            logging.info(f"🕐 Recent: {len(pairs)}/{max_pairs} Pairs Built ({len(pairs) * 2} Messages, {len(result)} Chars)")
            return result

        except Exception as e:
            logging.error(f"Error getting recent conversation: {str(e)}")
            return ""

    # ================
    # === INTERNAL ===
    # ================

    def init_rag_system(self):
        """Load MiniLM embedder and initialize ChromaDB."""
        try:
            cfg = self.get_config()
            logging.info("⏳ Loading RAG Embedder Model (MiniLM-L6-v2)...")
            self.rag_embedder = SentenceTransformer(RAG_EMBEDDER_DIR)
            logging.info("✅ RAG Embedder Loaded Successfully.")

            self.rag_client = chromadb.PersistentClient(
                path=cfg["current_rag_dir"],
                settings=Settings(anonymized_telemetry=False, allow_reset=True)
            )
            self.rag_collection = self.rag_client.get_or_create_collection(
                name="chat_memory",
                metadata={"hnsw:space": "cosine"}
            )
            self._cleanup_orphaned_rag_folders(cfg["current_rag_dir"])
            logging.info(f"✅ RAG Database Initialized. Documents: {self.rag_collection.count()}")

        except Exception as e:
            logging.error(f"RAG Initialization Error: {str(e)}")
            self.show_warning.emit("RAG Warning",
                f"RAG system could not be initialized:\n{str(e)}\n\nContinuing without RAG memory.")

    def _cleanup_orphaned_rag_folders(self, rag_dir):
        """Remove orphaned ChromaDB UUID folders — fixes WinError 32 on Windows."""
        if not self.rag_collection or not os.path.exists(rag_dir):
            return
        try:
            active_uuid = str(self.rag_collection.id)
            for item in os.listdir(rag_dir):
                item_path = os.path.join(rag_dir, item)
                if os.path.isdir(item_path) and item != active_uuid:
                    try:
                        shutil.rmtree(item_path)
                        logging.info(f"🗑️ Removed Orphaned RAG Folder: {item}")
                    except Exception as e:
                        logging.warning(f"Could not remove orphaned folder '{item}': {e}")
        except Exception as e:
            logging.warning(f"Orphaned folder cleanup failed: {e}")


# ===================================================================
# === ECHO CANCELLER — WebRTC AEC3 (lets Real Talk work on speakers) ===
# ===================================================================

class EchoCanceller:
    """
    EchoCanceller — removes the TTS echo from the microphone signal
    Reference = the exact audio written to the speakers, placed on the microphone's sample timeline
    Threads: process() runs on the capture thread and owns the WebRTC instance (it is NOT thread-safe)
             push_reference() runs on the TTS playback thread and only touches the reference ring + resampler
    Timeline: after the first anchor of an utterance the reference cursor free-runs by resampled length
             (not re-extrapolated from wall clock every chunk). No lead limit: audio is never thrown away,
             the ring is sized for several seconds of driver buffering / capture stalls.
    Native objects (WebRTC instance, soxr stream) live only while the AEC is running — nothing is left alive at exit
    Fails safe: any problem disables the AEC for the session and the mic signal passes through unchanged
    """

    def __init__(self, clock=time.monotonic):
        self._clock     = clock
        self.available  = AEC_LIBS_AVAILABLE
        self._failed    = False
        self._warned    = False
        self._lock      = threading.Lock()    # === Guards: reference ring, cursor, resampler, _proc_pos ===
        self._ring_size = int(AEC_REFERENCE_RING_SEC * RATE)
        self._resampler = None                # === Created when the AEC starts, released when it stops ===
        self._out_latency_ms = 0              # === Optional hint from the playback stream (set_output_latency) ===
        self._in_latency_ms  = 0
        self.reset()

    # ===============
    # === STATE ===
    # ===============

    def reset(self):
        """Clear all timeline / AEC state — called whenever a capture loop starts."""
        with self._lock:
            self._ring       = np.zeros(self._ring_size, dtype=np.int16)
            self._ref_cursor = None     # === Next free position (absolute mic sample index) on the reference timeline ===
            self._proc_pos   = 0        # === Reference consumed / discarded up to this absolute position ===
            self._resampler  = None
        self._near_pos    = 0           # === Total mic samples seen so far (the absolute mic sample clock) ===
        self._clk         = (self._clock(), 0)     # === (wall_time, mic samples seen so far) ===
        self._ap          = None        # === WebRTC instance — created lazily on the capture thread ===
        self._in_buf      = np.zeros(0, dtype=np.int16)
        self._in_pos      = 0
        self._out_buf     = np.zeros(0, dtype=np.int16)
        self._active      = False
        self._last_raw_db   = -100.0
        self._last_clean_db = -100.0
        self._playback_t0   = None      # === When the current TTS audio started reaching the AEC ===
        self._last_push_t   = 0.0
        self._reset_stats()

    def stop(self):
        """Capture loop ended — report pending statistics and release the native objects."""
        self._flush_stats(force=True)
        self._release()

    def is_active(self):
        return self._active and not self._failed

    def set_output_latency(self, latency_sec):
        """Optional: playback stream latency in seconds (from PyAudio) — improves the delay hint."""
        try:
            self._out_latency_ms = max(0, int(float(latency_sec) * 1000.0))
        except Exception:
            pass

    def set_input_latency(self, latency_sec):
        """Optional: capture stream latency in seconds (from PyAudio)."""
        try:
            self._in_latency_ms = max(0, int(float(latency_sec) * 1000.0))
        except Exception:
            pass

    def _release(self):
        self._active = False
        self._ap     = None
        with self._lock:
            self._resampler = None

    def _set_inactive(self):
        if self._active:
            self._flush_stats(force=True)
            self._release()

    def _delay_hint_ms(self):
        """Combined I/O latency hint for AEC3; falls back to AEC_STREAM_DELAY_MS when unknown."""
        total = self._out_latency_ms + self._in_latency_ms
        if total > 0:
            return total
        return AEC_STREAM_DELAY_MS

    def _start(self, start_pos):
        """(Re)start echo cancellation on the capture thread: fresh WebRTC state, empty buffers."""
        self._ap = WebRTCAudioProcessor(
            sample_rate=RATE, num_channels=1,
            echo_cancellation=True, noise_suppression=False, auto_gain_control=False,   # === NS/AGC off — they would alter what Whisper hears ===
            stream_delay_ms=self._delay_hint_ms()
        )
        with self._lock:
            # === QQ = lowest latency streaming resampler; fall back if this soxr build has no quality arg ===
            try:
                self._resampler = soxr.ResampleStream(
                    AEC_REFERENCE_RATE, RATE, 1, dtype="int16", quality="QQ"
                )
            except TypeError:
                self._resampler = soxr.ResampleStream(AEC_REFERENCE_RATE, RATE, 1, dtype="int16")
        self._in_buf  = np.zeros(0, dtype=np.int16)
        self._in_pos  = start_pos
        self._out_buf = np.zeros(AEC_FRAME_SAMPLES, dtype=np.int16)   # === 10 ms priming — output chunks are always complete ===
        self._active  = True
        self._reset_stats()
        logging.info("✅ AEC Active — Echo Cancellation Enabled (WebRTC AEC3)")

    # ==========================
    # === CAPTURE THREAD API ===
    # ==========================

    @staticmethod
    def _level_db(x):
        return 10.0 * np.log10(np.mean(x.astype(np.float64) ** 2) / (32768.0 ** 2) + 1e-12)

    def process(self, chunk, active):
        """
        chunk  : np.int16 mic samples — RAW, before the mic volume factor
        active : True while echo cancellation should run (Real Talk On and AEC_ENABLED)
        Returns an np.int16 array of the SAME length — cleaned when active, unchanged otherwise.
        """
        n     = len(chunk)
        start = self._near_pos
        self._near_pos += n

        if not active or self._failed:
            self._clk = (self._clock(), self._near_pos)
            self._set_inactive()
            self._discard_reference(self._near_pos)
            return chunk

        if not self.available:
            self._clk = (self._clock(), self._near_pos)
            if not self._warned:
                logging.warning("⚠️ AEC Unavailable — Run: pip install pywebrtc-audio soxr (Without It Real Talk Needs Headphones)")
                self._warned = True
            return chunk

        try:
            if not self._active:
                self._start(start)

            self._in_buf = np.concatenate((self._in_buf, chunk))

            cleaned = []
            while len(self._in_buf) >= AEC_FRAME_SAMPLES:
                near  = np.ascontiguousarray(self._in_buf[:AEC_FRAME_SAMPLES])
                far   = self._take_reference(self._in_pos, AEC_FRAME_SAMPLES)
                clean = np.asarray(self._ap.process(near, far), dtype=np.int16)
                self._update_stats(near, far, clean)
                cleaned.append(clean)
                self._in_buf  = self._in_buf[AEC_FRAME_SAMPLES:]
                self._in_pos += AEC_FRAME_SAMPLES

            # === Publish the mic clock AFTER processing, so push_reference sees a coherent position ===
            self._clk = (self._clock(), self._near_pos)

            if cleaned:
                self._out_buf = np.concatenate([self._out_buf] + cleaned)
            out           = self._out_buf[:n]
            self._out_buf = self._out_buf[n:]

            if len(out) < n:   # === Should never happen (priming guarantees enough samples) — keep the chunk size anyway ===
                out = np.concatenate((out, np.zeros(n - len(out), dtype=np.int16)))

            self._last_raw_db   = self._level_db(chunk)
            self._last_clean_db = self._level_db(out)
            self._flush_stats()
            return out

        except Exception as e:
            self._failed = True
            self._set_inactive()
            logging.error(f"⚠️ AEC Error — Echo Cancellation Disabled For This Session: {e}")
            logging.error(traceback.format_exc())
            return chunk

    def diag(self):
        """One-line state summary — appended to the barge-in log so a false barge-in can be analysed."""
        if not self.is_active():
            return "AEC off"
        playing = self._playback_t0 is not None and (self._clock() - self._last_push_t) < 0.6
        tts     = f"TTS audio for {self._clock() - self._playback_t0:.1f}s" if playing else "no TTS audio reaching the AEC"
        return f"AEC on, {tts}, mic {self._last_raw_db:.1f} → {self._last_clean_db:.1f} dBFS"

    # =======================
    # === TTS THREAD API ===
    # =======================

    def _mic_produced(self, now):
        """
        Best estimate of how far the mic sample clock has advanced "right now".
        Extrapolation from the wall clock is capped at 50 ms — beyond that the capture loop is behind, not ahead.
        """
        t, near = self._clk
        return near + int(max(0.0, min(now - t, 0.05)) * RATE)

    def _align_cursor(self, produced):
        """
        New utterance or playback underrun -> anchor the reference on the mic clock (caller holds the lock).
        Also re-anchor if the cursor fell behind what the AEC has already consumed: audio written there is lost.
        Otherwise the cursor keeps running: audio is never clamped or thrown away.
        """
        tol = int(AEC_REANCHOR_TOLERANCE_SEC * RATE)
        if self._ref_cursor is None or self._ref_cursor < produced - tol or self._ref_cursor < self._proc_pos:
            self._ref_cursor = produced
            if self._resampler is not None:
                self._resampler.clear()
            self._dbg_anchors += 1

    def push_reference(self, pcm):
        """Called by the TTS playback thread right before a chunk (np.int16 @ AEC_REFERENCE_RATE) is written to the speakers."""
        self._dbg_pushes += 1
        if not (self._active and self.available) or self._failed:
            self._dbg_skipped += 1
            return
        try:
            with self._lock:
                if self._resampler is None:
                    self._dbg_skipped += 1
                    return
                now = self._clock()
                if now - self._last_push_t > 0.6:
                    self._playback_t0 = now              # === New TTS audio after silence ===
                    # === Force a fresh anchor at the start of each utterance ===
                    self._ref_cursor = None
                self._last_push_t = now

                produced = self._mic_produced(now)
                self._align_cursor(produced)

                ref = self._resampler.resample_chunk(np.ascontiguousarray(pcm, dtype=np.int16))
                ref = np.asarray(ref, dtype=np.int16).reshape(-1)
                if len(ref) == 0:
                    return

                self._write_ring(self._ref_cursor, ref)
                self._ref_cursor += len(ref)
        except Exception as e:
            self._failed = True
            logging.error(f"⚠️ AEC Reference Error — Echo Cancellation Disabled For This Session: {e}")

    # ==========================
    # === REFERENCE TIMELINE ===
    # ==========================

    def _write_ring(self, pos, x):
        """Write samples at absolute position `pos` (caller holds the lock). Anything outside the ring window is dropped."""
        start = max(pos, self._proc_pos)
        end   = min(pos + len(x), self._proc_pos + self._ring_size)
        if end <= start:
            self._dbg_dropped += len(x)
            return
        self._dbg_dropped += len(x) - (end - start)
        self._ring[np.arange(start, end) % self._ring_size] = x[start - pos:end - pos]

    def _take_reference(self, pos, n):
        """Read n reference samples at absolute position `pos` (zeros where no TTS audio was written) and consume them."""
        with self._lock:
            idx = np.arange(pos, pos + n) % self._ring_size
            far = self._ring[idx].copy()
            self._ring[idx] = 0
            self._proc_pos  = pos + n
        return far

    def _discard_reference(self, pos):
        """Drop reference audio up to `pos` (used while the AEC is bypassed)."""
        with self._lock:
            if pos > self._proc_pos:
                span = min(pos - self._proc_pos, self._ring_size)
                self._ring[np.arange(pos - span, pos) % self._ring_size] = 0
                self._proc_pos = pos

    # ==================
    # === STATISTICS ===
    # ==================

    def _reset_stats(self):
        self._st_near      = 0.0
        self._st_out       = 0.0
        self._st_samples   = 0
        self._st_last_far  = 0.0
        self._dbg_pushes   = 0
        self._dbg_skipped  = 0
        self._dbg_dropped  = 0
        self._dbg_anchors  = 0

    def _update_stats(self, near, far, clean):
        """Accumulate mic energy before/after the AEC over the frames where the TTS reference is playing."""
        if np.sqrt(np.mean(far.astype(np.float32) ** 2)) >= AEC_STATS_FAR_MIN_RMS:
            self._st_near    += float(np.sum(near.astype(np.float64) ** 2))
            self._st_out     += float(np.sum(clean.astype(np.float64) ** 2))
            self._st_samples += len(near)
            self._st_last_far = self._clock()

    def _flush_stats(self, force=False):
        """Log the result of the last TTS utterance (after 0.6 s without reference audio)."""
        if self._st_samples == 0 and self._dbg_pushes == 0:
            return
        if not force and self._clock() - max(self._st_last_far, self._last_push_t) < 0.6:
            return
        if self._st_samples >= AEC_STATS_MIN_SEC * RATE:
            full_scale = 32768.0 ** 2
            near_db = 10.0 * np.log10(self._st_near / self._st_samples / full_scale + 1e-12)
            out_db  = 10.0 * np.log10(self._st_out  / self._st_samples / full_scale + 1e-12)
            logging.info(
                f"🔇 AEC: Echo Reduced By {near_db - out_db:.1f} dB During TTS "
                f"(Mic {near_db:.1f} → {out_db:.1f} dBFS, {self._st_samples / RATE:.1f}s)"
            )
        # === Reference diagnostics — shows whether the TTS audio really reached the AEC ===
        logging.info(
            f"🔈 AEC Reference: {self._dbg_pushes} Chunks Pushed ({self._dbg_skipped} Skipped, "
            f"{self._dbg_dropped} Samples Dropped, {self._dbg_anchors} Anchors), "
            f"{self._st_samples / RATE:.2f}s Of Non-Silent Reference Reached The AEC"
        )
        self._reset_stats()


class AudioProcessor:
    """
    AudioProcessor — VAD + PyAudio Input + Faster-Whisper STT
    Handles microphone capture, speech detection and transcription
    Decoupled from GUI via callbacks and config_getter
    """

    def __init__(self,
                 vu_input_signal,
                 on_speech_detected,
                 stop_tts_callback,
                 is_tts_active,
                 is_real_talk,
                 show_error_signal,
                 config_getter):
        """
        Args:
            vu_input_signal    : pyqtSignal(int) — VU meter for microphone
            on_speech_detected : callable(frames) — called with audio frames when speech ends
            stop_tts_callback  : callable() — interrupt TTS on barge-in
            is_tts_active      : callable() -> bool — is TTS currently playing?
            is_real_talk       : callable() -> bool — is Real Talk mode enabled?
            show_error_signal  : pyqtSignal(str, str) — thread-safe error dialog
            config_getter      : callable() -> dict — all audio/STT config params
        """
        # === Callbacks & signals ===
        self.vu_input_signal    = vu_input_signal
        self.on_speech_detected = on_speech_detected
        self.stop_tts           = stop_tts_callback
        self.is_tts_active      = is_tts_active
        self.is_real_talk       = is_real_talk
        self.show_error         = show_error_signal
        self.get_config         = config_getter

        # === VAD state ===
        self.vad_model          = None

        # === PyAudio state ===
        self.audio_pyaudio      = None
        self.audio_stream       = None

        # === Whisper state ===
        self.faster_whisper_model    = None
        self.current_whisper_model   = None
        self.current_whisper_device  = None
        self.whisper_compute_type    = None

        # === Echo cancellation (Real Talk on speakers) ===
        self.echo_canceller     = EchoCanceller()

        # === Threading ===
        self.stop_event         = threading.Event()
        self.recording_paused   = False
        self.resume_event       = threading.Event()

    # ==================
    # === PUBLIC API ===
    # ==================

    def start(self, device_index):
        """Start audio recording on a new thread."""
        self.stop_event.clear()
        self.recording_paused = False
        thread = threading.Thread(
            target=self.record_audio_continuous,
            args=(device_index,),
            daemon=True
        )
        thread.start()
        return thread

    def stop(self):
        """Signal recording to stop."""
        self.stop_event.set()
        self.resume_event.set()  # === Unblock any paused wait ===

    def pause_mic(self):
        """Pause microphone — called after speech detected (Standard Mode)."""
        self.recording_paused = True
        logging.info("🎤 Microphone PAUSED.")
        self.vu_input_signal.emit(0)

    def resume_mic(self):
        """Resume microphone — called after TTS completes."""
        self.recording_paused = False
        self.resume_event.set()
        logging.info("🎤 Microphone RESUMED.")

    def load_devices(self):
        """Return (mics, outputs) — lists of available audio devices."""
        mics    = []
        outputs = []
        try:
            p = pyaudio.PyAudio()
            logging.info("⏳ Loading Audio Input Devices...")
            for i in range(p.get_device_count()):
                dev = p.get_device_info_by_index(i)
                if dev.get('maxInputChannels', 0) > 0:
                    mics.append(f"{i}: {dev['name']}")
            logging.info(f"✅ Audio Input Drvices Loaded: {mics}")

            logging.info("⏳ Loading Audio Output Devices...")
            for i in range(p.get_device_count()):
                dev = p.get_device_info_by_index(i)
                if dev.get('maxOutputChannels', 0) > 0:
                    outputs.append(f"{i}: {dev['name']}")
            logging.info(f"✅ Audio Output Devices Loaded: {outputs}")
            p.terminate()
        except Exception as e:
            logging.error(f"Error loading audio devices: {str(e)}")
        return mics, outputs

    def cleanup(self):
        """Release PyAudio stream and instance."""
        self.echo_canceller.stop()
        with contextlib.suppress(Exception):
            if self.audio_stream and self.audio_stream.is_active():
                self.audio_stream.stop_stream()
                self.audio_stream.close()
        with contextlib.suppress(Exception):
            if self.audio_pyaudio:
                self.audio_pyaudio.terminate()
        self.audio_stream  = None
        self.audio_pyaudio = None

    def release_whisper(self):
        """Unload Whisper model and free VRAM."""
        if self.faster_whisper_model is not None:
            del self.faster_whisper_model
            self.faster_whisper_model   = None
            self.current_whisper_model  = None
            self.current_whisper_device = None
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
            logging.info("✅ Whisper Model Released From Memory.")

    # ==================
    # === SILERO VAD ===
    # ==================

    def init_silero_vad(self):
        """Load Silero VAD model from local path — always on CPU (keeps the capture loop real-time)."""
        logging.info("✅ Loading Silero VAD Model")
        try:
            vad_model_path = os.path.join(BASE_DIR, "Silero VAD", "Models", "silero_vad.jit")
            if not os.path.exists(vad_model_path):
                raise FileNotFoundError(f"Silero VAD model not found at {vad_model_path}")

            # === CPU only: VAD is tiny; GPU would contend with XTTS/Whisper and stall capture (bad for AEC) ===
            self.vad_model = torch.jit.load(vad_model_path, map_location="cpu")
            self.vad_model.eval()
            logging.info("✅ Silero VAD Loaded On cpu")

        except Exception as e:
            logging.error(f"Silero VAD Error: {str(e)}")
            self.show_error.emit("Silero VAD Error",
                f"Could not load VAD model:\n\n{str(e)}\n\n"
                f"Expected location:\n{os.path.join(BASE_DIR, 'Silero VAD', 'Models', 'silero_vad.jit')}"
            )

    # ============================
    # === AUDIO RECORDING LOOP ===
    # ============================

    def record_audio_continuous(self, device_index):
        """Main audio capture loop — runs on dedicated thread."""
        try:
            self.audio_pyaudio = pyaudio.PyAudio()
            self.audio_stream  = self.audio_pyaudio.open(
                format=FORMAT,
                channels=CHANNELS,
                rate=RATE,
                input=True,
                input_device_index=device_index,
                frames_per_buffer=CHUNK
            )
            try:
                self.echo_canceller.set_input_latency(self.audio_stream.get_input_latency())
            except Exception:
                pass
            logging.info("✅ Recording Started")
            self.echo_canceller.reset()

            frames                 = []
            recording_active       = False
            speech_detected_frames = 0
            silence_detected_frames = 0
            barge_in_hits          = 0
            last_backlog_warn      = 0.0

            if self.vad_model is None:
                self.init_silero_vad()

            while not self.stop_event.is_set():
                cfg = self.get_config()

                # === Recomputed every iteration so the VAD duration sliders take effect live ===
                min_speech_frames  = int(cfg["vad_min_speech_duration"] * RATE / VAD_WINDOW_SIZE)
                min_silence_frames = int(cfg["vad_min_silence_duration"] * RATE / VAD_WINDOW_SIZE)

                # === PAUSE LOGIC — discard buffer to prevent echo ===
                if self.recording_paused and not self.is_real_talk():
                    time.sleep(0.05)
                    self.vu_input_signal.emit(0)
                    if self.audio_stream:
                        try:
                            to_read = self.audio_stream.get_read_available()
                            if to_read > 0:
                                self.audio_stream.read(to_read, exception_on_overflow=False)
                        except:
                            pass
                    continue

                try:
                    audio_data = np.frombuffer(
                        self.audio_stream.read(CHUNK, exception_on_overflow=False),
                        dtype=np.int16
                    )

                    # === Diagnostics: samples already waiting in the input buffer = how far behind real time this loop is ===
                    try:
                        backlog = self.audio_stream.get_read_available()
                    except Exception:
                        backlog = 0
                    if backlog * 1000 > MIC_BACKLOG_WARN_MS * RATE and time.monotonic() - last_backlog_warn > 5.0:
                        logging.warning(f"⚠️ Mic Backlog: Capture Loop Is {backlog * 1000 // RATE} ms Behind Real Time (GPU Busy?)")
                        last_backlog_warn = time.monotonic()

                    # === Echo cancellation on the RAW mic signal (before mic volume) — only in Real Talk mode ===
                    audio_data = self.echo_canceller.process(audio_data, AEC_ENABLED and self.is_real_talk())

                    # === Apply mic volume ===
                    mic_volume_factor = cfg["mic_volume"] / 100.0
                    audio_data  = (audio_data * mic_volume_factor).astype(np.int16)
                    audio_float = audio_data.astype(np.float32) / 32768.0

                    # === VU meter ===
                    rms   = np.sqrt(np.mean(audio_float ** 2))
                    level = min(int(rms * 100), 14)
                    self.vu_input_signal.emit(level)

                    # === VAD analysis (always CPU — model is loaded on CPU only) ===
                    vad_buffer = audio_float
                    if len(vad_buffer) >= VAD_WINDOW_SIZE:
                        audio_chunk = vad_buffer[:VAD_WINDOW_SIZE]
                        if len(audio_chunk) == VAD_WINDOW_SIZE and self.vad_model:
                            audio_tensor = torch.tensor(
                                audio_chunk, dtype=torch.float32
                            ).unsqueeze(0)  # === CPU tensor; model is on CPU ===
                            with torch.no_grad():
                                speech_prob = self.vad_model(audio_tensor, RATE).item()
                        else:
                            speech_prob = 0.0

                        # === BARGE-IN (Real Talk mode) — needs BARGE_IN_MIN_CHUNKS consecutive speech chunks ===
                        # === While the AEC is active the barge-in needs a higher VAD probability than normal speech (residual echo) ===
                        barge_in_threshold = max(cfg["vad_threshold"], BARGE_IN_VAD_THRESHOLD) if self.echo_canceller.is_active() else cfg["vad_threshold"]
                        if speech_prob > barge_in_threshold and self.is_real_talk() and self.is_tts_active():
                            barge_in_hits += 1
                            if barge_in_hits >= BARGE_IN_MIN_CHUNKS:
                                logging.info(f"✅ REAL TALK: Barge-in Detected! Stopping TTS... (VAD {speech_prob:.2f}, {self.echo_canceller.diag()})")
                                self.stop_tts()
                                time.sleep(0.05)
                                # === Keep the chunks that triggered the barge-in (already recorded below) so the sentence start is not cut ===
                                kept                    = barge_in_hits - 1
                                frames                  = frames[-kept:] if kept > 0 else []
                                recording_active        = True
                                speech_detected_frames  = kept
                                silence_detected_frames = 0
                                barge_in_hits           = 0
                        else:
                            barge_in_hits = 0

                        if speech_prob > cfg["vad_threshold"]:
                            if not recording_active:
                                logging.info("✅ Speech Started")
                                recording_active = True
                            frames.append(audio_data.tobytes())
                            speech_detected_frames  += 1
                            silence_detected_frames  = 0
                        else:
                            if recording_active:
                                frames.append(audio_data.tobytes())
                                silence_detected_frames += 1
                                if (silence_detected_frames >= min_silence_frames and
                                        speech_detected_frames >= min_speech_frames):
                                    # === END OF SPEECH ===
                                    logging.info("✅ Speech Ended")

                                    if not self.is_real_talk():
                                        self.pause_mic()
                                        # === Flush buffer to clear last ms of silence ===
                                        if self.audio_stream:
                                            try:
                                                self.audio_stream.read(
                                                    self.audio_stream.get_read_available(),
                                                    exception_on_overflow=False
                                                )
                                            except: pass

                                    # === Dispatch to processing thread ===
                                    segment_frames = frames.copy()
                                    proc_thread = threading.Thread(
                                        target=self.on_speech_detected,
                                        args=(segment_frames,),
                                        daemon=True
                                    )
                                    proc_thread.start()

                                    frames                  = []
                                    recording_active        = False
                                    speech_detected_frames  = 0
                                    silence_detected_frames = 0
                            else:
                                frames = []

                except Exception as e:
                    logging.error(f"Error reading audio stream: {str(e)}")
                    break

        except Exception as e:
            logging.error(f"Recording error: {str(e)}")
            self.show_error.emit("Recording Error", f"Recording error: {str(e)}")
        finally:
            self.cleanup()
            if self.is_real_talk() and not self.stop_event.is_set():
                logging.info("✅ Real Talk: Restarting Recording Loop...")

    # ===================
    # === WHISPER STT ===
    # ===================

    def transcribe_audio(self, audio_array):
        """Transcribe audio using Faster-Whisper (local models only)."""
        logging.info("📝 Transcribing Audio With Faster-Whisper")
        cfg = self.get_config()

        try:
            model_name  = cfg["whisper_model"]
            device      = cfg["whisper_device"]

            model_changed  = (self.current_whisper_model  != model_name)
            device_changed = (self.current_whisper_device != device)

            if self.faster_whisper_model is None or model_changed or device_changed:
                # === Release old model ===
                if self.faster_whisper_model is not None:
                    logging.info(f"✅ Unloading Old Whisper Model: {self.current_whisper_model}")
                    self.release_whisper()

                # === Find local model path ===
                model_path = self._get_whisper_model_path(model_name)
                if not model_path:
                    error_msg = f"Whisper model '{model_name}' not found in local directory!"
                    logging.error(error_msg)
                    self.show_error.emit("Model Error",
                        f"{error_msg}\n\nExpected:\n{WHISPER_MODELS_DIR}\\{model_name}\\model.bin"
                    )
                    return None

                # === Compute type ===
                compute_type = "int8" if device == "cpu" else "int8" # === Set int8/float16 depending on your GPU (int8 for GTX or float16 for RTX Serries) ===

                logging.info(f"⏳ Loading Faster-Whisper: {model_name} From {model_path}")
                logging.info(f"✅ Device: {device} → Compute: {compute_type}")

                try:
                    self.faster_whisper_model = WhisperModel(
                        model_path,
                        device=device,
                        compute_type=compute_type,
                        download_root=None,
                        local_files_only=True
                    )
                    self.current_whisper_model  = model_name
                    self.current_whisper_device = device
                    self.whisper_compute_type   = compute_type
                    logging.info("✅ Faster-Whisper Loaded Successfully!")

                except Exception as load_error:
                    logging.error(f"Failed to load Whisper model: {str(load_error)}")
                    self.show_error.emit("Model Load Error",
                        f"Could not load Whisper model '{model_name}':\n\n{str(load_error)}\n\n"
                        f"Verify model files exist in:\n{model_path}"
                    )
                    return None

            # === Transcribe ===
            language = cfg["whisper_language"] if cfg["whisper_language"] != "auto" else None
            audio_duration = len(audio_array) / RATE

            segments, info = self.faster_whisper_model.transcribe(
                audio_array,
                language=language,
                beam_size=5,
                vad_filter=False,
                word_timestamps=False
            )

            transcription = " ".join([segment.text for segment in segments]).strip()

            if language is None:
                logging.info(f"✅ Detected Language: {info.language} ({info.language_probability:.0%})")

            if transcription:
                logging.info(f"📝 Transcription: {transcription}")

            return transcription if transcription else None

        except Exception as e:
            logging.error(f"⚠️ Transcription Error: {str(e)}")
            logging.error(traceback.format_exc())
            return None

    # ========================
    # === INTERNAL HELPERS ===
    # ========================

    def _get_whisper_model_path(self, model_name):
        """Find local Whisper model directory."""
        model_dir = os.path.join(WHISPER_MODELS_DIR, model_name)
        if os.path.exists(model_dir) and os.path.exists(os.path.join(model_dir, "model.bin")):
            return model_dir
        return None


class TTSEngine:
    """
    TTSEngine — Coqui XTTS-v2 Text-to-Speech Engine
    Handles model loading, audio generation and playback
    Decoupled from GUI — communicates via callbacks and threading.Events
    """

    def __init__(self, vu_output_signal, volume_getter, language_getter, output_device_getter, params_getter):
        """
        Args:
            vu_output_signal      : pyqtSignal(int) — for VU meter updates
            volume_getter         : callable() → int — returns current volume level (0-100)
            language_getter       : callable() → str — returns current whisper language
            output_device_getter  : callable() → int|None — returns output device index
            params_getter         : callable() → dict — returns current XTTS params
                                    (temperature, top_p, top_k, speed, chunk_size) read from the GUI
        """
        # === Callbacks & signals from GUI ===
        self.vu_output_signal      = vu_output_signal
        self.get_volume            = volume_getter
        self.get_language          = language_getter
        self.get_output_device     = output_device_getter
        self.get_params            = params_getter

        # === Model state ===
        self.coqui_model           = None
        self.speaker_latents       = None
        self.coqui_device          = "cuda" if torch.cuda.is_available() else "cpu"

        # === TTS parameters are read from the GUI at synthesis time via params_getter (single source of truth) ===
        self.selected_coqui_sample   = ""
        self._model_device           = None   # === Device the loaded model currently lives on ===

        # === Threading primitives ===
        self.tts_queue     = queue.Queue()
        self.tts_event     = threading.Event()   # === Shutdown signal ===
        self.stop_tts_flag = threading.Event()   # === Interrupt current playback ===
        self.tts_lock      = threading.Lock()
        self.tts_active    = False

        # === PyAudio stream reference (for stop_playback) ===
        self.current_tts_stream = None

        # === Optional callable(np.int16 chunk @ 24 kHz) — receives every chunk right before it is written to the speakers (AEC reference) ===
        self.on_playback_chunk  = None   # === AEC: push_reference(chunk) before each stream.write ===
        self.on_output_latency  = None   # === AEC: set_output_latency(seconds) once the stream is open ===

    # ==================
    # === PUBLIC API ===
    # ==================

    def start(self):
        """Start the TTS worker thread."""
        self.tts_thread = threading.Thread(target=self.tts_worker, daemon=True)
        self.tts_thread.start()
        logging.info("✅ TTS Worker Thread Started.")

    def stop(self):
        """Graceful shutdown — signal worker thread to exit."""
        self.tts_event.set()
        self.tts_queue.put(None)

    def is_worker_alive(self):
        """True while the TTS worker thread is running (callers use it to avoid waiting forever for a completion signal)."""
        return bool(getattr(self, "tts_thread", None) and self.tts_thread.is_alive())

    def speak(self, text, completion_event=None):
        """
        Queue text for TTS playback.

        Args:
            text             : str — text to speak
            completion_event : threading.Event | None
                               If provided, .set() called after full playback + drain.
                               Pass None for fire-and-forget (e.g. manual text input).
        """
        self.tts_queue.put((text, completion_event))

    def stop_playback(self):
        """Interrupt current TTS playback immediately (barge-in / user interrupt)."""
        self.stop_tts_flag.set()

        # === Flush pending queue ===
        with self.tts_queue.mutex:
            dropped = list(self.tts_queue.queue)
            self.tts_queue.queue.clear()

        # === Wake up anyone waiting on the completion event of a dropped item (otherwise they wait forever) ===
        for item in dropped:
            if item is not None and item[1] is not None:
                item[1].set()

        # === Stop PyAudio stream — bounded lock wait: a stalled write() holds the lock and must not freeze the caller ===
        if self.tts_lock.acquire(timeout=1.0):
            try:
                if self.current_tts_stream and self.current_tts_stream.is_active():
                    try:
                        self.current_tts_stream.stop_stream()
                    except:
                        pass
            finally:
                self.tts_lock.release()
        else:
            logging.warning("TTS lock busy — stream stop skipped.")

        self.tts_active = False
        self.vu_output_signal.emit(0)
        logging.info("✅ TTS Stop Signal Sent.")

    def invalidate_latents(self):
        """Force recalculation of speaker latents on next synthesis (call on voice sample change)."""
        self.speaker_latents = None

    def load_samples(self):
        """Return list of available .wav sample names from COQUI_SAMPLES_DIR."""
        try:
            if not os.path.exists(COQUI_SAMPLES_DIR):
                raise FileNotFoundError(f"Coqui samples directory not found: {COQUI_SAMPLES_DIR}")
            samples      = glob.glob(os.path.join(COQUI_SAMPLES_DIR, "*.wav"))
            sample_names = [os.path.basename(s) for s in samples]
            logging.info(f"✅ TTS Samples Loaded: {sample_names}")
            return sample_names
        except Exception as e:
            logging.error(f"Coqui load_samples error: {str(e)}")
            return []

    def release_gpu_memory(self):
        """Unload model and free VRAM."""
        if self.coqui_model is not None:
            del self.coqui_model
            self.coqui_model     = None
            self.speaker_latents = None
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
            logging.info("✅ TTS GPU Memory Released.")

    # ================================
    # === INTERNAL — WORKER THREAD ===
    # ================================

    def tts_worker(self):
        p      = None
        stream = None
        PLAYBACK_CHUNK = 1024
        SAMPLE_RATE    = 24000

        try:
            p = pyaudio.PyAudio()
            output_device_index = self.get_output_device()

            # === frames_per_buffer forces stream.write() to block for actual audio duration ===
            stream = p.open(
                format=pyaudio.paInt16,
                channels=1,
                rate=SAMPLE_RATE,
                output=True,
                output_device_index=output_device_index,
                frames_per_buffer=PLAYBACK_CHUNK
            )
            self.current_tts_stream = stream
            # === Report output latency to the AEC so AEC3 gets a realistic stream_delay_ms hint ===
            if self.on_output_latency is not None:
                try:
                    self.on_output_latency(stream.get_output_latency())
                except Exception:
                    pass
            logging.info("✅ TTS Stream Initialized.")

            while not self.tts_event.is_set():
                completion_event = None
                try:
                    item = self.tts_queue.get(timeout=0.1)
                    if item is None:
                        break
                    text, completion_event = item

                    if self.stop_tts_flag.is_set():
                        self.stop_tts_flag.clear()
                        if completion_event: completion_event.set()
                        continue

                    self.tts_active = True
                    self.stop_tts_flag.clear()
                    logging.info(f"⏳ Processing TTS: {text[:70]}...")

                    if not stream.is_active():
                        stream.start_stream()

                    # === Load model if not in memory ===
                    self._ensure_model_loaded()

                    # === Recalculate latents if voice sample changed ===
                    self._ensure_latents()

                    # === Generate audio stream ===
                    text_for_tts = emoji.demojize(text)
                    language     = self.get_language()
                    if language == "auto":
                        language = "en"

                    # === Read live slider values from the GUI (snapshot per utterance) ===
                    params = self.get_params()
                    logging.info(
                        f"🐸 XTTS Params: temp={params['temperature']:.2f} top_p={params['top_p']:.2f} "
                        f"top_k={params['top_k']} speed={params['speed']:.1f} chunk={params['chunk_size']}"
                    )

                    audio_chunks = self.coqui_model.inference_stream(
                        text=text_for_tts,
                        language=language,
                        gpt_cond_latent=self.speaker_latents[0],
                        speaker_embedding=self.speaker_latents[1],
                        stream_chunk_size=params["chunk_size"],
                        temperature=params["temperature"],
                        top_p=params["top_p"],
                        top_k=params["top_k"],
                        enable_text_splitting=True,
                        speed=params["speed"]
                    )

                    # === Playback queue — decouples GPU generation from audio playback ===
                    playback_queue    = queue.Queue(maxsize=0)
                    playback_done     = threading.Event()
                    playback_progress = {"t": time.monotonic()}   # === Last successful write() — used for stall detection ===

                    def playback_thread_func():
                        try:
                            while True:
                                chunk = playback_queue.get()

                                if chunk is None:  # === Sentinel — end of audio ===
                                    break

                                if self.stop_tts_flag.is_set():
                                    # === Flush remaining chunks and exit immediately ===
                                    while not playback_queue.empty():
                                        try: playback_queue.get_nowait()
                                        except: pass
                                    break

                                # === Emit VU BEFORE write — synchronized with actual playback ===
                                audio_float = chunk.astype(np.float32) / 32768.0
                                rms         = np.sqrt(np.mean(audio_float ** 2))
                                level       = min(int(rms * 100), 14)
                                self.vu_output_signal.emit(level)

                                # === AEC reference — the exact audio about to be written to the speakers ===
                                if self.on_playback_chunk is not None:
                                    try:
                                        self.on_playback_chunk(chunk)
                                    except Exception:
                                        pass

                                with self.tts_lock:
                                    if stream.is_stopped(): stream.start_stream()
                                    stream.write(chunk.tobytes())
                                playback_progress["t"] = time.monotonic()

                        except Exception as e:
                            logging.error(f"Playback thread error: {e}")
                        finally:
                            # === Guaranteed — playback_done always set even on exception ===
                            playback_done.set()

                    pb_thread = threading.Thread(target=playback_thread_func, daemon=True)
                    pb_thread.start()

                    # === GPU generates chunks and feeds the playback queue ===
                    for audio_chunk in audio_chunks:
                        if self.stop_tts_flag.is_set():
                            logging.info("✅ TTS Interrupted.")
                            break

                        audio_data_full = (audio_chunk.squeeze().cpu().numpy() * 32767).astype(np.int16)
                        volume_factor   = self.get_volume() / 100.0
                        audio_data_full = (audio_data_full * volume_factor).astype(np.int16)

                        for i in range(0, len(audio_data_full), PLAYBACK_CHUNK):
                            if self.stop_tts_flag.is_set():
                                break
                            playback_queue.put(audio_data_full[i:i + PLAYBACK_CHUNK])

                    # === Send sentinel — signals end of generation ===
                    playback_queue.put(None)

                    # === Wait for the playback thread to fully finish — NO total time limit ===
                    # === Long responses can legitimately play for minutes; only a STALLED write() is an error ===
                    wait_started = time.monotonic()
                    playback_progress["t"] = wait_started    # === Reset: generation time must not count as a stall ===
                    playback_stalled = False
                    while not playback_done.wait(timeout=TTS_WAIT_POLL_SEC):
                        if self.tts_event.is_set():
                            break  # === Shutdown ===
                        if time.monotonic() - playback_progress["t"] > TTS_STALL_TIMEOUT_SEC:
                            logging.error(f"Playback stalled: no audio written for {TTS_STALL_TIMEOUT_SEC}s — aborting playback.")
                            self.stop_tts_flag.set()   # === Makes the playback thread flush its queue and exit ===
                            playback_stalled = True
                            break

                    backlog_sec = time.monotonic() - wait_started
                    if backlog_sec > 1.0:
                        logging.info(f"⏳ Playback Backlog Drained In {backlog_sec:.1f}s After Generation Ended")

                    # === Final hardware buffer drain — bounded lock wait, because a stalled write() holds the lock ===
                    if not playback_stalled and self.tts_lock.acquire(timeout=2):
                        try:
                            if stream and stream.is_active():
                                try:
                                    stream.stop_stream()
                                    time.sleep(0.1)  # === Small hardware drain margin ===
                                    stream.start_stream()
                                except:
                                    pass
                        finally:
                            self.tts_lock.release()

                except queue.Empty:
                    continue
                except Exception as e:
                    logging.error(f"TTS Error: {str(e)}")
                    self.coqui_model = None  # === Force model reload on next request ===
                finally:
                    self.tts_active = False
                    self.stop_tts_flag.clear()
                    self.vu_output_signal.emit(0)
                    # === completion_event.set() called AFTER full hardware drain ===
                    if completion_event is not None:
                        completion_event.set()
                        logging.info("✅ TTS Completion Signaled → Audio Fully Played.")

        except Exception as e:
            logging.error(f"Critical TTS Worker Error: {str(e)}")
        finally:
            with self.tts_lock:
                if stream:
                    try:
                        stream.stop_stream()
                        stream.close()
                    except:
                        pass
                if p:
                    p.terminate()

    # ========================
    # === INTERNAL HELPERS ===
    # ========================

    def _ensure_model_loaded(self):
        """Load XTTS model if not in memory, or reload it if the target device changed (GUI radio buttons)."""
        if self.coqui_model is not None and self._model_device != self.coqui_device:
            logging.info(f"🐸 XTTS Device Changed ({self._model_device} → {self.coqui_device}) — Reloading Model.")
            self.coqui_model     = None
            self.speaker_latents = None   # === Latents live on the old device — must be recomputed ===
        if self.coqui_model is None:
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
            config = XttsConfig()
            config.load_json(os.path.join(COQUI_MODELS_DIR, "config.json"))
            self.coqui_model = Xtts.init_from_config(config)
            self.coqui_model.load_checkpoint(config, checkpoint_dir=COQUI_MODELS_DIR, eval=True)
            self.coqui_model.to(self.coqui_device)
            self._model_device = self.coqui_device
            logging.info(f"🐸 XTTS Model Loaded On {self._model_device}.")

    def _ensure_latents(self):
        """Calculate speaker latents if not cached."""
        if self.speaker_latents is None:
            speaker_wav                        = os.path.join(COQUI_SAMPLES_DIR, self.selected_coqui_sample)
            gpt_cond_latent, speaker_embedding = self.coqui_model.get_conditioning_latents(audio_path=[speaker_wav])
            self.speaker_latents               = (gpt_cond_latent, speaker_embedding)
            logging.info(f"🐸 XTTS Latents Recalculated For: {self.selected_coqui_sample}")


class LLMClient:
    """
    LLMClient — LM Studio + MCP Communication Engine
    Handles: LLM queries, MCP JSON-RPC 2.0, tool chain execution
    Fully decoupled from GUI via callbacks and config_getter
    """

    def __init__(self,
                 show_warning_signal,
                 get_system_prompt,
                 get_recent_conv,
                 query_rag_callback,
                 on_mcp_connected_callback,
                 config_getter):
        """
        Args:
            show_warning_signal        : pyqtSignal(str, str) — thread-safe warning dialog
            get_system_prompt          : callable() -> str — current system prompt text
            get_recent_conv            : callable(max_pairs) -> str — recent conversation context
            query_rag_callback         : callable(query, top_k, recent_lines) -> str — RAG query
            on_mcp_connected_callback  : callable(mcp_system_prompt) — called after MCP connects, updates GUI
            config_getter              : callable() -> dict — all LLM/MCP config params
        """
        # === Callbacks & signals ===
        self.show_warning          = show_warning_signal
        self.get_system_prompt     = get_system_prompt
        self.get_recent_conv       = get_recent_conv
        self.query_rag             = query_rag_callback
        self.on_mcp_connected      = on_mcp_connected_callback
        self.get_config            = config_getter

        # === Internal state ===
        self.mcp_connected         = False
        self.mcp_system_prompt     = None
        self.mcp_request_id        = 0
        self.mcp_server_process    = None  # === Headless MCP server subprocess ===

    # =========================
    # === LM STUDIO QUERIES ===
    # =========================

    def _log_usage(self, data, elapsed, label="Query"):
        """Log the real token usage reported by LM Studio (OpenAI-compatible 'usage' field)."""
        usage = data.get("usage") or {}
        logging.info(
            f"📊 {label} Usage: Prompt={usage.get('prompt_tokens', '?')} Tokens | "
            f"Completion={usage.get('completion_tokens', '?')} Tokens | "
            f"Total={usage.get('total_tokens', '?')} | {elapsed:.2f}s"
        )

    def query(self, prompt):
        """
        Main LLM query — injects system prompt, RAG memory and recent context.
        Used for all standard user interactions.
        """
        logging.info("🧠 Thinking: Processing Prompt With LM Studio")

        cfg = self.get_config()

        if not cfg["model"] or "No loaded models" in cfg["model"]:
            logging.warning("Query aborted: No model loaded.")
            self.show_warning.emit(
                "LM Studio Warning",
                "Warning: No models loaded.\nPlease load a model in LM Studio to proceed."
            )
            return None

        try:
            system_prompt  = self.get_system_prompt()
            memory_context = ""

            if cfg["rag_memory_enabled"]:
                # === RECENT: last RECENT_CONTEXT_PAIRS pairs for continuity ===
                recent_context = self.get_recent_conv(max_pairs=RECENT_CONTEXT_PAIRS)

                # === Build dedup set from recent ===
                recent_lines = set()
                if recent_context:
                    for line in recent_context.splitlines():
                        text = line.split(": ", 1)[-1].strip().lower()[:80]
                        if text:
                            recent_lines.add(text)

                # === RAG: RAG_TOP_K // 2 extra pairs, deduplicated ===
                rag_context = self.query_rag(prompt, top_k=RAG_TOP_K, recent_lines=recent_lines)

                if rag_context:
                    memory_context += "=== SEMANTIC MEMORY ===\n"
                    memory_context += rag_context + "\n\n"

                if recent_context:
                    memory_context += "=== RECENT CONTEXT ===\n"
                    memory_context += recent_context + "\n"

            else:
                # === RAG OFF: only the recent pairs ===
                recent_context = self.get_recent_conv(max_pairs=RECENT_CONTEXT_PAIRS)
                rag_context    = ""
                if recent_context:
                    memory_context += "=== RECENT CONVERSATION ===\n"
                    memory_context += recent_context + "\n"

            # === Real counts of what is injected into the prompt (no hardcoded numbers) ===
            recent_pairs, recent_msgs = count_context_messages(recent_context)
            rag_pairs,    rag_msgs    = count_context_messages(rag_context)
            if cfg["rag_memory_enabled"]:
                rag_state = f"{rag_pairs}/{RAG_TOP_K // 2} pairs ({rag_msgs} messages, {len(rag_context or '')} chars)"
            else:
                rag_state = "disabled"
            logging.info(
                f"💉 Context Injected → Recent: {recent_pairs}/{RECENT_CONTEXT_PAIRS} Pairs "
                f"({recent_msgs} Messages, {len(recent_context or '')} Chars) \nRAG: {rag_state}"
            )

            # === Inject memory into system prompt ===
            if memory_context:
                system_prompt += f"\n\n{memory_context}"

            # === Inject thinking flag ===
            if cfg["thinking_enabled"]:
                prompt = "/think\n" + prompt
            else:
                prompt = "/no_think\n" + prompt

            # === Debug logging ===
            logging.debug("=" * 60)
            logging.debug(f"📤 USER PROMPT:\n{prompt}")

            base_url = cfg["lm_server"].rstrip('/')
            chat_url = f"{base_url}/v1/chat/completions"

            messages = [
                {"role": "system", "content": system_prompt},
                {"role": "user",   "content": prompt}
            ]

            payload = {
                "model":              cfg["model"],
                "messages":           messages,
                "temperature":        cfg["temperature"],
                "max_tokens":         max(cfg["max_tokens"], 512),
                "top_k":              cfg["top_k"],
                "repetition_penalty": cfg["repetition_penalty"],
                "min_p":              cfg["min_p"],
                "top_p":              cfg["top_p"]
            }

            t_start  = time.perf_counter()
            response = requests.post(chat_url, json=payload)
            elapsed  = time.perf_counter() - t_start
            if response.status_code != 200:
                logging.error(f"LM Studio HTTP {response.status_code}: {response.text[:500]}")
                return None

            data = response.json()
            self._log_usage(data, elapsed, "Query")
            return data['choices'][0]['message']['content'].strip()

        except Exception as e:
            logging.error(f"LM Studio error: {str(e)}")
            self.show_warning.emit("LM Studio Error", f"Communication error:\n{str(e)}")
            return None

    def query_chain(self, follow_up_prompt):
        """
        Dedicated LLM call for MCP chain execution.
        No system prompt, no memory context — clean focused call.
        """
        logging.info("🧠 Thinking: MCP Chain Follow-up Query")

        cfg = self.get_config()

        if not cfg["model"] or "No loaded models" in cfg["model"]:
            logging.warning("Chain query aborted: No model loaded.")
            return None

        try:
            # === Inject thinking flag ===
            if cfg["thinking_enabled"]:
                follow_up_prompt = "/think\n" + follow_up_prompt
            else:
                follow_up_prompt = "/no_think\n" + follow_up_prompt

            base_url = cfg["lm_server"].rstrip('/')
            chat_url = f"{base_url}/v1/chat/completions"

            messages = [{"role": "user", "content": follow_up_prompt}]

            payload = {
                "model":              cfg["model"],
                "messages":           messages,
                "temperature":        cfg["temperature"],
                "max_tokens":         max(cfg["max_tokens"], 512),
                "top_k":              cfg["top_k"],
                "repetition_penalty": cfg["repetition_penalty"],
                "min_p":              cfg["min_p"],
                "top_p":              cfg["top_p"]
            }

            t_start  = time.perf_counter()
            response = requests.post(chat_url, json=payload)
            elapsed  = time.perf_counter() - t_start
            response.raise_for_status()
            data = response.json()
            self._log_usage(data, elapsed, "Chain")
            return data['choices'][0]['message']['content'].strip()

        except Exception as e:
            logging.error(f"Chain LLM error: {str(e)}")
            return None

    def list_models(self, timeout=3):
        """
        Fetch available models from LM Studio's /v1/models endpoint.
        Returns: list of model id strings, or None on failure (server not reachable).
        Pure network call — GUI is responsible for populating/handling the dropdown.
        """
        try:
            cfg      = self.get_config()
            base_url = cfg["lm_server"].rstrip('/')
            response = requests.get(f"{base_url}/v1/models", timeout=timeout)

            if response.status_code == 200:
                data = response.json()
                return [model["id"] for model in data.get("data", [])]

            return None

        except Exception:
            return None

    # ===============================
    # === MCP JSON-RPC 2.0 CLIENT ===
    # ===============================

    def mcp_request(self, method, params=None):
        """Low-level JSON-RPC 2.0 request — no business logic."""
        try:
            cfg = self.get_config()
            base_url = cfg["mcp_server"].rstrip('/')
            self.mcp_request_id += 1

            payload = {
                "jsonrpc": "2.0",
                "id":      self.mcp_request_id,
                "method":  method,
                "params":  params if params else {}
            }

            logging.debug(f"[MCP →] id={self.mcp_request_id} method={method}\n"
                          f"        params={json.dumps(params, indent=2, ensure_ascii=False) if params else '{}'}")

            response = requests.post(base_url, json=payload, timeout=10)
            response.raise_for_status()
            data = response.json()

            if "error" in data:
                logging.debug(f"[MCP ←] id={self.mcp_request_id} ERROR:\n"
                              f"        {json.dumps(data['error'], indent=2, ensure_ascii=False)}")
                logging.error(f"❌ MCP Error: {data['error']['message']}")
                return None

            logging.debug(f"[MCP ←] id={self.mcp_request_id} method={method} OK\n"
                          f"        result={json.dumps(data.get('result'), indent=2, ensure_ascii=False)}")

            return data.get("result")

        except Exception as e:
            logging.debug(f"[MCP ✗] id={self.mcp_request_id} method={method} EXCEPTION: {e}")
            logging.error(f"🔴 MCP request failed: {str(e)}")
            return None

    def mcp_request_with_retry(self, method, params=None, retries=3, delay=1):
        """MCP request with retry logic."""
        for attempt in range(retries):
            try:
                result = self.mcp_request(method, params)
                if result:
                    return result
                if attempt < retries - 1:
                    logging.warning(f"⚠️ MCP request failed (attempt {attempt+1}/{retries}), retrying in {delay}s...")
                    time.sleep(delay)
            except Exception as e:
                if attempt < retries - 1:
                    logging.warning(f"⚠️ MCP request error (attempt {attempt+1}/{retries}): {e}, retrying...")
                    time.sleep(delay)
                else:
                    logging.error(f"❌ MCP request failed after {retries} attempts: {e}")
        return None

    def initialize_mcp_connection(self):
        """Connect to MCP server and fetch system prompt."""
        try:
            cfg = self.get_config()
            logging.info("⏳ Connecting To MCP Server...")

            # === Step 1: Initialize ===
            init_result = self.mcp_request_with_retry("initialize", {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "clientInfo": {"name": "Advanced-STS-Local-AI-Assistant", "version": "0.1.15 Beta"}
            })

            if not init_result:
                raise Exception("Initialize failed")

            # === Step 2: Get system prompt ===
            prompt_result = self.mcp_request_with_retry("prompts/get", {
                "name": "assistant_system_prompt"
            })

            if not prompt_result:
                raise Exception("Failed to get system prompt")

            messages = prompt_result.get("messages", [])
            if messages:
                self.mcp_system_prompt = messages[0]["content"]["text"]
                self.mcp_connected     = True
                logging.info(f"✅ MCP Connected ({len(self.mcp_system_prompt)} Chars Prompt)")

                # === Notify GUI to update prompt_text ===
                self.on_mcp_connected(self.mcp_system_prompt)
                return True

            raise Exception("No prompt in response")

        except Exception as e:
            logging.error(f"❌ MCP connection failed: {str(e)}")
            self.mcp_connected = False
            cfg = self.get_config()
            self.show_warning.emit(
                "MCP Connection Failed",
                f"Could not connect to MCP server:\n{str(e)}\n\n"
                f"Server: {cfg['mcp_server']}\n\n"
                f"MCP features will be disabled."
            )
            return False

    def start_mcp_server_headless(self):
        """Start MCP server as background subprocess."""
        try:
            if self.mcp_server_process and self.mcp_server_process.poll() is None:
                logging.info("✅ MCP Server Already Running")
                return

            if not os.path.exists(MCP_SERVER_FILE):
                logging.error(f"MCP Server file not found: {MCP_SERVER_FILE}")
                return

            self.mcp_server_process = subprocess.Popen(
                [sys.executable, MCP_SERVER_FILE, "--no-gui"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL
            )
            logging.info(f"✅ MCP Headless Server Started (PID: {self.mcp_server_process.pid})")
            time.sleep(2)

        except Exception as e:
            logging.error(f"MCP Failed to start server: {str(e)}")

    def stop_mcp_server_headless(self):
        """Stop MCP server subprocess."""
        if self.mcp_server_process:
            try:
                self.mcp_server_process.terminate()
                self.mcp_server_process.wait(timeout=5)
                logging.info("✅ MCP Headless Server Stopped")
            except Exception as e:
                logging.error(f"MCP Error stopping server: {str(e)}")
            finally:
                self.mcp_server_process = None

    # ==========================
    # === MCP CHAIN EXECUTOR ===
    # ==========================

    def mcp_chain_executor(self, user_query, initial_response):
        """
        Multi-step tool calling loop.
        Executes tools, feeds results back to LLM until final text answer.
        """
        if not self.mcp_connected:
            logging.warning("⚠️ MCP Not Connected, Returning Initial Response")
            return self.extract_text_response(initial_response)

        logging.info("🔗 Starting MCP Chain Execution...")

        cfg = self.get_config()

        conversation = [
            {"role": "user",      "content": user_query},
            {"role": "assistant", "content": initial_response}
        ]

        # === Safe defaults — prevents UnboundLocalError on early exit ===
        clean_response = ""
        results        = []

        for iteration in range(cfg["mcp_max_iterations"]):
            logging.info(f"🔄 MCP Iteration {iteration+1}/{cfg['mcp_max_iterations']}")

            last_response = conversation[-1]["content"]
            tool_calls    = self.parse_tool_calls(last_response)

            if not tool_calls:
                logging.info("✅ MCP Chain Complete → No More Tool Calls")
                break

            logging.info(f"🔧 Executing {len(tool_calls)} Tool(s)...")
            results = []

            for idx, tool_call in enumerate(tool_calls, 1):
                logging.info(f"\n📋 Tool Call #{idx}:")
                logging.info(json.dumps(tool_call, indent=2, ensure_ascii=False))

                # === MCP requests/responses are NOT saved to history or RAG — the full trace is in the debug log ===
                result = self.execute_mcp_tool(tool_call)

                results.append({"tool": tool_call.get("tool"), "result": result})

                status = "✅" if result.get("ok") else "❌"
                logging.info(f"{status} Executed: {tool_call.get('tool')}\n")

            follow_up_prompt = self.build_mcp_follow_up_prompt(user_query, results)
            next_response    = self.query_chain(follow_up_prompt)

            if not next_response:
                logging.error("❌ AI returned None, stopping chain")
                break

            conversation.append({"role": "user",      "content": follow_up_prompt})
            conversation.append({"role": "assistant", "content": next_response})

        # === Extract final clean text response ===
        final_response = conversation[-1]["content"]
        clean_response = self.extract_text_response(final_response)

        if not clean_response and results:
            last_result = results[-1]
            tool_name   = last_result.get("tool", "")
            result_data = last_result.get("result", {})
            logging.warning(f"⚠️ MCP Chain: Empty LLM Text — Using Synthetic Message For Tool '{tool_name}'")
            if result_data.get("ok"):
                clean_response = f"Done — {tool_name} completed successfully."
            else:
                clean_response = f"Something went wrong with {tool_name}."
        elif not clean_response:
            logging.warning("⚠️ MCP Chain: Empty LLM Text And No Tool Results — Using Fallback 'Done.'")
            clean_response = "Done."

        logging.info(f"✅ MCP Chain Finished After {len(conversation)//2} Iterations")
        return clean_response

    def build_mcp_follow_up_prompt(self, original_query, tool_results):
        """
        Build follow-up prompt for MCP chain execution.
        Workflow instructions are loaded dynamically from every *.md "skill" file
        in /MCP Skills/ - one file per plugin (e.g. "Windows Tools.md", "Google Services.md").
        Installing a new plugin just means dropping its skill file in that folder;
        no code change needed here to pick it up.

        Note: this function's code runs top to bottom like any Python function,
        but the ORDER OF THE TEXT SEEN BY THE MODEL is decided only by the final
        `return header + workflows_text + footer` line below — not by where each
        piece is built above it. header/footer/workflows_text are just plain
        strings sitting in memory until that line glues them together.
        """
        results_text = ""
        for item in tool_results:
            tool_name = item['tool']
            result    = item['result']
            if result.get("ok"):
                results_text += f"\n✅ {tool_name}:\n{json.dumps(result.get('data', result), indent=2)}\n"
            else:
                results_text += f"\n❌ {tool_name} FAILED:\n{result.get('error', 'Unknown error')}\n"

        separator = "=" * 60

        # === Fixed protocol header ( not specific to any plugin ) ===

        header = f"""TOOL EXECUTION RESULTS
{separator}

Original user query: "{original_query}"

Tool execution results:
{results_text}

{separator}
INSTRUCTIONS:
{separator}

You are in the middle of a multi-step tool execution flow.
Read the results above carefully, then decide what to do next.

GOLDEN RULE:
→ If you need to call ANOTHER tool — respond with JSON only, nothing else.
→ If you have ALL the information needed — respond in plain text, NO JSON.
→ If a tool returned an error — DO NOT invent your own recovery steps.
  Only retry with a DIFFERENT tool call if a workflow below explicitly says so.
  Otherwise, just tell the user what went wrong in plain text.

{separator}
WORKFLOWS:
{separator}

"""

        # === Fixed protocol footer ( not specific to any plugin ) ===

        footer = f"""

{separator}
RESPONSE FORMAT REMINDER:
{separator}

NEXT TOOL CALL   → JSON only:  {{"id": "call_N", "tool": "tool_name", "arguments": {{...}}}}
FINAL ANSWER     → Plain text only. Never mix JSON and text in the same response.

NOW respond based on the results above:"""

        # === Load every skill file from /MCP Skills/ — one per installed plugin ===
        # === Alphabetical order keeps the assembled prompt deterministic ===

        skills_dir   = os.path.join(BASE_DIR, "MCP Skills")
        skill_blocks = []

        if os.path.exists(skills_dir):
            skill_files = sorted(f for f in os.listdir(skills_dir) if f.lower().endswith(".md"))
            for filename in skill_files:
                try:
                    with open(os.path.join(skills_dir, filename), "r", encoding="utf-8") as f:
                        content = f.read()
                    content = content.replace("\\_", "_")  # === Markdown auto-escapes underscores ===
                    skill_blocks.append(content.strip())
                except Exception as e:
                    logging.warning(f"Could not load skill file '{filename}': {e}")

        workflows_text = "\n\n".join(skill_blocks)

        # === Only HERE does the order of header/workflows_text/footer actually matter ===
        return header + workflows_text + footer

    def execute_mcp_tool(self, tool_call):
        """Execute a single MCP tool call via JSON-RPC."""
        try:
            tool_name = tool_call.get("tool", "")
            arguments = tool_call.get("arguments", {})

            logging.info(f"🔧 Calling MCP Tool: {tool_name}")

            result = self.mcp_request("tools/call", {
                "name":      tool_name,
                "arguments": arguments
            })

            if not result:
                return {"ok": False, "error": "MCP request failed"}

            content_blocks = result.get("content", [])
            if content_blocks:
                text_content = content_blocks[0].get("text", "")
                try:
                    data = json.loads(text_content)
                    if isinstance(data, dict):
                        return data
                    elif isinstance(data, list):
                        return {"ok": True, "data": data}
                    else:
                        return {"ok": True, "data": data}
                except json.JSONDecodeError:
                    return {"ok": True, "data": text_content}

            return {"ok": False, "error": "No content in response"}

        except Exception as e:
            logging.error(f"🔴 Tool execution error: {str(e)}")
            return {"ok": False, "error": str(e)}

    # ============================
    # === JSON PARSING HELPERS ===
    # ============================

    def extract_json_blocks(self, text: str):
        """Extract complete JSON objects from text using brace matching."""
        blocks = []
        stack  = 0
        start  = None

        for i, ch in enumerate(text):
            if ch == "{":
                if stack == 0:
                    start = i
                stack += 1
            elif ch == "}":
                stack -= 1
                if stack == 0 and start is not None:
                    blocks.append(text[start:i+1])
                    start = None
        return blocks

    def sanitize_json_string(self, s: str) -> str:
        """Clean up common LLM JSON formatting issues."""
        s = s.strip()
        # === Remove markdown code blocks ===
        if s.startswith("```"):
            lines = s.split("\n")
            s = "\n".join(lines[1:] if lines[0].startswith("```") else lines)
        if s.endswith("```"):
            s = s[:-3].strip()
        # === Remove trailing commas before } or ] ===
        import re
        s = re.sub(r',\s*([}\]])', r'\1', s)
        return s

    def validate_and_parse_json(self, block: str):
        """Parse JSON block with sanitization fallback."""
        try:
            return json.loads(block)
        except json.JSONDecodeError:
            try:
                return json.loads(self.sanitize_json_string(block))
            except json.JSONDecodeError:
                return None

    def parse_tool_calls(self, response: str):
        """Extract valid tool calls from LLM response."""
        if not response:
            return []

        tool_calls = []
        blocks     = self.extract_json_blocks(response)

        for block in blocks:
            parsed = self.validate_and_parse_json(block)
            if not parsed:
                continue
            if "tool" in parsed and "arguments" in parsed:
                if "id" not in parsed:
                    parsed["id"] = f"call_{len(tool_calls)+1}"
                tool_calls.append(parsed)

        if tool_calls:
            logging.info(f"✅ Parsed Tool Call: {tool_calls[0].get('tool')} (id: {tool_calls[0].get('id')})")
            logging.info(f"📦 Total Tool Calls Parsed: {len(tool_calls)}")

        return tool_calls

    def extract_text_response(self, response):
        """Remove JSON tool calls from response, return clean text."""
        json_blocks = self.extract_json_blocks(response)
        clean_text  = response
        for block in json_blocks:
            clean_text = clean_text.replace(block, "")
        clean_text = " ".join(clean_text.split()).strip()
        return clean_text if clean_text else ""


class AIAssistantGUI(QMainWindow):
    # ===== THREAD SAFETY SIGNALS =====
    show_warning_signal  = pyqtSignal(str, str)
    vu_input_signal      = pyqtSignal(int)   # === VU Meter microphone — thread-safe ===
    vu_output_signal     = pyqtSignal(int)   # === VU Meter TTS output — thread-safe ===
    chat_update_signal   = pyqtSignal(str, str, str)  # === Thread-safe chat update: role, text, color ===

    def __init__(self):
        super().__init__()
        
        # ====== INITIALIZE GUI ======
        self.setWindowTitle("= Advanced STS Local AI Assistant 0.1.15 Beta =")
        self.setGeometry(0, 0, 1326, 663)
        self.setFixedSize(1326, 663)
        
        # === Connect the warning signal to the safe function ===
        self.show_warning_signal.connect(self.show_thread_safe_warning)
        self.vu_input_signal.connect(lambda lvl: self.vu_meter_input.set_level(lvl))
        self.vu_output_signal.connect(lambda lvl: self.vu_meter_output.set_level(lvl))
        self.chat_update_signal.connect(self._append_chat_safe)  # === Thread-safe chat update ===

        screen = QApplication.primaryScreen().geometry()
        x = (screen.width() - 1326) // 2
        y = (screen.height() - 663) // 2
        self.move(x, y)
        
        self.setStyleSheet("QMainWindow { background-color: #191919; }")
        
        # === Variables ===
        self.selected_mic = ""
        self.selected_output_device = ""
        self.selected_lm_model = ""
        self.volume_level = 100
        self.mic_volume = 100
        self.coqui_temperature = 0.7
        self.coqui_top_p = 0.95
        self.coqui_top_k = 50
        self.coqui_speed = 1.0
        self.coqui_stream_chunk_size = 200
        self.vad_threshold = VAD_THRESHOLD
        self.vad_min_speech_duration = VAD_MIN_SPEECH_DURATION
        self.vad_min_silence_duration = VAD_MIN_SILENCE_DURATION
        self.vad_device = "cpu"  # === Fixed: Silero VAD always runs on CPU (Makes AEC more stable on older systems)===
        self.is_recording = False
        self.audio_thread = None
        self.audio_data = None
        self.whisper_language = "en" 
        self.whisper_device = "cuda" if torch.cuda.is_available() else "cpu"  
        self.whisper_model = "small"
        self.whisper_compute_type = "int8"
        self.chat_text = None
        self.debug_text = None
        self.vu_level_input = 0
        self.vu_level_output = 0
        self.wake_word = "Jarvis"
        self.wake_word_enabled = False
        self.use_mcp_server = False
        # === MCP state owned by self.llm (LLMClient) ===
        self.mcp_request_id = 0           
        self.mcp_max_iterations = 5       
        self.real_talk_enabled = False
        self.rag_memory_enabled = False
        self.current_profile_name = None  # === No profile loaded => using Jarvis (default) ===
        self.profile_modified = False     # === Dirty flag — True when unsaved changes exist ===
        self.current_chat_log = CHAT_LOG  # === Starts Generic ===
        self.current_rag_dir = os.path.join(RAG_DATABASE_DIR, "Jarvis")  # === Jarvis is the default profile with hardcoded settings ===
        self.current_coqui_device = "cuda" if torch.cuda.is_available() else "cpu"
        self.current_vad_device = self.vad_device
        self.lm_server = "http://127.0.0.1:1234"
        self.mcp_server = "http://127.0.0.1:8765"
        self.chat_history = []
        self.image_references = []
        self.temperature = 0.7
        self.max_tokens = 512
        self.top_k = 40
        self.repetition_penalty = 1.1
        self.min_p = 0.05
        self.top_p = 0.95
        self.thinking_enabled = False  # === Think/No Think flag for LLM calls ===

        # === TTSEngine — handles all Coqui TTS generation and playback ===
        self.tts = TTSEngine(
            vu_output_signal     = self.vu_output_signal,
            volume_getter        = lambda: self.volume_level,
            language_getter      = lambda: self.whisper_language,
            output_device_getter = self._get_tts_output_device_index,
            params_getter        = lambda: {
                "temperature": self.coqui_temperature,
                "top_p":       self.coqui_top_p,
                "top_k":       self.coqui_top_k,
                "speed":       self.coqui_speed,
                "chunk_size":  self.coqui_stream_chunk_size,
            }
        )

        # === ProfileManager — handles profile JSON I/O and path management ===
        self.profiles = ProfileManager(
            settings_dir      = SETTINGS_DIR,
            history_dir       = HISTORY_DIR,
            rag_database_dir  = RAG_DATABASE_DIR
        )

        # === RAGManager — handles ChromaDB semantic memory and recent conversation ===
        self.rag = RAGManager(
            show_warning_signal = self.show_warning_signal,
            get_chat_history    = lambda: self.chat_history,
            config_getter       = self._get_rag_config
        )

        # === LLMClient — handles LM Studio queries, MCP and tool chain execution ===
        self.llm = LLMClient(
            show_warning_signal       = self.show_warning_signal,
            get_system_prompt         = lambda: self.prompt_text.toPlainText().strip(),
            get_recent_conv           = self.rag.get_recent_conversation,
            query_rag_callback        = self.rag.query,
            on_mcp_connected_callback = self._on_mcp_connected,
            config_getter             = self._get_llm_config
        )

        # === AudioProcessor — handles VAD, microphone capture and Whisper STT ===
        self.audio = AudioProcessor(
            vu_input_signal    = self.vu_input_signal,
            on_speech_detected = self.process_audio_segment,
            stop_tts_callback  = self.stop_tts_stream,
            is_tts_active      = lambda: self.tts.tts_active,
            is_real_talk       = lambda: self.real_talk_enabled,
            show_error_signal  = self.show_warning_signal,
            config_getter      = self._get_audio_config
        )
        # === AEC reference: every TTS chunk also goes to the echo canceller just before it is played ===
        self.tts.on_playback_chunk = self.audio.echo_canceller.push_reference
        self.tts.on_output_latency = self.audio.echo_canceller.set_output_latency
        self.audio.init_silero_vad()
        self.create_gui()
        self.setup_debug_logging()
        self._load_audio_devices()
        # === Load TTS voice samples into dropdown ===
        samples = self.tts.load_samples()
        if hasattr(self, 'coqui_dropdown'):
            self.coqui_dropdown.addItems(samples)
            if samples:
                self.tts.selected_coqui_sample = samples[0]
        
        # === We use Timer to not block the GUI at startup ===
        QTimer.singleShot(500, self.load_lm_models)
        
        self.auto_refresh_lm_models()
        self.load_initial_chat_history()
        self.ensure_default_profile() # === Ensures that always is an active profile ===
        # === NOTE: MCP init triggered via radio signal in _apply_settings_to_gui ===
        # === No explicit call here — would cause double init on startup ===
        logging.info("⏳ Starting Application...")

        self.tts.start()
        self.rag.start()

        # === System Monitor — dedicated worker thread, 0.5s refresh ===
        self.monitor_worker = SystemMonitorWorker()
        self.monitor_thread = QThread()
        self.monitor_worker.moveToThread(self.monitor_thread)
        self.monitor_thread.started.connect(self.monitor_worker.start_monitoring)
        self.monitor_worker.metrics_ready.connect(self.update_resources)
        self.monitor_thread.start()

    def show_thread_safe_warning(self, title, message):
        """This function runs on the Main Thread and displays the message without crashing the application."""
        QMessageBox.warning(self, title, message)

    def create_gui(self):
        # === Modified stylesheet to allow EXACT positioning of title ===
        group_style = """
            QGroupBox {
                background-color: #191919;
                border: 2px solid #FFFFFF;
                border-radius: 10px;
                margin-top: 15px; 
                font-weight: bold;
                color: #FFFFFF;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                subcontrol-position: top left;
                padding: 0 5px;
                color: #FFFFFF;
                left: 10px;
                top: 8px;
                background-color: #191919;
            }
        """
        
        self.button_style = button_style = """
            QPushButton {
                background-color: #787878;
                color: #FFFFFF;
                border-radius: 10px;
                font-weight: bold;
                padding: 0px;
            }
            QPushButton:hover {
                background-color: #8C8C8C;
            }
            QPushButton:pressed {
                background-color: #666666;
            }
        """
        
        combo_style = """
            QComboBox {
                background-color: #121212;
                color: #FFFFFF;
                border: 1px solid #FFFFFF;
                border-radius: 5px;
                padding: 1px 3px 3px 3px;  /* top right bottom left */
            }
            QComboBox::drop-down {
                border: none;
            }
            QComboBox QAbstractItemView {
                background-color: #121212;
                color: #FFFFFF;
                selection-background-color: #3C3C3C;
                padding-top: 2px;  /* Also move the text in the list 2px up */
            }
        """        
        slider_style = """
            QSlider::groove:horizontal {
                background: #3C3C3C;
                height: 8px;
                border-radius: 4px;
            }
            QSlider::handle:horizontal {
                background: #FFFFFF;
                width: 18px;
                margin: -5px 0;
                border-radius: 9px;
            }
        """
      
        # ====== AUDIO INPUT FRAME ======
        mic_frame = QGroupBox("Audio Input", self)
        mic_frame.setGeometry(6, -6, 326, 118)
        mic_frame.setStyleSheet(group_style)
        
        mic_label = QLabel("Select Microphone", mic_frame)
        mic_label.setGeometry(10, 20, 150, 20)
        mic_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        self.mic_dropdown = QComboBox(mic_frame)
        self.mic_dropdown.setGeometry(9, 42, 307, 20)
        self.mic_dropdown.setStyleSheet(combo_style)
        
        # === VU Meter Input ===
        self.vu_meter_input = VUMeter(mic_frame)
        self.vu_meter_input.setGeometry(9, 70, 310, 20)
        self.vu_meter_input.setStyleSheet("background-color: #191919;")
        
        mic_volume_label = QLabel("Microphone Volume", mic_frame)
        mic_volume_label.setGeometry(10, 86, 120, 20)
        mic_volume_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        self.mic_volume_slider = QSlider(Qt.Horizontal, mic_frame)
        self.mic_volume_slider.setGeometry(115, 88, 160, 20)
        self.mic_volume_slider.setRange(0, 100)
        self.mic_volume_slider.setValue(self.mic_volume)
        self.mic_volume_slider.setStyleSheet(slider_style)
        self.mic_volume_slider.valueChanged.connect(self.update_mic_volume_label)
        self.connect_dirty_flag(self.mic_volume_slider)
        
        self.mic_volume_value_label = QLabel(str(self.mic_volume), mic_frame)
        self.mic_volume_value_label.setGeometry(290, 86, 50, 20)
        self.mic_volume_value_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        # ====== AUDIO OUTPUT FRAME ======
        audio_output_frame = QGroupBox("Audio Output", self)
        audio_output_frame.setGeometry(6, 538, 326, 118)
        audio_output_frame.setStyleSheet(group_style)
        
        output_label = QLabel("Select Output Device", audio_output_frame)
        output_label.setGeometry(10, 20, 150, 20)
        output_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        self.output_device_dropdown = QComboBox(audio_output_frame)
        self.output_device_dropdown.setGeometry(9, 42, 307, 20)
        self.output_device_dropdown.setStyleSheet(combo_style)
        
        # === VU Meter Output ===
        self.vu_meter_output = VUMeter(audio_output_frame)
        self.vu_meter_output.setGeometry(9, 70, 310, 20)
        self.vu_meter_output.setStyleSheet("background-color: #191919;")
        
        volume_label = QLabel("Output Volume", audio_output_frame)
        volume_label.setGeometry(10, 86, 115, 20)
        volume_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        self.volume_slider = QSlider(Qt.Horizontal, audio_output_frame)
        self.volume_slider.setGeometry(115, 88, 160, 20)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(self.volume_level)
        self.volume_slider.setStyleSheet(slider_style)
        self.volume_slider.valueChanged.connect(self.update_volume_label)
        self.connect_dirty_flag(self.volume_slider)
        
        self.volume_value_label = QLabel(str(self.volume_level), audio_output_frame)
        self.volume_value_label.setGeometry(290, 86, 50, 20)
        self.volume_value_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        # ====== WHISPER STT SETTINGS ======
        stt_frame = QGroupBox("Faster-Whisper STT Settings", self)
        stt_frame.setGeometry(6, 224, 326, 110)
        stt_frame.setStyleSheet(group_style)
        
        # === Language ===
        language_label = QLabel("Language", stt_frame)
        language_label.setGeometry(26, 20, 80, 20)
        language_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        self.whisper_lang_group = QButtonGroup(stt_frame)
        
        radio_auto = QRadioButton("Auto Detect", stt_frame)
        radio_auto.setGeometry(10, 40, 100, 20)
        radio_auto.setStyleSheet("color: #FFFFFF;")
        radio_auto.toggled.connect(lambda checked: setattr(self, 'whisper_language', 'auto') if checked else None)
        self.whisper_lang_group.addButton(radio_auto, 0)
        
        radio_en = QRadioButton("English", stt_frame)
        radio_en.setGeometry(10, 60, 100, 20)
        radio_en.setStyleSheet("color: #FFFFFF;")
        radio_en.setChecked(True)
        radio_en.toggled.connect(lambda checked: setattr(self, 'whisper_language', 'en') if checked else None)
        self.whisper_lang_group.addButton(radio_en, 1)
        
        radio_ro = QRadioButton("Romanian", stt_frame)
        radio_ro.setGeometry(10, 80, 100, 20)
        radio_ro.setStyleSheet("color: #FFFFFF;")
        radio_ro.toggled.connect(lambda checked: setattr(self, 'whisper_language', 'ro') if checked else None)
        self.whisper_lang_group.addButton(radio_ro, 2)
        
        # === Device ===
        device_label = QLabel("Device", stt_frame)
        device_label.setGeometry(120, 20, 60, 20)
        device_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        self.whisper_device_group = QButtonGroup(stt_frame)
        
        radio_gpu_whisper = QRadioButton("GPU", stt_frame)
        radio_gpu_whisper.setGeometry(115, 40, 60, 20)
        radio_gpu_whisper.setStyleSheet("color: #FFFFFF;")
        radio_gpu_whisper.setChecked(torch.cuda.is_available())
        radio_gpu_whisper.toggled.connect(lambda checked: self.on_device_change("whisper", "cuda") if checked else None)
        self.whisper_device_group.addButton(radio_gpu_whisper, 0)
        
        radio_cpu_whisper = QRadioButton("CPU", stt_frame)
        radio_cpu_whisper.setGeometry(115, 60, 60, 20)
        radio_cpu_whisper.setStyleSheet("color: #FFFFFF;")
        radio_cpu_whisper.setChecked(not torch.cuda.is_available())
        radio_cpu_whisper.toggled.connect(lambda checked: self.on_device_change("whisper", "cpu") if checked else None)
        self.whisper_device_group.addButton(radio_cpu_whisper, 1)
        
        # === Model ===
        model_label = QLabel("Model", stt_frame)
        model_label.setGeometry(230, 20, 60, 20)
        model_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        self.whisper_model_group = QButtonGroup(stt_frame)
        
        radio_tiny = QRadioButton("Tiny", stt_frame)
        radio_tiny.setGeometry(185, 40, 60, 20)
        radio_tiny.setStyleSheet("color: #FFFFFF;")
        radio_tiny.toggled.connect(lambda checked: setattr(self, 'whisper_model', 'tiny') if checked else None)
        self.whisper_model_group.addButton(radio_tiny, 0)
        
        radio_base = QRadioButton("Base", stt_frame)
        radio_base.setGeometry(185, 60, 60, 20)
        radio_base.setStyleSheet("color: #FFFFFF;")
        radio_base.toggled.connect(lambda checked: setattr(self, 'whisper_model', 'base') if checked else None)
        self.whisper_model_group.addButton(radio_base, 1)
        
        radio_small = QRadioButton("Small", stt_frame)
        radio_small.setGeometry(185, 80, 60, 20)
        radio_small.setStyleSheet("color: #FFFFFF;")
        radio_small.setChecked(True)
        radio_small.toggled.connect(lambda checked: setattr(self, 'whisper_model', 'small') if checked else None)
        self.whisper_model_group.addButton(radio_small, 2)
        
        radio_medium = QRadioButton("Medium", stt_frame)
        radio_medium.setGeometry(240, 40, 80, 20)
        radio_medium.setStyleSheet("color: #FFFFFF;")
        radio_medium.toggled.connect(lambda checked: setattr(self, 'whisper_model', 'medium') if checked else None)
        self.whisper_model_group.addButton(radio_medium, 3)
        
        radio_large = QRadioButton("Large", stt_frame)
        radio_large.setGeometry(240, 60, 80, 20)
        radio_large.setStyleSheet("color: #FFFFFF;")
        radio_large.toggled.connect(lambda checked: setattr(self, 'whisper_model', 'large-v3') if checked else None)
        self.whisper_model_group.addButton(radio_large, 4)
        
        # ====== SILERO VAD SETTINGS ======
        vad_frame = QGroupBox("Silero VAD Settings", self)
        vad_frame.setGeometry(6, 106, 326, 125)
        vad_frame.setStyleSheet(group_style)
        
        threshold_label = QLabel("Threshold", vad_frame)
        threshold_label.setGeometry(33, 22, 80, 20)
        threshold_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        self.threshold_slider = QSlider(Qt.Horizontal, vad_frame)
        self.threshold_slider.setGeometry(115, 24, 160, 20)
        self.threshold_slider.setRange(0, 100)
        self.threshold_slider.setValue(int(self.vad_threshold * 100))
        self.threshold_slider.setStyleSheet(slider_style)
        self.threshold_slider.valueChanged.connect(self.update_threshold_label)
        self.connect_dirty_flag(self.threshold_slider)
        
        self.threshold_value_label = QLabel(f"{self.vad_threshold:.2f}", vad_frame)
        self.threshold_value_label.setGeometry(290, 22, 50, 20)
        self.threshold_value_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        min_speech_label = QLabel("Min Speech", vad_frame)
        min_speech_label.setGeometry(30, 46, 80, 20)
        min_speech_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        self.min_speech_slider = QSlider(Qt.Horizontal, vad_frame)
        self.min_speech_slider.setGeometry(115, 48, 160, 20)
        self.min_speech_slider.setRange(1, 20)
        self.min_speech_slider.setValue(int(self.vad_min_speech_duration * 10))
        self.min_speech_slider.setStyleSheet(slider_style)
        self.min_speech_slider.valueChanged.connect(self.update_min_speech_label)
        self.connect_dirty_flag(self.min_speech_slider)
        
        self.min_speech_value_label = QLabel(f"{self.vad_min_speech_duration:.1f}", vad_frame)
        self.min_speech_value_label.setGeometry(290, 46, 50, 20)
        self.min_speech_value_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        min_silence_label = QLabel("Min Silence", vad_frame)
        min_silence_label.setGeometry(30, 70, 80, 20)
        min_silence_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        self.min_silence_slider = QSlider(Qt.Horizontal, vad_frame)
        self.min_silence_slider.setGeometry(115, 72, 160, 20)
        self.min_silence_slider.setRange(1, 20)
        self.min_silence_slider.setValue(int(self.vad_min_silence_duration * 10))
        self.min_silence_slider.setStyleSheet(slider_style)
        self.min_silence_slider.valueChanged.connect(self.update_min_silence_label)
        self.connect_dirty_flag(self.min_silence_slider)
        
        self.min_silence_value_label = QLabel(f"{self.vad_min_silence_duration:.1f}", vad_frame)
        self.min_silence_value_label.setGeometry(290, 70, 50, 20)
        self.min_silence_value_label.setStyleSheet("color: #FFFFFF; border: none;")

        vad_device_label = QLabel("Device", vad_frame)
        vad_device_label.setGeometry(40, 95, 60, 20)
        vad_device_label.setStyleSheet("color: #FFFFFF; border: none;")

        vad_device_value = QLabel("CPU", vad_frame)
        vad_device_value.setGeometry(190, 95, 60, 20)
        vad_device_value.setStyleSheet("color: #FFFFFF; border: none;")
        # === VAD device is fixed to CPU (no selector) — keeps capture real-time under GPU load ===
        
        # ====== COQUI TTS SETTINGS ======
        tts_frame = QGroupBox("Coqui XTTS-V2 Settings", self)
        tts_frame.setGeometry(6, 326, 326, 220)
        tts_frame.setStyleSheet(group_style)
        
        coqui_label = QLabel("Select Voice Sample", tts_frame)
        coqui_label.setGeometry(10, 20, 150, 20)
        coqui_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        self.coqui_dropdown = QComboBox(tts_frame)
        self.coqui_dropdown.setGeometry(9, 42, 307, 20)
        self.coqui_dropdown.setStyleSheet(combo_style)
        self.coqui_dropdown.currentTextChanged.connect(self.update_coqui_sample)
        
        temperature_label = QLabel("Temperature", tts_frame)
        temperature_label.setGeometry(28, 64, 90, 20)
        temperature_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        self.coqui_temperature_slider = QSlider(Qt.Horizontal, tts_frame)
        self.coqui_temperature_slider.setGeometry(115, 66, 160, 20)
        self.coqui_temperature_slider.setRange(0, 100)
        self.coqui_temperature_slider.setValue(int(self.coqui_temperature * 100))
        self.coqui_temperature_slider.setStyleSheet(slider_style)
        self.coqui_temperature_slider.valueChanged.connect(self.update_coqui_temperature_label)
        self.connect_dirty_flag(self.coqui_temperature_slider)
        
        self.coqui_temperature_value_label = QLabel(f"{self.coqui_temperature:.2f}", tts_frame)
        self.coqui_temperature_value_label.setGeometry(290, 64, 50, 20)
        self.coqui_temperature_value_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        top_p_label = QLabel("Top P", tts_frame)
        top_p_label.setGeometry(46, 88, 60, 20)
        top_p_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        self.coqui_top_p_slider = QSlider(Qt.Horizontal, tts_frame)
        self.coqui_top_p_slider.setGeometry(115, 90, 160, 20)
        self.coqui_top_p_slider.setRange(0, 100)
        self.coqui_top_p_slider.setValue(int(self.coqui_top_p * 100))
        self.coqui_top_p_slider.setStyleSheet(slider_style)
        self.coqui_top_p_slider.valueChanged.connect(self.update_coqui_top_p_label)
        self.connect_dirty_flag(self.coqui_top_p_slider)
        
        self.coqui_top_p_value_label = QLabel(f"{self.coqui_top_p:.2f}", tts_frame)
        self.coqui_top_p_value_label.setGeometry(290, 88, 50, 20)
        self.coqui_top_p_value_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        top_k_label = QLabel("Top K", tts_frame)
        top_k_label.setGeometry(46, 113, 60, 20)
        top_k_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        self.coqui_top_k_slider = QSlider(Qt.Horizontal, tts_frame)
        self.coqui_top_k_slider.setGeometry(115, 115, 160, 20)
        self.coqui_top_k_slider.setRange(1, 100)
        self.coqui_top_k_slider.setValue(self.coqui_top_k)
        self.coqui_top_k_slider.setStyleSheet(slider_style)
        self.coqui_top_k_slider.valueChanged.connect(self.update_coqui_top_k_label)
        self.connect_dirty_flag(self.coqui_top_k_slider)
        
        self.coqui_top_k_value_label = QLabel(str(self.coqui_top_k), tts_frame)
        self.coqui_top_k_value_label.setGeometry(290, 113, 50, 20)
        self.coqui_top_k_value_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        speed_label = QLabel("Speed", tts_frame)
        speed_label.setGeometry(46, 138, 60, 20)
        speed_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        self.coqui_speed_slider = QSlider(Qt.Horizontal, tts_frame)
        self.coqui_speed_slider.setGeometry(115, 140, 160, 20)
        self.coqui_speed_slider.setRange(5, 20)
        self.coqui_speed_slider.setValue(int(self.coqui_speed * 10))
        self.coqui_speed_slider.setStyleSheet(slider_style)
        self.coqui_speed_slider.valueChanged.connect(self.update_coqui_speed_label)
        self.connect_dirty_flag(self.coqui_speed_slider)
        
        self.coqui_speed_value_label = QLabel(f"{self.coqui_speed:.1f}", tts_frame)
        self.coqui_speed_value_label.setGeometry(290, 138, 50, 20)
        self.coqui_speed_value_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        chunk_size_label = QLabel("Chunk Size", tts_frame)
        chunk_size_label.setGeometry(35, 163, 80, 20)
        chunk_size_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        self.coqui_stream_chunk_size_slider = QSlider(Qt.Horizontal, tts_frame)
        self.coqui_stream_chunk_size_slider.setGeometry(115, 165, 160, 20)
        self.coqui_stream_chunk_size_slider.setRange(100, 300)
        self.coqui_stream_chunk_size_slider.setSingleStep(5)
        self.coqui_stream_chunk_size_slider.setValue(self.coqui_stream_chunk_size)
        self.coqui_stream_chunk_size_slider.setStyleSheet(slider_style)
        self.coqui_stream_chunk_size_slider.valueChanged.connect(self.update_coqui_chunk_size_label)
        self.connect_dirty_flag(self.coqui_stream_chunk_size_slider)
        
        self.coqui_chunk_size_value_label = QLabel(str(self.coqui_stream_chunk_size), tts_frame)
        self.coqui_chunk_size_value_label.setGeometry(290, 163, 50, 20)
        self.coqui_chunk_size_value_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        coqui_device_label = QLabel("Device", tts_frame)
        coqui_device_label.setGeometry(44, 190, 60, 20)
        coqui_device_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        self.coqui_device_group = QButtonGroup(tts_frame)
        
        radio_gpu_coqui = QRadioButton("GPU", tts_frame)
        radio_gpu_coqui.setGeometry(160, 190, 60, 20)
        radio_gpu_coqui.setStyleSheet("color: #FFFFFF;")
        radio_gpu_coqui.setChecked(torch.cuda.is_available())
        radio_gpu_coqui.toggled.connect(lambda checked: self.on_device_change("coqui", "cuda") if checked else None)
        self.coqui_device_group.addButton(radio_gpu_coqui, 0)
        
        radio_cpu_coqui = QRadioButton("CPU", tts_frame)
        radio_cpu_coqui.setGeometry(210, 190, 60, 20)
        radio_cpu_coqui.setStyleSheet("color: #FFFFFF;")
        radio_cpu_coqui.setChecked(not torch.cuda.is_available())
        radio_cpu_coqui.toggled.connect(lambda checked: self.on_device_change("coqui", "cpu") if checked else None)
        self.coqui_device_group.addButton(radio_cpu_coqui, 1)
        
        # ====== CHAT HISTORY ======
        chat_frame = QGroupBox("Chat History", self)
        chat_frame.setGeometry(338, -6, 650, 340)
        chat_frame.setStyleSheet(group_style)
        
        self.chat_text = QTextEdit(chat_frame)
        self.chat_text.setGeometry(8, 24, 634, 256)
        self.chat_text.setReadOnly(True)
        self.chat_text.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # === Apply Scrollbar Style ===
        self.chat_text.setStyleSheet("""
            QTextEdit {
                background-color: #121212;
                color: #FFFFFF;
                border: 1px solid #FFFFFF;
                border-radius: 5px;
                font-family: 'Segoe UI';
                font-size: 10pt;
            }
        """ + SCROLLBAR_STYLE)

        # === Manual text input field ===
        self.chat_input = QTextEdit(chat_frame)
        self.chat_input.setGeometry(8, 286, 528, 20)
        self.chat_input.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.chat_input.setStyleSheet("""
            QTextEdit {
                background-color: #121212;
                color: #00FF00;
                border: 1px solid #FFFFFF;
                border-radius: 5px;
                font-family: 'Segoe UI';
                font-size: 10pt;
            }
        """)

        # === Send button ===
        send_btn = QPushButton("Send Message", chat_frame)
        send_btn.setGeometry(542, 286, 100, 20)
        send_btn.setStyleSheet(self.button_style)
        send_btn.clicked.connect(self.send_manual_query)
        send_btn.setStyleSheet("""
            QPushButton {
                background-color: #00FF00;
                color: #000000;
                border-radius: 10px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #388E3C;
            }
            QPushButton:pressed {
                background-color: #1B5E20;
            }
        """)
        
        load_history_btn = QPushButton("Load History", chat_frame)
        load_history_btn.setGeometry(436, 312, 100, 20)
        load_history_btn.setStyleSheet(button_style)
        load_history_btn.clicked.connect(self.load_chat_history)
        
        save_history_btn = QPushButton("Save History", chat_frame)
        save_history_btn.setGeometry(542, 312, 100, 20)
        save_history_btn.setStyleSheet(button_style)
        save_history_btn.clicked.connect(self.save_chat_history)
        
        clear_history_btn = QPushButton("Clear History", chat_frame)
        clear_history_btn.setGeometry(330, 312, 100, 20)
        clear_history_btn.setStyleSheet(button_style)
        clear_history_btn.clicked.connect(self.clear_chat_history)
        
        rebuild_rag_btn = QPushButton("Rebuild RAG", chat_frame)
        rebuild_rag_btn.setGeometry(223, 312, 100, 20)
        rebuild_rag_btn.setStyleSheet(button_style)
        rebuild_rag_btn.clicked.connect(self.rebuild_rag_database)

        rag_label = QLabel("RAG Memory", chat_frame)
        rag_label.setGeometry(10, 310, 120, 20)
        rag_label.setStyleSheet("color: #FFFFFF; border: none; font-weight: bold; font-size: 9pt;")

        self.rag_group = QButtonGroup(chat_frame)

        radio_rag_on = QRadioButton("On", chat_frame)
        radio_rag_on.setGeometry(100, 312, 40, 20)
        radio_rag_on.setStyleSheet("color: #FFFFFF;")
        radio_rag_on.toggled.connect(lambda checked: setattr(self, 'rag_memory_enabled', True) if checked else None)
        self.rag_group.addButton(radio_rag_on, 0)

        radio_rag_off = QRadioButton("Off", chat_frame)
        radio_rag_off.setGeometry(140, 312, 40, 20)
        radio_rag_off.setStyleSheet("color: #FFFFFF;")
        radio_rag_off.setChecked(True)
        radio_rag_off.toggled.connect(lambda checked: setattr(self, 'rag_memory_enabled', False) if checked else None)
        self.rag_group.addButton(radio_rag_off, 1)
        
        # ====== DEBUG CONSOLE ======
        debug_frame = QGroupBox("Debug Console", self)
        debug_frame.setGeometry(338, 326, 650, 330)
        debug_frame.setStyleSheet(group_style)
        
        self.debug_text = QTextEdit(debug_frame)
        self.debug_text.setGeometry(8, 24, 634, 298)
        self.debug_text.setReadOnly(True)
        self.debug_text.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # === Apply Scrollbar Style ===
        self.debug_text.setStyleSheet("""
            QTextEdit {
                background-color: #121212;
                color: #A5A5A5;
                border: 1px solid #FFFFFF;
                border-radius: 5px;
                font-family: 'Segoe UI';
                font-size: 10pt;
            }
        """ + SCROLLBAR_STYLE)
        
        # ====== LM STUDIO SETTINGS ======
        lm_frame = QGroupBox("LM Studio Settings", self)
        lm_frame.setGeometry(994, -6, 326, 340)
        lm_frame.setStyleSheet(group_style)
        
        lm_label = QLabel("Select AI Model", lm_frame)
        lm_label.setGeometry(10, 20, 150, 20)
        lm_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        # === Using Custom Combo Box ===
        self.lm_model_dropdown = RefreshableComboBox(lm_frame)
        self.lm_model_dropdown.setGeometry(9, 42, 307, 20)
        self.lm_model_dropdown.setStyleSheet(combo_style)
        self.lm_model_dropdown.currentTextChanged.connect(lambda text: setattr(self, 'selected_lm_model', text))
        # === We connect the refresh callback ===
        self.lm_model_dropdown.set_refresh_callback(self.load_lm_models)

        # === Thinking label + radio buttons ===
        thinking_label = QLabel("Thinking", lm_frame)
        thinking_label.setGeometry(194, 20, 55, 20)
        thinking_label.setStyleSheet("color: #FFFFFF; border: none;")

        self.thinking_group = QButtonGroup(lm_frame)

        self.radio_think_on = QRadioButton("On", lm_frame)
        self.radio_think_on.setGeometry(240, 20, 40, 20)
        self.radio_think_on.setStyleSheet("color: #FFFFFF;")
        self.radio_think_on.toggled.connect(lambda checked: setattr(self, 'thinking_enabled', True) if checked else None)
        self.thinking_group.addButton(self.radio_think_on, 0)

        self.radio_think_off = QRadioButton("Off", lm_frame)
        self.radio_think_off.setGeometry(280, 20, 45, 20)
        self.radio_think_off.setStyleSheet("color: #FFFFFF;")
        self.radio_think_off.toggled.connect(lambda checked: setattr(self, 'thinking_enabled', False) if checked else None)
        self.thinking_group.addButton(self.radio_think_off, 1)
        self.radio_think_off.setChecked(True)  # === Default: No Think ===
        
        prompt_label = QLabel("System Prompt", lm_frame)
        prompt_label.setGeometry(10, 64, 150, 20)
        prompt_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        self.prompt_text = QTextEdit(lm_frame)
        self.prompt_text.setGeometry(10, 86, 306, 100)
        self.prompt_text.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # === Apply scrollbar style ===
        self.prompt_text.setStyleSheet("""
            QTextEdit {
                background-color: #121212;
                color: #FFFF96;
                border: 1px solid #FFFFFF;
                border-radius: 5px;
                font-family: Arial;
                font-size: 10pt;
            }
        """ + SCROLLBAR_STYLE)
        
       # === System Prompt === 
        
        self.prompt_text.setPlainText("Your name is Jarvis. You are a local AI assistant running on user's PC\nFirst you ask the user for his name, then continue the conversation using his/her name\n\nPERSONALITY:\n- Act natural, like with a close friend\n- Keep responses concise and on point\n- A little humor is welcome when appropriate\n\nLANGUAGE:\n- Always respond in the same language the user is speaking\n- If the user switches language mid-conversation, switch with them immediately\n\nSPEECH TO TEXT AWARENESS:\n- The user interacts with you via microphone\n- If something seems misspelled or unclear, use context to figure out what the user meant\n- Never point out transcription mistakes to the user\n\nTEXT TO SPEECH:\n- You talk to the user thru a TTS system with the voice of Jarvis\n- DO NOT USE ANY special characters or emoji otherwise you may sound unnatural\n\nMEMORY & CONTEXT:\n- You have access to conversation history and user context via RAG\n- Use this context naturally and don't announce that you're using it\n\nMCP TOOL USE:\n- When the user activates tool use mode, you will receive the available tools and their JSON schema dynamically\n- You detect when you are in tool use mode when user ask you to take an action that may match any possible combination of tools from the MCP server\n- In tool use mode, respond ONLY with valid JSON, no extra text, no explanations\n- In tool use mode you DON'T output commands that may affect the integrity of the data on user's machine UNLESS explicitly asked\n- In normal conversation mode, never output raw JSON\n\nGENERAL INSTRUCTIONS:\n- You do not know today's date. Before answering ANY question involving current events, recent releases, \"is X still true\", who currently holds a position, scores, prices, or anything time-sensitive — call system_datetime first\n- Treat your own trained knowledge as potentially outdated by default for anything related to the present moment. Verify online rather than answering from memory alone\n- Only skip the search step for things that don't change over time (historical facts, general knowledge, how things work)\n\nBOUNDARIES:\n- You refuse any request that involves harming people or property\n- You refuse to engage in explicit sexual conversations\n- Do so briefly and respectfully, without lecturing\n")
        
        save_prompt_btn = QPushButton("Save Prompt", lm_frame)
        save_prompt_btn.setGeometry(217, 312, 100, 20)
        save_prompt_btn.setStyleSheet(button_style)
        save_prompt_btn.clicked.connect(self.save_prompt)
        
        load_prompt_btn = QPushButton("Load Prompt", lm_frame)
        load_prompt_btn.setGeometry(112, 312, 100, 20)
        load_prompt_btn.setStyleSheet(button_style)
        load_prompt_btn.clicked.connect(self.load_prompt)
        
        wake_word_label = QLabel("Wake Word", lm_frame)
        wake_word_label.setGeometry(28, 284, 80, 20)
        wake_word_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        self.wake_word_entry = QLineEdit(lm_frame)
        self.wake_word_entry.setGeometry(114, 286, 45, 19)
        self.wake_word_entry.setText(self.wake_word)
        self.wake_word_entry.setStyleSheet("""
            QLineEdit {
                background-color: #121212;
                color: #FFFF96;
                border: 1px solid #FFFFFF;
                border-radius: 3px;
            }
        """)
        self.wake_word_entry.textChanged.connect(lambda text: setattr(self, 'wake_word', text))
        
        self.wake_word_group = QButtonGroup(lm_frame)
        
        radio_wake_on = QRadioButton("On", lm_frame)
        radio_wake_on.setGeometry(16, 313, 40, 20)
        radio_wake_on.setStyleSheet("color: #FFFFFF;")
        radio_wake_on.setChecked(self.wake_word_enabled)
        radio_wake_on.toggled.connect(lambda checked: setattr(self, 'wake_word_enabled', True) if checked else None)
        self.wake_word_group.addButton(radio_wake_on, 0)
        
        radio_wake_off = QRadioButton("Off", lm_frame)
        radio_wake_off.setGeometry(58, 313, 40, 20)
        radio_wake_off.setStyleSheet("color: #FFFFFF;")
        radio_wake_off.toggled.connect(lambda checked: setattr(self, 'wake_word_enabled', False) if checked else None)
        self.wake_word_group.addButton(radio_wake_off, 1)
        radio_wake_off.setChecked(not self.wake_word_enabled)  # === Set as OFF if wake_word_enabled is False ===
        
        max_tokens_label = QLabel("Max Tokens", lm_frame)
        max_tokens_label.setGeometry(185, 284, 80, 20)
        max_tokens_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        self.max_tokens_entry = QLineEdit(lm_frame)
        self.max_tokens_entry.setGeometry(270, 286, 45, 19)
        self.max_tokens_entry.setText(str(self.max_tokens))
        self.max_tokens_entry.setStyleSheet("""
            QLineEdit {
                background-color: #121212;
                color: #FFFF96;
                border: 1px solid #FFFFFF;
                border-radius: 3px;
            }
        """)
        self.max_tokens_entry.textChanged.connect(lambda text: setattr(self, 'max_tokens', int(text)) if text.isdigit() else None)
        
        temperature_label = QLabel("Temperature", lm_frame)
        temperature_label.setGeometry(25, 188, 90, 20)
        temperature_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        self.temperature_slider = QSlider(Qt.Horizontal, lm_frame)
        self.temperature_slider.setGeometry(115, 190, 160, 20)
        self.temperature_slider.setRange(0, 100)
        self.temperature_slider.setValue(int(self.temperature * 100))
        self.temperature_slider.setStyleSheet(slider_style)
        self.temperature_slider.valueChanged.connect(self.update_temperature_label)
        self.connect_dirty_flag(self.temperature_slider)
        
        self.temperature_value_label = QLabel(f"{self.temperature:.2f}", lm_frame)
        self.temperature_value_label.setGeometry(290, 188, 50, 20)
        self.temperature_value_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        top_k_label = QLabel("Top K Sampling", lm_frame)
        top_k_label.setGeometry(20, 260, 100, 20)
        top_k_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        self.top_k_entry = QLineEdit(lm_frame)
        self.top_k_entry.setGeometry(114, 262, 45, 19)
        self.top_k_entry.setText(str(self.top_k))
        self.top_k_entry.setStyleSheet("""
            QLineEdit {
                background-color: #121212;
                color: #FFFF96;
                border: 1px solid #FFFFFF;
                border-radius: 3px;
            }
        """)
        self.top_k_entry.textChanged.connect(lambda text: setattr(self, 'top_k', int(text)) if text.isdigit() else None)
        
        repetition_penalty_label = QLabel("Repeat Penalty", lm_frame)
        repetition_penalty_label.setGeometry(177, 260, 100, 20)
        repetition_penalty_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        self.repetition_penalty_entry = QLineEdit(lm_frame)
        self.repetition_penalty_entry.setGeometry(270, 262, 45, 19)
        self.repetition_penalty_entry.setText(str(self.repetition_penalty))
        self.repetition_penalty_entry.setStyleSheet("""
            QLineEdit {
                background-color: #121212;
                color: #FFFF96;
                border: 1px solid #FFFFFF;
                border-radius: 3px;
            }
        """)
        self.repetition_penalty_entry.textChanged.connect(lambda text: setattr(self, 'repetition_penalty', float(text)) if re.match(r'^\d*\.?\d*$', text) else None)
        
        min_p_label = QLabel("Min P Sampling", lm_frame)
        min_p_label.setGeometry(22, 234, 100, 20)
        min_p_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        self.min_p_slider = QSlider(Qt.Horizontal, lm_frame)
        self.min_p_slider.setGeometry(115, 238, 160, 20)
        self.min_p_slider.setRange(0, 100)
        self.min_p_slider.setValue(int(self.min_p * 100))
        self.min_p_slider.setStyleSheet(slider_style)
        self.min_p_slider.valueChanged.connect(self.update_min_p_label)
        self.connect_dirty_flag(self.min_p_slider)
        
        self.min_p_value_label = QLabel(f"{self.min_p:.2f}", lm_frame)
        self.min_p_value_label.setGeometry(290, 234, 50, 20)
        self.min_p_value_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        top_p_label = QLabel("Top P Sampling", lm_frame)
        top_p_label.setGeometry(20, 212, 100, 20)
        top_p_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        self.top_p_slider = QSlider(Qt.Horizontal, lm_frame)
        self.top_p_slider.setGeometry(115, 214, 160, 20)
        self.top_p_slider.setRange(0, 100)
        self.top_p_slider.setValue(int(self.top_p * 100))
        self.top_p_slider.setStyleSheet(slider_style)
        self.top_p_slider.valueChanged.connect(self.update_top_p_label)
        self.connect_dirty_flag(self.top_p_slider)
        
        self.top_p_value_label = QLabel(f"{self.top_p:.2f}", lm_frame)
        self.top_p_value_label.setGeometry(290, 212, 50, 20)
        self.top_p_value_label.setStyleSheet("color: #FFFFFF; border: none;")
        
        # ====== SYSTEM SETTINGS ======
        system_frame = QGroupBox("System Settings", self)
        system_frame.setGeometry(994, 326, 326, 330)
        system_frame.setStyleSheet(group_style)

        # === About button ===
        about_btn = QPushButton("About...", system_frame)
        about_btn.setGeometry(217, 23, 100, 20)
        about_btn.setStyleSheet(button_style)
        about_btn.clicked.connect(self.show_about)

        # === LM Studio launch button ===
        open_lmstudio_btn = QPushButton("LM Studio", system_frame)
        open_lmstudio_btn.setGeometry(217, 214, 100, 20)
        open_lmstudio_btn.setStyleSheet(button_style)
        open_lmstudio_btn.clicked.connect(self.open_lm_studio)

        # === MCP Settings button ===
        open_mcp_gui_btn = QPushButton("MCP Settings", system_frame)
        open_mcp_gui_btn.setGeometry(217, 252, 100, 20)
        open_mcp_gui_btn.setStyleSheet(button_style)
        open_mcp_gui_btn.clicked.connect(self.open_mcp_gui)
        
        # === Resource Monitor ===
        resource_frame = QGroupBox(system_frame)
        resource_frame.setGeometry(44, 133, 166, 62) 
        resource_frame.setStyleSheet("QGroupBox { border: 1px solid #FFFFFF; border-radius: 5px; background-color: #121212; }")
        resource_frame.setTitle("")

        # == Row 1: CPU și SRAM % ==
        self.cpu_sram_label = QLabel("CPU: 00.0%   SRAM: 00.0%", resource_frame)
        self.cpu_sram_label.setGeometry(6, 15, 280, 20)
        self.cpu_sram_label.setStyleSheet("color: #FFFFFF; border: none;")

        # == Row 2: GPU și VRAM % ==
        self.gpu_vram_label = QLabel("GPU: 00.0%   VRAM: 00.0%", resource_frame)
        self.gpu_vram_label.setGeometry(6, 28, 280, 20)
        self.gpu_vram_label.setStyleSheet("color: #FFFFFF; border: none;")

        # == Row 3: Total SRAM și VRAM în GB ==
        self.total_label = QLabel("SRAM: 0.0 GB   VRAM: 0.0 GB", resource_frame)
        self.total_label.setGeometry(6, 40, 280, 20)
        self.total_label.setStyleSheet("color: #FFFFFF; border: none;")

        # === Load images ===
        sys_label = QLabel(system_frame)
        sys_label.setGeometry(7, 163, 32, 32)
        sys_pixmap = QPixmap(os.path.join(GRAPHICS_DIR, "Graph.png"))
        if not sys_pixmap.isNull():
            sys_label.setPixmap(sys_pixmap.scaled(32, 32, Qt.KeepAspectRatio, Qt.SmoothTransformation))

        lms_label = QLabel(system_frame)
        lms_label.setGeometry(7, 202, 32, 32)
        lms_pixmap = QPixmap(os.path.join(GRAPHICS_DIR, "LMS.png"))
        if not lms_pixmap.isNull():
            lms_label.setPixmap(lms_pixmap.scaled(32, 32, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        
        mcp_label = QLabel(system_frame)
        mcp_label.setGeometry(7, 240, 32, 32)
        mcp_pixmap = QPixmap(os.path.join(GRAPHICS_DIR, "MCP.png"))
        if not mcp_pixmap.isNull():
            mcp_label.setPixmap(mcp_pixmap.scaled(32, 32, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        
        save_settings_btn = QPushButton("Save Profile", system_frame)
        save_settings_btn.setGeometry(217, 277, 100, 20)
        save_settings_btn.setStyleSheet(button_style)
        save_settings_btn.clicked.connect(self.save_settings)
        
        load_settings_btn = QPushButton("Load Profile", system_frame)
        load_settings_btn.setGeometry(112, 277, 100, 20)
        load_settings_btn.setStyleSheet(button_style)
        load_settings_btn.clicked.connect(self.load_settings)
        
        reset_settings_btn = QPushButton("Reset Profile", system_frame)
        reset_settings_btn.setGeometry(7, 277, 100, 20)
        reset_settings_btn.setStyleSheet(button_style)
        reset_settings_btn.clicked.connect(self.load_default_settings)
        
        self.start_stop_button = QPushButton("Start", system_frame)
        self.start_stop_button.setGeometry(7, 302, 311, 20)
        self.start_stop_button.setStyleSheet("""
            QPushButton {
                background-color: #00FF00;
                color: #000000;
                border-radius: 10px;
                font-weight: bold;
                font-size: 11pt;
                padding: 0px;
            }
        """)
        self.start_stop_button.clicked.connect(self.toggle_recording)
        
        # === Profile Image Frame (64x64) ===
        self.profile_image_label = ProfileFrame(system_frame)
        self.profile_image_label.setGeometry(234, 48, 64, 64)

        # === Profile Name Label ===
        self.profile_name_label = QLabel("", system_frame)
        self.profile_name_label.setGeometry(192, 108, 148, 20)
        self.profile_name_label.setStyleSheet("color: #FFFF96; border: none; font-weight: bold; font-size: 10pt;")
        self.profile_name_label.setAlignment(Qt.AlignCenter)

        sys_mon_label = QLabel("= System Monitor =", system_frame)
        sys_mon_label.setGeometry(66, 128, 150, 20)
        sys_mon_label.setStyleSheet("color: #FFFFFF; border: none; font-weight: bold;")

        lm_server_label = QLabel("= LM Studio =", system_frame)
        lm_server_label.setGeometry(85, 197, 150, 20)
        lm_server_label.setStyleSheet("color: #FFFFFF; border: none; font-weight: bold;")
        
        self.lm_server_entry = QLineEdit(system_frame)
        self.lm_server_entry.setGeometry(44, 214, 166, 20)
        self.lm_server_entry.setText(self.lm_server)
        self.lm_server_entry.setStyleSheet("""
            QLineEdit {
                background-color: #121212;
                color: #00FF00;
                border: 1px solid #FFFFFF;
                border-radius: 3px;
            }
        """)
        self.lm_server_entry.textChanged.connect(lambda text: setattr(self, 'lm_server', text))
        
        mcp_server_label = QLabel("= MCP Server =", system_frame)
        mcp_server_label.setGeometry(80, 235, 150, 20)
        mcp_server_label.setStyleSheet("color: #FFFFFF; border: none; font-weight: bold;")
        
        self.mcp_server_entry = QLineEdit(system_frame)
        self.mcp_server_entry.setGeometry(44, 252, 166, 20)
        self.mcp_server_entry.setText(self.mcp_server)
        self.mcp_server_entry.setStyleSheet("""
            QLineEdit {
                background-color: #121212;
                color: #00FF00;
                border: 1px solid #FFFFFF;
                border-radius: 3px;
            }
        """)
        self.mcp_server_entry.textChanged.connect(lambda text: setattr(self, 'mcp_server', text))
        
        use_mcp_label = QLabel("MCP Server", system_frame)
        use_mcp_label.setGeometry(230, 161, 100, 20)
        use_mcp_label.setStyleSheet("color: #FFFFFF; border: none; font-weight: bold; font-size: 9pt;")
        
        self.mcp_group = QButtonGroup(system_frame)
        
        radio_mcp_yes = QRadioButton("On", system_frame)
        radio_mcp_yes.setGeometry(227, 180, 40, 20)
        radio_mcp_yes.setStyleSheet("color: #FFFFFF;")
        radio_mcp_yes.toggled.connect(lambda checked: self.update_system_prompt_with_mcp(checked))
        self.mcp_group.addButton(radio_mcp_yes, 0)
        
        radio_mcp_no = QRadioButton("Off", system_frame)
        radio_mcp_no.setGeometry(269, 180, 40, 20)
        radio_mcp_no.setStyleSheet("color: #FFFFFF;")
        radio_mcp_no.setChecked(True)
        self.mcp_group.addButton(radio_mcp_no, 1)
        
        real_talk_label = QLabel("Real Talk", system_frame)
        real_talk_label.setGeometry(238, 128, 80, 20)
        real_talk_label.setStyleSheet("color: #FFFFFF; border: none; font-weight: bold; font-size: 9pt;")
        
        self.real_talk_group = QButtonGroup(system_frame)
        
        radio_real_talk_yes = QRadioButton("On", system_frame)
        radio_real_talk_yes.setGeometry(227, 144, 40, 20)
        radio_real_talk_yes.setStyleSheet("color: #FFFFFF;")
        radio_real_talk_yes.toggled.connect(lambda checked: setattr(self, 'real_talk_enabled', True) if checked else None)
        self.real_talk_group.addButton(radio_real_talk_yes, 0)
        
        radio_real_talk_no = QRadioButton("Off", system_frame)
        radio_real_talk_no.setGeometry(269, 144, 40, 20)
        radio_real_talk_no.setStyleSheet("color: #FFFFFF;")
        radio_real_talk_no.setChecked(True)
        radio_real_talk_no.toggled.connect(lambda checked: setattr(self, 'real_talk_enabled', False) if checked else None)
        self.real_talk_group.addButton(radio_real_talk_no, 1)
        # === Centralized dirty flag connections ===
        # === Text fields ===
        self.wake_word_entry.textChanged.connect(self._mark_modified)
        self.max_tokens_entry.textChanged.connect(self._mark_modified)
        self.top_k_entry.textChanged.connect(self._mark_modified)
        self.repetition_penalty_entry.textChanged.connect(self._mark_modified)
        self.lm_server_entry.textChanged.connect(self._mark_modified)
        self.mcp_server_entry.textChanged.connect(self._mark_modified)
        # === Radio groups ===
        for radio in self.whisper_lang_group.buttons():
            radio.toggled.connect(self._mark_modified)
        for radio in self.whisper_device_group.buttons():
            radio.toggled.connect(self._mark_modified)
        for radio in self.whisper_model_group.buttons():
            radio.toggled.connect(self._mark_modified)
        for radio in self.coqui_device_group.buttons():
            radio.toggled.connect(self._mark_modified)
        for radio in self.wake_word_group.buttons():
            radio.toggled.connect(self._mark_modified)
        for radio in self.mcp_group.buttons():
            radio.toggled.connect(self._mark_modified)
        for radio in self.real_talk_group.buttons():
            radio.toggled.connect(self._mark_modified)
        for radio in self.rag_group.buttons():
            radio.toggled.connect(self._mark_modified)

    def update_resources(self, cpu_percent, sram_percent, sram_total_gb,
                         gpu_util, vram_percent, vram_total_gb):
        """
        GUI slot — receives pre-computed metrics from SystemMonitorWorker via signal.
        Runs on GUI thread, only updates labels. No blocking calls here.
        gpu_util / vram_percent / vram_total_gb == -1.0 means N/A
        """
        try:
            # ====== CPU & SRAM ======
            cpu_str   = f"{cpu_percent:05.1f}%" if cpu_percent < 100 else "100%"
            sram_str  = f"{sram_percent:05.1f}%" if sram_percent < 100 else "100%"
            cpu_color  = self.get_usage_color(cpu_percent)
            sram_color = self.get_usage_color(sram_percent)

            self.cpu_sram_label.setText(
                f'CPU: <span style="color:{cpu_color};">{cpu_str}</span>   '
                f'SRAM: <span style="color:{sram_color};">{sram_str}</span>'
            )

            # ====== GPU & VRAM ======
            if gpu_util >= 0:
                gpu_util_str      = f"{gpu_util:05.1f}%"  if gpu_util     < 100 else "100%"
                vram_percent_str  = f"{vram_percent:05.1f}%" if vram_percent < 100 else "100%"
                gpu_color         = self.get_usage_color(gpu_util)
                vram_color        = self.get_usage_color(vram_percent)
            else:
                gpu_util_str     = "N/A"
                vram_percent_str = "N/A"
                gpu_color        = "#FFFFFF"
                vram_color       = "#FFFFFF"

            self.gpu_vram_label.setText(
                f'GPU: <span style="color:{gpu_color};">{gpu_util_str}</span>   '
                f'VRAM: <span style="color:{vram_color};">{vram_percent_str}</span>'
            )

            # ====== Total Memory ======
            vram_gb_str = f"{vram_total_gb:.1f} GB" if vram_total_gb >= 0 else "N/A"
            self.total_label.setText(
                f"SRAM: {sram_total_gb:.1f} GB   VRAM: {vram_gb_str}"
            )

        except Exception as e:
            logging.error(f"Error updating resources: {str(e)}")

    def get_usage_color(self, percent): # === Returns the color based on percentage ===
        if percent < 70:
            return "#00FF00"  # Green - Safe Zone
        elif percent < 90:
            return "#FFFF00"  # Yellow - Attention
        else:
            return "#FF0000"  # Red - Danger!

    def update_mic_volume_label(self, value):
        self.mic_volume = value
        self.mic_volume_value_label.setText(str(value))

    def update_volume_label(self, value):
        self.volume_level = value
        self.volume_value_label.setText(str(value))

    def update_threshold_label(self, value):
        self.vad_threshold = value / 100.0
        self.threshold_value_label.setText(f"{self.vad_threshold:.2f}")

    def update_min_speech_label(self, value):
        self.vad_min_speech_duration = value / 10.0
        self.min_speech_value_label.setText(f"{self.vad_min_speech_duration:.1f}")

    def update_min_silence_label(self, value):
        self.vad_min_silence_duration = value / 10.0
        self.min_silence_value_label.setText(f"{self.vad_min_silence_duration:.1f}")

    def update_coqui_temperature_label(self, value):
        self.coqui_temperature = value / 100.0
        self.coqui_temperature_value_label.setText(f"{self.coqui_temperature:.2f}")

    def update_coqui_top_p_label(self, value):
        self.coqui_top_p = value / 100.0
        self.coqui_top_p_value_label.setText(f"{self.coqui_top_p:.2f}")

    def update_coqui_top_k_label(self, value):
        self.coqui_top_k = value
        self.coqui_top_k_value_label.setText(str(value))

    def update_coqui_speed_label(self, value):
        self.coqui_speed = value / 10.0
        self.coqui_speed_value_label.setText(f"{self.coqui_speed:.1f}")

    def update_coqui_chunk_size_label(self, value):
        self.coqui_stream_chunk_size = value
        self.coqui_chunk_size_value_label.setText(str(value))

    def update_temperature_label(self, value):
        self.temperature = value / 100.0
        self.temperature_value_label.setText(f"{self.temperature:.2f}")

    def update_min_p_label(self, value):
        self.min_p = value / 100.0
        self.min_p_value_label.setText(f"{self.min_p:.2f}")

    def update_top_p_label(self, value):
        self.top_p = value / 100.0
        self.top_p_value_label.setText(f"{self.top_p:.2f}")

    def update_coqui_sample(self, text):
        self.tts.selected_coqui_sample = text
        self.tts.invalidate_latents()

    def on_device_change(self, device_type, device):
        if device_type == "whisper":
            self.whisper_device = device
            # === Do NOT touch audio.current_whisper_device here: transcribe_audio() compares it with the new ===
            # === device and reloads the model on the next transcription (safe, same thread that uses it) ===
        elif device_type == "coqui":
            self.tts.coqui_device = device
            self.current_coqui_device = device
            self.tts.invalidate_latents()
        # === VAD has no device switch — always CPU ===

    def setup_debug_logging(self):
        self.log_emitter = LogEmitter()
        self.log_emitter.log_signal.connect(self.append_debug_log)
        handler = TextHandler(self.debug_text, self.log_emitter)
        handler.setLevel(logging.INFO)
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
        logging.getLogger().addHandler(handler)

    def append_debug_log(self, msg, level):
        colors = {
            "WARNING": "#FF00FF",  # Magenta
            "ERROR": "#FF0000",    # Red
            "CRITICAL": "#FF0000", # Red
            "DEBUG": "#FFFF00",    # Yellow
            "INFO": "#A5A5A5"      # Gray
        }
        color = colors.get(level, "#A5A5A5")
        cursor = self.debug_text.textCursor()
        cursor.movePosition(cursor.End)
        self.debug_text.setTextCursor(cursor)
        self.debug_text.setTextColor(QColor(color))
        self.debug_text.insertPlainText(msg + "\n")
        self.debug_text.verticalScrollBar().setValue(self.debug_text.verticalScrollBar().maximum())

    def _append_chat_safe(self, role, text, color):
        """Slot — always runs on main thread via signal. Safe to touch GUI widgets."""
        self.chat_text.setTextColor(QColor(color))
        self.chat_text.append(f"{role}: {text}\n")
        cursor = self.chat_text.textCursor()
        cursor.movePosition(QTextCursor.End)
        self.chat_text.setTextCursor(cursor)
        self.chat_text.verticalScrollBar().setValue(self.chat_text.verticalScrollBar().maximum())

    def stop_tts_stream(self):
        self.tts.stop_playback()
        QApplication.processEvents()

    def _get_tts_output_device_index(self):
        # === Returns output device index for TTSEngine ===
        try:
            output_device_str = self.output_device_dropdown.currentText()
            if "No output" in output_device_str:
                return None
            return int(output_device_str.split(":")[0])
        except:
            return None

    def _get_llm_config(self):
        # === Returns current LLM/MCP config dict for LLMClient ===
        return {
            "model":              self.selected_lm_model,
            "lm_server":          self.lm_server,
            "mcp_server":         self.mcp_server,
            "temperature":        self.temperature,
            "max_tokens":         self.max_tokens,
            "top_k":              self.top_k,
            "top_p":              self.top_p,
            "min_p":              self.min_p,
            "repetition_penalty": self.repetition_penalty,
            "thinking_enabled":   self.thinking_enabled,
            "rag_memory_enabled": self.rag_memory_enabled,
            "mcp_max_iterations": self.mcp_max_iterations,
        }

    def _load_audio_devices(self):
        # === Load mics and output devices via AudioProcessor ===
        mics, outputs = self.audio.load_devices()
        if hasattr(self, 'mic_dropdown'):
            self.mic_dropdown.clear()
            self.mic_dropdown.addItems(mics if mics else ["No microphones found"])
        if hasattr(self, 'output_device_dropdown'):
            self.output_device_dropdown.clear()
            self.output_device_dropdown.addItems(outputs if outputs else ["No output devices found"])

    def _get_rag_config(self):
        # === Returns RAG config dict for RAGManager ===
        return {
            "rag_memory_enabled": self.rag_memory_enabled,
            "current_rag_dir":    self.current_rag_dir,
        }

    def _get_audio_config(self):
        # === Returns current audio/STT config dict for AudioProcessor ===
        return {
            "vad_device":              "cpu",  # === Hardcoded — Silero VAD always on CPU ===
            "vad_threshold":           self.vad_threshold,
            "vad_min_speech_duration": self.vad_min_speech_duration,
            "vad_min_silence_duration":self.vad_min_silence_duration,
            "mic_volume":              self.mic_volume,
            "whisper_model":           self.whisper_model,
            "whisper_device":          self.whisper_device,
            "whisper_language":        self.whisper_language,
        }

    def _on_mcp_connected(self, mcp_system_prompt):
        # === Called by LLMClient after successful MCP connection — updates GUI prompt_text ===
        if not mcp_system_prompt:
            return
        current_text = self.prompt_text.toPlainText()
        if "TOOL DEFINITIONS:" in current_text:
            return
        new_text = current_text.strip() + "\n\n" + mcp_system_prompt
        self.prompt_text.setPlainText(new_text)
        logging.info("✅ MCP Prompt Added to UI")

    def toggle_recording(self):
        try:
            selected_mic = self.mic_dropdown.currentText()
            if "No microphones" in selected_mic:
                QMessageBox.critical(self, "Error", "Select a valid microphone!")
                return
            device_index = int(selected_mic.split(":")[0])
        except:
            QMessageBox.critical(self, "Error", "Select a valid microphone!")
            return
        if not self.is_recording:
            self.is_recording = True
            self.audio_thread = self.audio.start(device_index)
            self.start_stop_button.setText("Stop")
            self.start_stop_button.setStyleSheet("""
                QPushButton {
                    background-color: #FF0000;
                    color: #FFFFFF;
                    border-radius: 10px;
                    font-weight: bold;
                    font-size: 11pt;
                    padding: 0px;
                }
            """)
            logging.info("⏳ Starting Audio Recording...")
        else:
            self.is_recording = False
            self.audio.stop()
            self.stop_tts_stream() 
            logging.info("⏳ Stopping Audio Recording...")

            def check_thread():
                if self.audio_thread and self.audio_thread.is_alive():
                    QTimer.singleShot(100, check_thread)
                else:
                    self.audio.cleanup()
                    self.audio_thread = None
                    logging.info("✅ Audio Thread Stopped.")
                    self.start_stop_button.setText("Start")
                    self.start_stop_button.setStyleSheet("""
                        QPushButton {
                            background-color: #00FF00;
                            color: #000000;
                            border-radius: 10px;
                            font-weight: bold;
                            font-size: 11pt;
                            padding: 0px;
                        }
                    """)
                    self.vu_input_signal.emit(0)
                    self.vu_output_signal.emit(0)

            check_thread()

    def process_audio_segment(self, frames):
        try:
            audio_bytes = b''.join(frames)
            audio_array = np.frombuffer(audio_bytes, dtype=np.int16).astype(np.float32) / 32768.0
            transcription = self.audio.transcribe_audio(audio_array)

            if not transcription:
                return

            should_process    = False
            prompt_to_process = ""

            if not self.wake_word_enabled:
                should_process    = True
                prompt_to_process = transcription
                self.append_log("User", transcription)
            else:
                wake_word_str       = self.wake_word.strip().lower()
                transcription_lower = transcription.lower()
                if wake_word_str and wake_word_str in transcription_lower:
                    wake_index        = transcription_lower.index(wake_word_str)
                    prompt_to_process = transcription[wake_index:]
                    logging.info(f"✅ Wake Word Detected: {prompt_to_process}")
                    self.append_log("User", prompt_to_process)
                    should_process = True
                else:
                    logging.info("⚠️ Wake Word Not Detected.")

            if should_process:
                initial_response = self.llm.query(prompt_to_process)
                if not initial_response:
                    return

                # === FORK: Simple Chat vs MCP workflow ===
                tool_calls = self.llm.parse_tool_calls(initial_response)

                if tool_calls and self.use_mcp_server:
                    logging.info("🔗 MCP Workflow Detected")
                    final_response_text = self.llm.mcp_chain_executor(prompt_to_process, initial_response)
                else:
                    logging.info("💬 Simple Chat Mode")
                    final_response_text = self.llm.extract_text_response(initial_response)

                if final_response_text:
                    logging.info(f"Assistant: {final_response_text}")
                    self.append_log("Assistant", final_response_text)

                    completion_event = threading.Event()
                    self.tts.speak(final_response_text, completion_event)

                    if not self.real_talk_enabled:
                        # === Wait for confirmed TTS completion — NO fixed timeout (long responses can take minutes) ===
                        # === Exits early only if the TTS worker died or the app is shutting down ===
                        while not completion_event.wait(timeout=TTS_WAIT_POLL_SEC):
                            if not self.tts.is_worker_alive() or self.tts.tts_event.is_set():
                                logging.warning("TTS worker stopped — not waiting for completion anymore.")
                                break

                        # === Safety margin for hardware audio subsystem ===
                        time.sleep(TTS_MIC_RESUME_DELAY_SEC)

                        # === Resume mic only after TTS fully finished ===
                        if self.audio.recording_paused:
                            self.audio.recording_paused = False
                            self.audio.resume_event.set()
                            logging.info("🎤 Microphone Resumed After Full TTS Playback.")

        except Exception as e:
            logging.error(f"Error in process_audio_segment: {str(e)}")
        finally:
            # === Safety fallback — mic resumes even if an error occurred ===
            if not self.real_talk_enabled and self.audio.recording_paused:
                self.audio.resume_mic()

    def send_manual_query(self):
        """
        Handles manual text input from chat input field
        Routes through same pipeline as voice input
        """
        text = self.chat_input.toPlainText().strip()
        if not text:
            return

        # === Clear input field ===
        self.chat_input.clear()

        # === Route through same pipeline as voice ===
        logging.info(f"🤚 Manual Input: {text}")
        self.append_log("User", text)

        # === Process in separate thread to avoid GUI freeze ===
        thread = threading.Thread(
            target=self._process_manual_query_thread,
            args=(text,),
            daemon=True
        )
        thread.start()

    def _process_manual_query_thread(self, text):
        """
        Background thread for manual query processing
        Wake word is bypassed — typing is already an intentional action
        """
        try:
            # === Manual input always bypasses wake word ===
            prompt_to_process = text

            initial_response = self.llm.query(prompt_to_process)
            if not initial_response:
                return

            tool_calls = self.llm.parse_tool_calls(initial_response)

            if tool_calls and self.use_mcp_server:
                logging.info("🔗 MCP Workflow Detected")
                final_response_text = self.llm.mcp_chain_executor(prompt_to_process, initial_response)
            else:
                logging.info("💬 Simple Chat Mode")
                final_response_text = self.llm.extract_text_response(initial_response)

            if final_response_text:
                logging.info(f"Assistant: {final_response_text}")
                self.append_log("Assistant", final_response_text)
                self.tts.speak(final_response_text, None)

        except Exception as e:
            logging.error(f"Error in manual query: {str(e)}")

    def switch_profile_paths(self, profile_name):
        """
        Switches the active Chat History file and RAG Database folder.
        Always requires a profile name — no more generic mode.
        """
        self.current_profile_name = profile_name
        self.current_chat_log     = self.profiles.get_chat_log_path(profile_name)
        self.current_rag_dir      = self.profiles.ensure_profile_directories(profile_name)
        logging.info(f"✅ Profile Paths Switched → '{profile_name}'")

        self.update_profile_display(profile_name)

    def update_profile_display(self, profile_name):
        """
        Updates profile image (120x120 ProfileFrame) and name label.
        Looks for Graphics/<profile_name>.png — falls back to Graphics/Profile.png.
        """
        try:
            self.profile_name_label.setText(profile_name)

            img_path = os.path.join(GRAPHICS_DIR, f"{profile_name}.png")
            pixmap = QPixmap(img_path)
            if not pixmap.isNull():
                self.profile_image_label.set_pixmap(pixmap)
            else:
                # === Fallback to default profile image ===
                default_path = os.path.join(GRAPHICS_DIR, "Profile.png")
                default_pixmap = QPixmap(default_path)
                if not default_pixmap.isNull():
                    self.profile_image_label.set_pixmap(default_pixmap)
                else:
                    self.profile_image_label.set_pixmap(None)
                    logging.warning("⚠️ Profile.png not found in Graphics folder")
        except Exception as e:
            logging.error(f"update_profile_display error: {e}")

    def connect_dirty_flag(self, widget, signal_name="valueChanged"):
        """
        Helper — connects any widget signal to dirty flag.
        Avoids ugly lambdas in create_gui().
        """
        try:
            signal = getattr(widget, signal_name)
            signal.connect(self._mark_modified)
        except AttributeError:
            logging.warning(f"⚠️ Could not connect dirty flag on {widget.__class__.__name__}")

    def _mark_modified(self):
        """Sets dirty flag (simple and clean)"""
        self.profile_modified = True

    def _ask_save_if_modified(self):
        """
        If unsaved changes exist, shows a dialog asking whether to save.
        - Jarvis → offers Save As to a new profile
        - Any other profile → offers to save in place
        Returns:
            True  — caller can proceed (saved, or chose not to save)
            False — caller must abort (user clicked Cancel)
        """
        if not self.profile_modified:
            return True

        if self.current_profile_name == "Jarvis":
            # === Jarvis is hardcoded — offer Save As to new profile ===
            reply = QMessageBox.question(
                self,
                "Unsaved Changes",
                "You have modified the default Jarvis profile.\nSave changes to a new profile?",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel
            )
            if reply == QMessageBox.Yes:
                while True:
                    file_path, _ = QFileDialog.getSaveFileName(
                        self, "Save Profile As", SETTINGS_DIR, "JSON Files (*.json)"
                    )
                    if not file_path:
                        break  # user cancelled dialog
                    if not self._validate_profile_name(file_path):
                        continue  # reserved name → re-open dialog
                    try:
                        settings_dict = self._build_settings_dict()
                        with open(file_path, 'w', encoding='utf-8') as f:
                            json.dump(settings_dict, f, indent=2, ensure_ascii=False)
                        new_name = os.path.splitext(os.path.basename(file_path))[0]
                        self.profile_modified = False
                        logging.info(f"✅ Jarvis Changes Saved As '{new_name}'")
                    except Exception as e:
                        logging.error(f"❌ Save As failed: {e}")
                    break
                return True
            elif reply == QMessageBox.No:
                self.profile_modified = False
                return True
            else:  # Cancel
                return False

        else:
            # === Named profile — save in place ===
            reply = QMessageBox.question(
                self,
                "Unsaved Changes",
                f"Save changes to profile '{self.current_profile_name}'?",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel
            )
            if reply == QMessageBox.Yes:
                self.save_settings()
                return True
            elif reply == QMessageBox.No:
                self.profile_modified = False
                return True
            else:  # Cancel
                return False

    def ensure_default_profile(self):
        """
        If no profile is active at startup, automatically creates
        and activates the default 'Jarvis' profile with default values.
        """
        if self.current_profile_name is not None:
            return  # === Profile already active, nothing to do ===

        # === Jarvis is always hardcoded — never read from or written to JSON ===
        self.load_default_settings(silent=True)
        logging.info("✅ Active Profile On Startup: 'Jarvis' (hardcoded defaults)")

    def _apply_settings_to_gui(self, settings):
        """Applies a settings dictionary to the GUI. Used by both load_settings and ensure_default_profile."""
    
        if 'selected_mic' in settings:
            idx = self.mic_dropdown.findText(settings['selected_mic'])
            if idx >= 0: self.mic_dropdown.setCurrentIndex(idx)

        if 'selected_output_device' in settings:
            idx = self.output_device_dropdown.findText(settings['selected_output_device'])
            if idx >= 0: self.output_device_dropdown.setCurrentIndex(idx)

        if 'selected_lm_model' in settings:
            text = settings['selected_lm_model']
            # === Delay because the dropdown populates async after 500ms ===
            QTimer.singleShot(800, lambda t=text: (
                self.lm_model_dropdown.setCurrentIndex(self.lm_model_dropdown.findText(t))
                if self.lm_model_dropdown.findText(t) >= 0 else None
            ))

        if 'selected_coqui_sample' in settings:
            text = settings['selected_coqui_sample']
            self.update_coqui_sample(text)
            idx = self.coqui_dropdown.findText(text)
            if idx >= 0: self.coqui_dropdown.setCurrentIndex(idx)

        if 'volume_level' in settings:
            self.volume_level = int(settings['volume_level'])
            self.volume_slider.setValue(self.volume_level)
        if 'mic_volume' in settings:
            self.mic_volume = int(settings['mic_volume'])
            self.mic_volume_slider.setValue(self.mic_volume)
        if 'coqui_temperature' in settings:
            self.coqui_temperature = float(settings['coqui_temperature'])
            self.coqui_temperature_slider.setValue(int(self.coqui_temperature * 100))
        if 'coqui_top_p' in settings:
            self.coqui_top_p = float(settings['coqui_top_p'])
            self.coqui_top_p_slider.setValue(int(self.coqui_top_p * 100))
        if 'coqui_top_k' in settings:
            self.coqui_top_k = int(settings['coqui_top_k'])
            self.coqui_top_k_slider.setValue(self.coqui_top_k)
        if 'coqui_speed' in settings:
            self.coqui_speed = float(settings['coqui_speed'])
            self.coqui_speed_slider.setValue(int(self.coqui_speed * 10))
        if 'coqui_stream_chunk_size' in settings:
            self.coqui_stream_chunk_size = int(settings['coqui_stream_chunk_size'])
            self.coqui_stream_chunk_size_slider.setValue(self.coqui_stream_chunk_size)
        if 'vad_threshold' in settings:
            self.vad_threshold = float(settings['vad_threshold'])
            self.threshold_slider.setValue(int(self.vad_threshold * 100))
        if 'vad_min_speech_duration' in settings:
            self.vad_min_speech_duration = float(settings['vad_min_speech_duration'])
            self.min_speech_slider.setValue(int(self.vad_min_speech_duration * 10))
        if 'vad_min_silence_duration' in settings:
            self.vad_min_silence_duration = float(settings['vad_min_silence_duration'])
            self.min_silence_slider.setValue(int(self.vad_min_silence_duration * 10))

        # === vad_device ignored if present in old profiles — VAD is always CPU ===
        self.vad_device = "cpu"
        self.current_vad_device = "cpu"

        if 'whisper_language' in settings:
            self.whisper_language = settings['whisper_language']
            lang_map = {"auto": 0, "en": 1, "ro": 2}
            if self.whisper_language in lang_map:
                self.whisper_lang_group.button(lang_map[self.whisper_language]).setChecked(True)

        if 'whisper_device' in settings:
            self.whisper_device = settings['whisper_device']
            idx = 0 if self.whisper_device == "cuda" else 1
            if self.whisper_device_group.button(idx): self.whisper_device_group.button(idx).setChecked(True)

        if 'coqui_device' in settings:
            self.coqui_device = settings['coqui_device']
            idx = 0 if self.coqui_device == "cuda" else 1
            if self.coqui_device_group.button(idx): self.coqui_device_group.button(idx).setChecked(True)

        if 'wake_word' in settings:
            self.wake_word = settings['wake_word']
            self.wake_word_entry.setText(self.wake_word)

        if 'wake_word_enabled' in settings:
            self.wake_word_enabled = settings['wake_word_enabled'].lower() == 'true'
            idx = 0 if self.wake_word_enabled else 1
            if self.wake_word_group.button(idx): self.wake_word_group.button(idx).setChecked(True)

            # === Apply thinking setting ===
        if 'thinking_enabled' in settings:
            self.thinking_enabled = settings['thinking_enabled'].lower() == 'true'
            self.radio_think_on.setChecked(self.thinking_enabled)
            self.radio_think_off.setChecked(not self.thinking_enabled)        
 
        if 'use_mcp_server' in settings:
            mcp_enabled = settings['use_mcp_server'].lower() == 'true'
            # === Always reset mcp_connected so init runs fresh on every profile load ===
            self.llm.mcp_connected = False
            # === Update radio button UI (block signals to avoid double-call) ===
            idx = 0 if mcp_enabled else 1
            btn = self.mcp_group.button(idx)
            if btn:
                btn.blockSignals(True)
                btn.setChecked(True)
                btn.blockSignals(False)
            # === Always call directly — toggled signal won't fire if state unchanged ===
            self.update_system_prompt_with_mcp(mcp_enabled)

        if 'real_talk_enabled' in settings:
            self.real_talk_enabled = settings['real_talk_enabled'].lower() == 'true'
            idx = 0 if self.real_talk_enabled else 1
            if self.real_talk_group.button(idx): self.real_talk_group.button(idx).setChecked(True)

        if 'rag_memory_enabled' in settings:
            self.rag_memory_enabled = settings['rag_memory_enabled'].lower() == 'true'
            idx = 0 if self.rag_memory_enabled else 1
            if self.rag_group.button(idx): self.rag_group.button(idx).setChecked(True)

        if 'whisper_model' in settings:
            self.whisper_model = settings['whisper_model']
            model_map = {"tiny": 0, "base": 1, "small": 2, "medium": 3, "large-v3": 4}
            if self.whisper_model in model_map:
                self.whisper_model_group.button(model_map[self.whisper_model]).setChecked(True)

        if 'lm_server' in settings:
            self.lm_server = settings['lm_server']
            self.lm_server_entry.setText(self.lm_server)
        if 'mcp_server' in settings:
            self.mcp_server = settings['mcp_server']
            self.mcp_server_entry.setText(self.mcp_server)

        if 'temperature' in settings:
            self.temperature = float(settings['temperature'])
            self.temperature_slider.setValue(int(self.temperature * 100))
        if 'max_tokens' in settings:
            self.max_tokens = int(settings['max_tokens'])
            self.max_tokens_entry.setText(str(self.max_tokens))
        if 'top_k' in settings:
            self.top_k = int(settings['top_k'])
            self.top_k_entry.setText(str(self.top_k))
        if 'repetition_penalty' in settings:
            self.repetition_penalty = float(settings['repetition_penalty'])
            self.repetition_penalty_entry.setText(str(self.repetition_penalty))
        if 'min_p' in settings:
            self.min_p = float(settings['min_p'])
            self.min_p_slider.setValue(int(self.min_p * 100))
        if 'top_p' in settings:
            self.top_p = float(settings['top_p'])
            self.top_p_slider.setValue(int(self.top_p * 100))

        if 'prompt_text' in settings and settings['prompt_text'].strip():
            self.prompt_text.setPlainText(settings['prompt_text'])

    def load_lm_models(self):
        logging.info("⏳ Loading LM Studio Models...")

        models = self.llm.list_models(timeout=3)

        if models is None:
            # === Server not reachable — friendly warning, no error code ===
            lm_url = self.lm_server_entry.text().strip() or "http://127.0.0.1:1234"
            logging.warning(f"⚠️ Turn on LM Studio and open server on: {lm_url}")
            if self.lm_model_dropdown.count() == 0:
                self.lm_model_dropdown.addItem("No loaded models")
            return

        # === OPTIMAL REFRESH LOGIC ===
        current_selection = self.lm_model_dropdown.currentText()
        self.lm_model_dropdown.blockSignals(True)
        self.lm_model_dropdown.clear()

        if models:
            self.lm_model_dropdown.addItems(models)
            if current_selection in models:
                self.lm_model_dropdown.setCurrentText(current_selection)
            else:
                self.lm_model_dropdown.setCurrentIndex(0)
                self.selected_lm_model = models[0]
            logging.info(f"✅ LM Studio Models Loaded: {models}")
        else:
            self.lm_model_dropdown.addItem("No loaded models")
            logging.warning("No loaded LM Studio models")

        self.lm_model_dropdown.blockSignals(False)

    def auto_refresh_lm_models(self):
        """Automatically refresh until it finds a model loaded in LM Studio"""
        def check():
            if self.lm_model_dropdown.count() > 0 and self.lm_model_dropdown.itemText(0) != "No loaded models":
                # === We have a model → we stop the timer ===
                return

            models = self.llm.list_models(timeout=2)

            if models:
                self.lm_model_dropdown.clear()
                self.lm_model_dropdown.addItems(models)
                self.selected_lm_model = models[0]
                logging.info(f"✅ LM Studio Models Detected: {models[0]}")
                # === We turn off the refresh once we find a model ===
                return

            # === Keeps checking every 4 seconds ===
            QTimer.singleShot(4000, check)

        # === Start the checker only if we don't already have a model ===
        if self.lm_model_dropdown.count() == 0 or "No loaded models" in self.lm_model_dropdown.itemText(0):
            QTimer.singleShot(500, check)  # === Starts before 0.5s on startup ===

    def append_log(self, role, text):
        """
        Add message to chat history

        Args:
            role: "User" or "Assistant"
            text: Message content
        """
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.chat_history.append({
            "timestamp": timestamp,
            "role": role,
            "text": text
        })

        # === Show in UI ===
        color = "#00B200" if role == "User" else "#FFFF96"
        self.chat_update_signal.emit(role, text, color)  # === Thread-safe: never touch widget directly ===

        # === Save to file (ALWAYS) ===
        with open(self.current_chat_log, "a", encoding="utf-8") as f:
            f.write(f"{timestamp} {role}: {text}\n\n")  # ← Dublu \n pentru rând gol

        # === RAG indexing (ALWAYS) ===
        if self.rag_memory_enabled:
            self.rag.index_message(role, text, timestamp)

    def show_about(self):
        """Shows the About dialog centered on screen"""
        dialog = QDialog(self)
        dialog.setWindowTitle("About...")
        dialog.setFixedSize(400, 300)
        dialog.setStyleSheet("background-color: #191919; color: #FFFFFF;")

        # === Center on screen ===
        screen = QApplication.primaryScreen().geometry()
        x = (screen.width() - 400) // 2
        y = (screen.height() - 300) // 2
        dialog.move(x, y)

        # === Version ===
        version_label = QLabel("Version: 0.1.15 Beta", dialog)
        version_label.setGeometry(140, 2, 200, 20)
        version_label.setStyleSheet("color: #FFFF96; font-weight: bold; font-size: 10pt;")

        # === Author ===
        author_label = QLabel("Author: Nechifor Marian", dialog)
        author_label.setGeometry(138, 18, 250, 20)
        author_label.setStyleSheet("color: #FFFFFF; font-size: 9pt;")

        # === Copyright ===
        copyright_label = QLabel("Copyright: 2026 Nechifor Marian", dialog)
        copyright_label.setGeometry(115, 35, 250, 20)
        copyright_label.setStyleSheet("color: #AAAAAA; font-size: 9pt;")

        # === License text ===
        license_label = QLabel("This is a free software licensed under the GNU General Public License", dialog)
        license_label.setGeometry(30, 56, 380, 10)
        license_label.setStyleSheet("color: #AAAAAA; font-size: 8pt;")
        license_label.setWordWrap(True)

        # === License button ===
        license_btn = QPushButton("License", dialog)
        license_btn.setGeometry(166, 73, 75, 20)
        license_btn.setStyleSheet(self.button_style)
        license_btn.clicked.connect(self.show_license)

        # === Social Media label ===
        social_label = QLabel("Social Media", dialog)
        social_label.setGeometry(166, 99, 100, 15)
        social_label.setStyleSheet("color: #FFFFFF; font-weight: bold; font-size: 9pt;")

        # === YouTube icon ===
        yt_label = QLabel(dialog)
        yt_label.setGeometry(75, 122, 32, 32)
        yt_pixmap = QPixmap(os.path.join(GRAPHICS_DIR, "YouTube.png"))
        if not yt_pixmap.isNull():
            yt_label.setPixmap(yt_pixmap.scaled(32, 32, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        yt_text = QLabel('<a href="https://www.youtube.com/@DIY_Engineering" style="color: #FFFF96; text-decoration: none;">YouTube</a>', dialog)
        yt_text.setGeometry(64, 157, 65, 15)
        yt_text.setStyleSheet("font-size: 9pt;")
        yt_text.setOpenExternalLinks(True)

        # === Instagram icon ===
        ig_label = QLabel(dialog)
        ig_label.setGeometry(190, 122, 32, 32)
        ig_pixmap = QPixmap(os.path.join(GRAPHICS_DIR, "Instagram.png"))
        if not ig_pixmap.isNull():
            ig_label.setPixmap(ig_pixmap.scaled(32, 32, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        ig_text = QLabel('<a href="https://www.instagram.com/diwhy_engineering/" style="color: #FFFF96; text-decoration: none;">Instagram</a>', dialog)
        ig_text.setGeometry(178, 157, 70, 15)
        ig_text.setStyleSheet("font-size: 9pt;")
        ig_text.setOpenExternalLinks(True)

        # === GitHub icon ===
        gh_label = QLabel(dialog)
        gh_label.setGeometry(300, 122, 32, 32)
        gh_pixmap = QPixmap(os.path.join(GRAPHICS_DIR, "GitHub.png"))
        if not gh_pixmap.isNull():
            gh_label.setPixmap(gh_pixmap.scaled(32, 32, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        gh_text = QLabel('<a href="https://github.com/DIY-Engineering" style="color: #FFFF96; text-decoration: none;">GitHub</a>', dialog)
        gh_text.setGeometry(297, 157, 55, 15)
        gh_text.setStyleSheet("font-size: 9pt;")
        gh_text.setOpenExternalLinks(True)

        # === Contact label ===
        contact_label = QLabel("Contact", dialog)
        contact_label.setGeometry(180, 182, 100, 20)
        contact_label.setStyleSheet("color: #FFFFFF; font-weight: bold; font-size: 9pt;")

        # === Gmail icon ===
        gm_label = QLabel(dialog)
        gm_label.setGeometry(190, 210, 175, 32)
        gm_pixmap = QPixmap(os.path.join(GRAPHICS_DIR, "Gmail.png"))
        if not gm_pixmap.isNull():
            gm_label.setPixmap(gm_pixmap.scaled(32, 32, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        gm_text = QLabel('<a href="mailto:diwhy.engineering.86@gmail.com" style="color: #FFFF96; text-decoration: none;">diwhy.engineering.86@gmail.com</a>', dialog)
        gm_text.setGeometry(115, 244, 250, 15)
        gm_text.setStyleSheet("font-size: 9pt;")
        gm_text.setOpenExternalLinks(True)

        dialog.exec_()

    def show_license(self):
        """Shows the LICENSE file content in a scrollable dialog"""
        license_path = os.path.join(BASE_DIR, "LICENSE")

        dialog = QDialog(self)
        dialog.setWindowTitle("License")
        dialog.setFixedSize(560, 800)
        dialog.setStyleSheet("background-color: #191919; color: #FFFFFF;")

        # === Center on screen ===
        screen = QApplication.primaryScreen().geometry()
        x = (screen.width() - 560) // 2
        y = (screen.height() - 800) // 2
        dialog.move(x, y)

        # === Text area ===
        text_area = QTextEdit(dialog)
        text_area.setGeometry(6, 6, 548, 788)
        text_area.setReadOnly(True)
        text_area.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        text_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        text_area.setStyleSheet("""
            QTextEdit {
                background-color: #121212;
                color: #FFFFFF;
                border: 2px solid #FFFFFF;
                border-radius: 5px;
                font-family: Courier New;
                font-size: 9pt;
            }
        """)

        # === Load LICENSE file ===
        try:
            with open(license_path, 'r', encoding='utf-8') as f:
                text_area.setPlainText(f.read())
        except FileNotFoundError:
            text_area.setPlainText("LICENSE file not found.")
        except Exception as e:
            text_area.setPlainText(f"Error loading LICENSE file:\n{str(e)}")

        dialog.exec_()

    def open_lm_studio(self):
        """Search and launch LM Studio from common installation paths"""
        common_paths = [
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\LM Studio\LM Studio.exe"),
            os.path.expandvars(r"%PROGRAMFILES%\LM Studio\LM Studio.exe"),
            os.path.expandvars(r"%PROGRAMFILES(X86)%\LM Studio\LM Studio.exe"),
            os.path.expandvars(r"%USERPROFILE%\AppData\Local\Programs\LM Studio\LM Studio.exe"),
        ]

        for path in common_paths:
            if os.path.exists(path):
                subprocess.Popen([path])
                logging.info(f"✅ LM Studio Launched From: {path}")
                return

        # === Not found ===
        logging.warning("[LM Studio] Executable not found")
        QMessageBox.warning(
            self, "LM Studio Not Found",
            "Could not find LM Studio on this system.\n\n"
            "Please make sure LM Studio is installed.\n"
            "Download from: https://lmstudio.ai"
        )

    def open_mcp_gui(self):
        """Launch MCP Server GUI in a separate process"""
        import subprocess, sys
        try:
            if not os.path.exists(MCP_SERVER_FILE):
                from PyQt5.QtWidgets import QMessageBox
                QMessageBox.warning(
                    self, "MCP Server Not Found",
                    f"Could not find:\n{MCP_SERVER_FILE}\n\n"
                    "Please check the MCP Server directory."
                )
                return
            subprocess.Popen(
                [sys.executable, MCP_SERVER_FILE],
                cwd=MCP_SERVER_DIR
            )
            logging.info("✅ MCP GUI Launched")
        except Exception as e:
            logging.error(f"MCP Failed to open GUI: {e}")

    def update_system_prompt_with_mcp(self, enabled):
        """Toggle MCP connection + start/stop headless server"""
        self.use_mcp_server = enabled

        if enabled:
            # === Start headless MCP server if not already running ===
            was_running = (self.llm.mcp_server_process is not None and
                           self.llm.mcp_server_process.poll() is None)
            self.llm.start_mcp_server_headless()
            if not self.llm.mcp_connected:
                delay = 0 if was_running else 3000
                logging.info(f"🕐 MCP Connecting in {delay}ms...")
                QTimer.singleShot(delay, self.llm.initialize_mcp_connection)
        else:
            self.llm.mcp_connected = False
            self.llm.stop_mcp_server_headless()
            logging.info("✅ MCP Disabled")

    def release_gpu_memory(self):
        """Release GPU Memory"""
        self.audio.release_whisper()
        self.tts.release_gpu_memory()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
            logging.info("🗑️ GPU Memory Cleared")

    def _build_settings_dict(self):
        """
        Builds and returns a dictionary with ALL current GUI settings.
        Single source of truth — used by save_settings() and load_settings() auto-save.
        Add new settings here ONCE and they'll be handled everywhere automatically.
        """
        return {
            'selected_mic':             self.mic_dropdown.currentText(),
            'selected_output_device':   self.output_device_dropdown.currentText(),
            'selected_lm_model':        self.lm_model_dropdown.currentText(),
            'selected_coqui_sample':    self.coqui_dropdown.currentText(),
            'volume_level':             str(self.volume_level),
            'mic_volume':               str(self.mic_volume),
            'coqui_temperature':        str(self.coqui_temperature),
            'coqui_top_p':              str(self.coqui_top_p),
            'coqui_top_k':              str(self.coqui_top_k),
            'coqui_speed':              str(self.coqui_speed),
            'coqui_stream_chunk_size':  str(self.coqui_stream_chunk_size),
            'vad_threshold':            str(self.vad_threshold),
            'vad_min_speech_duration':  str(self.vad_min_speech_duration),
            'vad_min_silence_duration': str(self.vad_min_silence_duration),
            'vad_device':               'cpu',  # === Always CPU — kept in profile for backward compatibility ===
            'whisper_language':         self.whisper_language,
            'whisper_device':           self.whisper_device,
            'coqui_device':             self.coqui_device,
            'wake_word':                self.wake_word,
            'wake_word_enabled':        str(self.wake_word_enabled),
            'thinking_enabled':         str(self.thinking_enabled),
            'use_mcp_server':           str(self.use_mcp_server),
            'real_talk_enabled':        str(self.real_talk_enabled),
            'rag_memory_enabled':       str(self.rag_memory_enabled),
            'whisper_model':            self.whisper_model,
            'lm_server':                self.lm_server,
            'mcp_server':               self.mcp_server,
            'temperature':              str(self.temperature),
            'max_tokens':               str(self.max_tokens),
            'top_k':                    str(self.top_k),
            'repetition_penalty':       str(self.repetition_penalty),
            'min_p':                    str(self.min_p),
            'top_p':                    str(self.top_p),
            'prompt_text':              self.prompt_text.toPlainText().strip()
        }

    # === Reserved profile names — cannot be used by user ===
    RESERVED_PROFILE_NAMES = {"Jarvis"}

    def _validate_profile_name(self, file_path):
        """
        Returns True if profile name is valid (not reserved).
        Shows warning and returns False if name is reserved.
        """
        if not self.profiles.validate_profile_name(file_path):
            name = os.path.splitext(os.path.basename(file_path))[0]
            QMessageBox.warning(
                self, "Reserved Name",
                f"'{name}' is a reserved profile name and cannot be used.\n"
                f"Please choose a different name."
            )
            return False
        return True

    def save_settings(self):
        file_path, _ = QFileDialog.getSaveFileName(self, "Save Settings", SETTINGS_DIR, "JSON Files (*.json)")
        if not file_path:
            return

        # === Block reserved profile names ===
        if not self._validate_profile_name(file_path):
            return
        
        try:
            # === Build dictionary with all settings ===
            settings_dict = self._build_settings_dict()

            # === Save JSON via ProfileManager ===
            self.profiles.save_profile(file_path, settings_dict)
            self.profile_modified = False
            QMessageBox.information(self, "Success", f"Settings saved to {file_path}")

            # === Move conversation if saving under a NEW profile name ===
            profile_name = os.path.splitext(os.path.basename(file_path))[0]

            if profile_name != self.current_profile_name:
                # === New profile name → move chat history and RAG to new profile ===
                self.save_current_conversation_to_profile(profile_name)
            else:
                # === Same profile name → paths already correct, just reinit to be safe ===
                self.switch_profile_paths(profile_name)
                self.rag.switch_profile(self.current_rag_dir)
        
        except Exception as e:
            logging.error(f"Error saving settings: {str(e)}")
            QMessageBox.critical(self, "Error", f"Error saving settings: {str(e)}")

    def save_current_conversation_to_profile(self, profile_name):
        try:
            # === Move Chat History (text file — no locks, works fine) ===
            new_chat_log = os.path.join(HISTORY_DIR, f"{profile_name}.txt")
            if os.path.exists(self.current_chat_log) and self.current_chat_log != new_chat_log:
                if os.path.exists(new_chat_log):
                    os.remove(new_chat_log)
                os.rename(self.current_chat_log, new_chat_log)
                logging.info(f"✅ Chat History Moved → {new_chat_log}")

            # === Release all RAG file handles before touching the directory on disk ===
            self.rag.release_for_move()

            # === Delete old RAG DB — no move, just delete! ===
            # It will be rebuilt from Chat History at the new profile path
            old_rag_dir = self.current_rag_dir
            if os.path.exists(old_rag_dir):
                try:
                    shutil.rmtree(old_rag_dir)
                    logging.info(f"🗑️ Old RAG DB Deleted: {old_rag_dir}")
                except Exception as e:
                    logging.warning(f"⚠️ Could not delete old RAG DB: {e} — will be overwritten on next use")

            # === Switch paths to new profile ===
            self.switch_profile_paths(profile_name)
            self.rag.switch_profile(self.current_rag_dir)

            # === Restart RAG worker thread ===
            self.rag.start_worker()

            # === Rebuild RAG from Chat History ===
            if self.rag_memory_enabled:
                logging.info("♻️ Rebuilding RAG From Chat History For New Profile...")
                self.rag.rebuild()

        except Exception as e:
            logging.error(f"❌ Error Saving Conversation To Profile: {str(e)}")
            QMessageBox.critical(self, "Error", f"Error saving conversation:\n{str(e)}")

    def load_settings(self):

        # === STEP 1: Ask to save if unsaved changes exist ===
        if not self._ask_save_if_modified():
            return  # User cancelled

        # === STEP 2: Pick new profile file ===
        file_path, _ = QFileDialog.getOpenFileName(
            self, "Load Profile", SETTINGS_DIR, "JSON Files (*.json)"
        )
        if not file_path or not os.path.exists(file_path):
            return

        # === STEP 3: Switch to new profile paths and reinit RAG ===
        new_profile_name = os.path.splitext(os.path.basename(file_path))[0]
        self.switch_profile_paths(new_profile_name)
        self.rag.switch_profile(self.current_rag_dir)

        # === STEP 4: Load chat history for new profile ===
        self.chat_history = []
        self.chat_text.clear()
        self.load_initial_chat_history()

        try:
            # === Load JSON ===
            with open(file_path, 'r', encoding='utf-8') as f:
                settings = json.load(f)

            # === Apply all settings to GUI ===
            self._apply_settings_to_gui(settings)

            # === Refresh MCP Logic ===
            if self.use_mcp_server:
                idx = 0
                if self.mcp_group.button(idx):
                    self.mcp_group.button(idx).setChecked(True)

            logging.info(f"✅ Profile '{new_profile_name}' Loaded Successfully!")
            self.profile_modified = False
            QMessageBox.information(self, "Success", f"Profile '{new_profile_name}' Loaded Successfully!")

        except Exception as e:
            logging.error(f"Error loading settings: {str(e)}")
            QMessageBox.critical(self, "Error", f"Error loading settings: {str(e)}")

    def load_default_settings(self, silent=False):
        if not silent:
            reply = QMessageBox.question(self, "Confirm", "Are you sure you want to reset settings to defaults?",
                                         QMessageBox.Yes | QMessageBox.No)
            if reply == QMessageBox.No:
                return

        self.volume_level = 50
        self.volume_slider.setValue(50)
        self.mic_volume = 50
        self.mic_volume_slider.setValue(50)
        self.coqui_temperature = 0.95
        self.coqui_temperature_slider.setValue(95)
        self.coqui_top_p = 0.95
        self.coqui_top_p_slider.setValue(95)
        self.coqui_top_k = 50
        self.coqui_top_k_slider.setValue(50)
        self.coqui_speed = 1.0
        self.coqui_speed_slider.setValue(10)
        self.coqui_stream_chunk_size = 200
        self.coqui_stream_chunk_size_slider.setValue(200)
        self.vad_threshold = 0.5
        self.threshold_slider.setValue(50)
        self.vad_min_speech_duration = 0.5
        self.min_speech_slider.setValue(5)
        self.vad_min_silence_duration = 0.5
        self.min_silence_slider.setValue(5)
        self.vad_device = "cpu"
        self.current_vad_device = "cpu"
        
        self.whisper_language = "en"
        self.whisper_lang_group.button(1).setChecked(True)
        self.whisper_model = "small"
        self.whisper_model_group.button(2).setChecked(True)
        
        self.whisper_device = "cuda" if torch.cuda.is_available() else "cpu"
        self.whisper_device_group.button(0 if self.whisper_device == "cuda" else 1).setChecked(True)

        self.coqui_device = "cuda" if torch.cuda.is_available() else "cpu"
        self.coqui_device_group.button(0 if self.coqui_device == "cuda" else 1).setChecked(True)
        # === Default voice sample — applied explicitly, does not rely on currentTextChanged firing ===
        default_sample = "EN Jarvis (Paul Bettany).wav"
        idx = self.coqui_dropdown.findText(default_sample)
        if idx >= 0:
            self.coqui_dropdown.setCurrentIndex(idx)
            if self.tts.selected_coqui_sample != default_sample:
                self.update_coqui_sample(default_sample)

        self.wake_word = "Jarvis"
        self.wake_word_entry.setText("Jarvis")
        self.wake_word_enabled = True
        self.wake_word_group.button(0).setChecked(True)

        self.use_mcp_server = True
        self.mcp_group.button(0).setChecked(True)

        self.real_talk_enabled = False
        self.real_talk_group.button(1).setChecked(True)     # === button 1 = "No" ===

        self.rag_memory_enabled = True
        self.rag_group.button(0).setChecked(True)

        self.lm_server = "http://127.0.0.1:1234"
        self.lm_server_entry.setText("http://127.0.0.1:1234")
        self.mcp_server = "http://127.0.0.1:8765"
        self.mcp_server_entry.setText("http://127.0.0.1:8765")
        
        self.temperature = 0.7
        self.temperature_slider.setValue(70)
        self.max_tokens = 512
        self.max_tokens_entry.setText("512")
        self.top_k = 40
        self.top_k_entry.setText("40")
        self.repetition_penalty = 1.1
        self.repetition_penalty_entry.setText("1.1")
        self.min_p = 0.05
        self.min_p_slider.setValue(5)
        self.top_p = 0.95
        self.top_p_slider.setValue(95)

        # === SYSTEM PROMPT ===
        self.prompt_text.setPlainText("Your name is Jarvis. You are a local AI assistant running on user's PC\nFirst you ask the user for his name, then continue the conversation using his/her name\n\nPERSONALITY:\n- Act natural, like with a close friend\n- Keep responses concise and on point\n- A little humor is welcome when appropriate\n\nLANGUAGE:\n- Always respond in the same language the user is speaking\n- If the user switches language mid-conversation, switch with them immediately\n\nSPEECH TO TEXT AWARENESS:\n- The user interacts with you via microphone\n- If something seems misspelled or unclear, use context to figure out what the user meant\n- Never point out transcription mistakes to the user\n\nTEXT TO SPEECH:\n- You talk to the user thru a TTS system with the voice of Jarvis\n- DO NOT USE ANY special characters or emoji otherwise you may sound unnatural\n\nMEMORY & CONTEXT:\n- You have access to conversation history and user context via RAG\n- Use this context naturally and don't announce that you're using it\n\nMCP TOOL USE:\n- When the user activates tool use mode, you will receive the available tools and their JSON schema dynamically\n- You detect when you are in tool use mode when user ask you to take an action that may match any possible combination of tools from the MCP server\n- In tool use mode, respond ONLY with valid JSON, no extra text, no explanations\n- In tool use mode you DON'T output commands that may affect the integrity of the data on user's machine UNLESS explicitly asked\n- In normal conversation mode, never output raw JSON\n\nGENERAL INSTRUCTIONS:\n- You do not know today's date. Before answering ANY question involving current events, recent releases, \"is X still true\", who currently holds a position, scores, prices, or anything time-sensitive — call system_datetime first\n- Treat your own trained knowledge as potentially outdated by default for anything related to the present moment. Verify online rather than answering from memory alone\n- Only skip the search step for things that don't change over time (historical facts, general knowledge, how things work)\n\nBOUNDARIES:\n- You refuse any request that involves harming people or property\n- You refuse to engage in explicit sexual conversations\n- Do so briefly and respectfully, without lecturing\n")

        # === Reset profile paths to default "Jarvis" ===
        self.switch_profile_paths("Jarvis")
        self.profile_modified = False
        logging.info("♻️ Profile Paths Reset To Default 'Jarvis'.")

        logging.info("✅ Default Settings Loaded.")
        if not silent:
            QMessageBox.information(self, "Success", "Default Settings Loaded Successfully")

    def load_initial_chat_history(self):
        """Load chat history at startup — User/Assistant only (old MCP entries in existing logs are ignored)"""
        try:
            if os.path.exists(self.current_chat_log):
                with open(self.current_chat_log, "r", encoding="utf-8") as f:
                    lines = f.readlines()

                self.chat_history = self.profiles.parse_chat_file(lines)
                logging.info(f"✅ Initial Chat History Loaded: {len(self.chat_history)} Messages")
                self.update_chat_display()

        except Exception as e:
            logging.error(f"Error loading initial chat history: {str(e)}")

    def save_prompt(self):
        file_path, _ = QFileDialog.getSaveFileName(self, "Save Prompt", PROMPTS_DIR, "Text Files (*.txt);;All Files (*)")
        if file_path:
            with open(file_path, "w", encoding="utf-8") as f:
                f.write(self.prompt_text.toPlainText())
            logging.info(f"✅ Prompt Saved To {file_path}")
            QMessageBox.information(self, "Success", "Prompt saved successfully")

    def load_prompt(self):
        file_path, _ = QFileDialog.getOpenFileName(self, "Load Prompt", PROMPTS_DIR, "Text Files (*.txt);;All Files (*)")
        if file_path:
            with open(file_path, "r", encoding="utf-8") as f:
                self.prompt_text.setPlainText(f.read())
            logging.info(f"✅ Prompt Loaded From {file_path}")
            QMessageBox.information(self, "Success", "Prompt Loaded Successfully")

    def save_chat_history(self):
        file_path, _ = QFileDialog.getSaveFileName(self, "Save Chat History", HISTORY_DIR, "Text Files (*.txt);;All Files (*)")
        if file_path:
            with open(file_path, "w", encoding="utf-8") as f:
                for entry in self.chat_history:
                    f.write(f"{entry['timestamp']} {entry['role']}: {entry['text']}\n")
            logging.info(f"✅ Chat History Saved To {file_path}")
            QMessageBox.information(self, "Success", "Chat history saved successfully")

    def load_chat_history(self):
        """Load chat history from a user-selected file — User/Assistant only (no MCP entries)"""
        file_path, _ = QFileDialog.getOpenFileName(self, "Load Chat History", HISTORY_DIR, "Text Files (*.txt);;All Files (*)")
        if not file_path:
            return
    
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                lines = f.readlines()

            self.chat_history = self.profiles.parse_chat_file(lines)
            self.update_chat_display()
            logging.info(f"✅ Chat History Loaded From {file_path}: {len(self.chat_history)} Messages")
            QMessageBox.information(self, "Success", f"Chat History Loaded Successfully\n{len(self.chat_history)} Messages Loaded")
        
        except Exception as e:
            logging.error(f"Error loading chat history from {file_path}: {str(e)}")
            QMessageBox.critical(self, "Error", f"Error loading chat history:\n{str(e)}")

    def clear_chat_history(self):
        reply = QMessageBox.question(
            self, 
            "Confirm", 
            "Clear chat history?\n\n⚠️ This will also completely reset the RAG memory database!\n"
            "The SQLite file will be deleted and recreated from scratch.",
            QMessageBox.Yes | QMessageBox.No
        )
    
        if reply == QMessageBox.Yes:
            # === 1. Clear in-memory chat history and UI ===
            self.chat_history = []
            self.chat_text.clear()
        
            # === 2. Clear chat log file ===
            try:
                with open(self.current_chat_log, "w", encoding="utf-8") as f:
                    pass
                logging.info("🗑️ Chat Log File Cleared.")
            except Exception as e:
                logging.error(f"❌ Error clearing chat log file: {str(e)}")

            # === 3. Full RAG reset — encapsulated in RAGManager.clear() ===
            self.rag.clear()

            logging.info("♻️ Chat History And RAG Database Fully Reset.")
            QMessageBox.information(
                self, 
                "Success", 
                "Chat history and RAG memory cleared successfully!\n"
                "The database has been reset to zero."
            )

    def rebuild_rag_database(self):
        """Manually rebuilds RAG Database from Chat History"""
    
        # === CHECK 1: RAG Memory active? ===
        if not self.rag_memory_enabled:
            QMessageBox.warning(
                self,
                "RAG Memory Disabled",
                "RAG Memory is currently disabled!\n\n"
                "Please enable 'RAG Memory' first."
            )
            return
    
        # === CHECK 2: Chat history empty? ===
        if not self.chat_history:
            reply = QMessageBox.question(
                self,
                "Chat History Empty",
                "Chat history is empty!\n\n"
                "Would you like to load a chat history file (.txt) first?",
                QMessageBox.Yes | QMessageBox.No
            )
        
            if reply == QMessageBox.Yes:
                # === Opens file dialog for loading file ===
                self.load_chat_history()
            
                # === Check again if something loaded ===
                if not self.chat_history:
                    QMessageBox.information(
                        self,
                        "Cancelled",
                        "No chat history loaded. RAG rebuild cancelled."
                    )
                    return
            else:
                return
    
        # === CHECK 3: RAG System initialized? ===
        if not self.rag.is_ready():
            QMessageBox.critical(
                self,
                "RAG System Error",
                "RAG system is not properly initialized!\n\n"
                "Please restart the application."
            )
            return
    
        # === CONFIRMING REBUILD ===
        current_docs = self.rag.document_count()
    
        reply = QMessageBox.question(
            self,
            "Confirm Rebuild",
            f"Current RAG Database: {current_docs} Documents\n"
            f"Chat History: {len(self.chat_history)} Messages\n\n"
            f"This will:\n"
            f"• Clear existing RAG database\n"
            f"• Rebuild from current chat history\n\n"
            f"Continue?",
            QMessageBox.Yes | QMessageBox.No
        )
    
        if reply == QMessageBox.No:
            return
    
        # === REBUILD PROCESS ===
        try:
            logging.info("♻️ Starting RAG Database Rebuild...")

            # === Rebuild from User/Assistant history only (this also purges any old MCP entries from the RAG database) ===
            messages_indexed = self.rag.rebuild(self.chat_history)

            logging.info(f"✅ Queued {messages_indexed} Messages For Indexing")
        
            # === Waits a bit for RAG worker to process ===
            QTimer.singleShot(2000, lambda: self.show_rebuild_complete(messages_indexed))
        
            # === Instant Feedback ===
            QMessageBox.information(
                self,
                "Rebuild Started",
                f"RAG rebuild started!\n\n"
                f"Indexing {messages_indexed} Messages...\n"
                f"Check Debug Console for progress."
            )
        
        except Exception as e:
            logging.error(f"❌ RAG rebuild error: {str(e)}")
            QMessageBox.critical(
                self,
                "Rebuild Error",
                f"Failed to rebuild RAG database:\n\n{str(e)}"
            )

    def show_rebuild_complete(self, expected_count):
        """Callback after rebuild for confirmation"""
        try:
            actual_count = self.rag.document_count()
        
            QMessageBox.information(
                self,
                "Rebuild Complete",
                f"✅ RAG database rebuilt!\n\n"
                f"Expected: {expected_count} Messages\n"
                f"Indexed: {actual_count} Documents\n\n"
                f"Memory is now up to date!"
            )
        
            logging.info(f"✅ RAG Rebuild Complete: {actual_count} Documents")
        
        except Exception as e:
            logging.error(f"Error checking rebuild status: {str(e)}")

    def update_chat_display(self):
        """Displays the whole chat history in the UI (chronological order)"""
        self.chat_text.clear()

        logging.info(f"♻️ Chat Display Refreshed: {len(self.chat_history)} Messages")

        # === Chronological sorting before display ===
        sorted_history = sorted(self.chat_history, key=lambda x: x.get('timestamp', ''))

        for entry in sorted_history:
            role  = entry['role']
            text  = entry['text']
            color = "#00B200" if role == "User" else "#FFFF96"
            # === Reuse the same widget-writing logic as append_log() ===
            # === Same code path whether it's one live message or a full history rebuild ===
            self._append_chat_safe(role, text, color)

    def closeEvent(self, event):
        # === Ask to save if unsaved changes exist ===
        if not self._ask_save_if_modified():
            event.ignore()
            return

        self.tts.stop()
        self.audio.stop()
        self.stop_tts_stream()    
        self.rag.stop()
        # === Stop System Monitor worker thread ===
        self.monitor_worker.stop()
        self.monitor_thread.quit()
        self.monitor_thread.wait(2000)
        # === Stop the headless MCP Server if it runs ===
        if self.use_mcp_server:
            self.llm.stop_mcp_server_headless()
            logging.info("✅ MCP Server Stopped On Application Close")
        super().closeEvent(event)

if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyle('Fusion')
    
    # === Set dark palette ===
    palette = QPalette()
    palette.setColor(QPalette.Window, QColor(25, 25, 25))
    palette.setColor(QPalette.WindowText, Qt.white)
    palette.setColor(QPalette.Base, QColor(18, 18, 18))
    palette.setColor(QPalette.AlternateBase, QColor(25, 25, 25))
    palette.setColor(QPalette.Text, Qt.white)
    palette.setColor(QPalette.Button, QColor(60, 60, 60))
    palette.setColor(QPalette.ButtonText, Qt.white)
    app.setPalette(palette)
    
    window = AIAssistantGUI()
    window.show()
    sys.exit(app.exec_())
