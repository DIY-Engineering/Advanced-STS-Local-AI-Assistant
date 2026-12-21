"""
Windows CLI Plugin - SECURE VERSION
windows_cli with a blacklist (Restricted mode), Full Access mode and shell=False.
Split out of the former Windows Tools plugin - behaviour is unchanged in this step.
"""

import subprocess

# === Config namespace of the former Windows Tools plugin (its manifest "name"). Used ONCE to migrate cli_access_level / cli_blacklist ===
LEGACY_CONFIG_NAMESPACE = "windows_tools"

# ============ DEFAULT BLACKLIST ============
# Dangerous commands that should not be executed in Restricted mode
DEFAULT_BLACKLIST = [
    "format",
    "del",
    "rm",
    "rmdir",
    "rd",
    "erase",
    "deltree",
    "shutdown",
    "reboot",
    "restart",
    "logoff",
    "taskkill",
    "net",
    "netsh",
    "reg",
    "regedit",
    "diskpart",
    "cipher",
    "bcdedit",
    "wmic",
    "powercfg",
    "schtasks",
    "attrib",
]


class WindowsCLIPlugin(BasePlugin):
    """Windows CLI with SECURE blacklist system"""

    def activate(self):
        self.log("Activating...")

        # === One-time migration of the CLI settings from the former Windows Tools plugin ===
        self._migrate_legacy_config()

        # Load or initialize blacklist
        blacklist = self.get_config("cli_blacklist", [])
        if not blacklist:
            # Set default blacklist
            self.set_config("cli_blacklist", DEFAULT_BLACKLIST)

        self.log("Activated", "info")
        return True

    def deactivate(self):
        return True

    def _migrate_legacy_config(self):
        """Copy cli_access_level / cli_blacklist from plugins.<LEGACY_CONFIG_NAMESPACE>.* when this plugin has no own value yet."""
        for key in ("cli_access_level", "cli_blacklist"):
            if self.get_config(key, None):
                continue
            legacy = self.config_manager.get(f"plugins.{LEGACY_CONFIG_NAMESPACE}.{key}", None)
            if legacy:
                self.set_config(key, legacy)
                self.log(f"Migrated setting '{key}' from the former Windows Tools plugin", "info")

    # ============ GUI METHODS ============
    
    def get_frame_size(self):
        """Standard 380x80 frame"""
        return (380, 80)
    
    def create_gui_frame(self, parent, x, y):
        """Create Windows CLI GUI frame - SECURE with blacklist button!"""
        from PyQt5.QtWidgets import (QGroupBox, QLabel, QPushButton, 
                                     QButtonGroup, QRadioButton)
        from PyQt5.QtGui import QPixmap
        from PyQt5.QtCore import Qt
        import os
        
        # Styles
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
        
        LABEL_STYLE = "color: #FFFFFF; border: none;"
        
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
        
        # Create frame
        frame = QGroupBox("Windows CLI", parent)
        frame.setGeometry(x, y, 380, 80)
        frame.setStyleSheet(GROUP_STYLE)
        
        # Logo
        logo = QLabel(frame)
        logo.setGeometry(8, 38, 32, 32)
        
        # Try to load CLI logo
        plugin_graphics = os.path.join(self.plugin_dir, "Graphics", "CLI.png")
        if os.path.exists(plugin_graphics):
            pixmap = QPixmap(plugin_graphics)
            logo.setPixmap(pixmap.scaled(32, 32, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        else:
            logo.setText("💻")
            logo.setStyleSheet("color: #FFFFFF; border: none; font-size: 16pt;")
        
        # Access Level Label
        access_label = QLabel("= Access Level =", frame)
        access_label.setGeometry(84, 30, 110, 20)
        access_label.setStyleSheet(LABEL_STYLE)
        
        # Radio buttons with CORRECT colors
        cli_access_group = QButtonGroup(frame)
        
        current_access = self.get_config("cli_access_level", "restricted")
        
        # Restricted mode (VERDE - safe)
        radio_restricted = QRadioButton("Restricted", frame)
        radio_restricted.setGeometry(48, 50, 90, 20)
        
        if current_access == "restricted":
            # Active: GREEN (safe)
            radio_restricted.setStyleSheet("""
                QRadioButton {
                    color: #00FF00;
                    font-weight: bold;
                }
                QRadioButton::indicator {
                    width: 6px;
                    height: 6px;
                }
                QRadioButton::indicator::unchecked {
                    border: 2px solid #00FF00;
                    border-radius: 7px;
                    background-color: #191919;
                }
                QRadioButton::indicator::checked {
                    border: 2px solid #00FF00;
                    border-radius: 7px;
                    background-color: #00FF00;
                }
            """)
        else:
            # Inactive: Gray
            radio_restricted.setStyleSheet("""
                QRadioButton {
                    color: #666666;
                }
                QRadioButton::indicator {
                    width: 6px;
                    height: 6px;
                }
                QRadioButton::indicator::unchecked {
                    border: 2px solid #666666;
                    border-radius: 7px;
                    background-color: #191919;
                }
            """)
        
        radio_restricted.setChecked(current_access == "restricted")
        radio_restricted.toggled.connect(lambda checked: self._on_access_changed("restricted") if checked else None)
        cli_access_group.addButton(radio_restricted, 0)
        
        # Full Access mode (ROȘU - dangerous)
        radio_full = QRadioButton("Full Access", frame)
        radio_full.setGeometry(130, 50, 90, 20)
        
        if current_access == "full":
            # Active: RED (dangerous)
            radio_full.setStyleSheet("""
                QRadioButton {
                    color: #FF0000;
                    font-weight: bold;
                }
                QRadioButton::indicator {
                    width: 6px;
                    height: 6px;
                }
                QRadioButton::indicator::unchecked {
                    border: 2px solid #FF0000;
                    border-radius: 7px;
                    background-color: #191919;
                }
                QRadioButton::indicator::checked {
                    border: 2px solid #FF0000;
                    border-radius: 7px;
                    background-color: #FF0000;
                }
            """)
        else:
            # Inactive: Gray
            radio_full.setStyleSheet("""
                QRadioButton {
                    color: #666666;
                }
                QRadioButton::indicator {
                    width: 6px;
                    height: 6px;
                }
                QRadioButton::indicator::unchecked {
                    border: 2px solid #666666;
                    border-radius: 7px;
                    background-color: #191919;
                }
            """)
        
        radio_full.setChecked(current_access == "full")
        radio_full.toggled.connect(lambda checked: self._on_access_changed("full") if checked else None)
        cli_access_group.addButton(radio_full, 1)
        
        # Store references for dynamic updates
        self.radio_restricted = radio_restricted
        self.radio_full = radio_full
        
        # Blacklist button (bottom right)
        blacklist_btn = QPushButton("Blacklist", frame)
        blacklist_btn.setGeometry(212, 50, 160, 20)
        blacklist_btn.setStyleSheet(BUTTON_STYLE)
        blacklist_btn.clicked.connect(self._on_blacklist_clicked)
        
        return frame
    
    def _on_access_changed(self, new_level):
        """Handle access level change with dynamic styling"""
        self.set_config("cli_access_level", new_level)
        self.log(f"🔒 Access level: {new_level}")
        
        # Update radio button styles dynamically
        if new_level == "restricted":
            # Restricted active (GREEN)
            self.radio_restricted.setStyleSheet("""
                QRadioButton {
                    color: #00FF00;
                    font-weight: bold;
                }
                QRadioButton::indicator {
                    width: 6px;
                    height: 6px;
                }
                QRadioButton::indicator::unchecked {
                    border: 2px solid #00FF00;
                    border-radius: 7px;
                    background-color: #191919;
                }
                QRadioButton::indicator::checked {
                    border: 2px solid #00FF00;
                    border-radius: 7px;
                    background-color: #00FF00;
                }
            """)
            # Full inactive (GRAY)
            self.radio_full.setStyleSheet("""
                QRadioButton {
                    color: #666666;
                }
                QRadioButton::indicator {
                    width: 6px;
                    height: 6px;
                }
                QRadioButton::indicator::unchecked {
                    border: 2px solid #666666;
                    border-radius: 7px;
                    background-color: #191919;
                }
            """)
        else:
            # Full active (RED)
            self.radio_full.setStyleSheet("""
                QRadioButton {
                    color: #FF0000;
                    font-weight: bold;
                }
                QRadioButton::indicator {
                    width: 6px;
                    height: 6px;
                }
                QRadioButton::indicator::unchecked {
                    border: 2px solid #FF0000;
                    border-radius: 7px;
                    background-color: #191919;
                }
                QRadioButton::indicator::checked {
                    border: 2px solid #FF0000;
                    border-radius: 7px;
                    background-color: #FF0000;
                }
            """)
            # Restricted inactive (GRAY)
            self.radio_restricted.setStyleSheet("""
                QRadioButton {
                    color: #666666;
                }
                QRadioButton::indicator {
                    width: 6px;
                    height: 6px;
                }
                QRadioButton::indicator::unchecked {
                    border: 2px solid #666666;
                    border-radius: 7px;
                    background-color: #191919;
                }
            """)
    
    def _on_blacklist_clicked(self):
        """Open blacklist editor dialog"""
        from PyQt5.QtWidgets import QDialog, QVBoxLayout, QTextEdit, QPushButton, QLabel, QApplication
        
        dialog = QDialog()
        dialog.setWindowTitle("Command Blacklist Editor")
        dialog.resize(400, 300)
        dialog.setStyleSheet("QDialog { background-color: #191919; }")
        
        # Centreaza fereastra pe ecran
        screen = QApplication.primaryScreen().geometry()
        x = (screen.width() - 400) // 2
        y = (screen.height() - 300) // 2
        dialog.move(x, y)
        
        layout = QVBoxLayout()
        
        # Info label
        info = QLabel("⚠️ Commands in blacklist are BLOCKED in Restricted mode.\nFull Access mode IGNORES blacklist (executes everything).")
        info.setStyleSheet("color: #FFFFFF; padding: 10px;")
        info.setWordWrap(True)
        layout.addWidget(info)
        
        # Text editor
        editor = QTextEdit()
        editor.setStyleSheet("""
            QTextEdit {
                background-color: #121212;
                color: #FFFFFF;
                border: 1px solid #FFFFFF;
                border-radius: 5px;
                font-family: 'Courier New';
            }
        """)
        
        # Load current blacklist
        blacklist = self.get_config("cli_blacklist", DEFAULT_BLACKLIST)
        editor.setPlainText("\n".join(blacklist))
        layout.addWidget(editor)
        
        # Save button
        save_btn = QPushButton("Save Blacklist")
        save_btn.setStyleSheet("""
            QPushButton {
                background-color: #00FF00;
                color: #000000;
                border-radius: 5px;
                font-weight: bold;
                padding: 5px;
            }
            QPushButton:hover { background-color: #00CC00; }
        """)
        save_btn.clicked.connect(lambda: self._save_blacklist(editor.toPlainText(), dialog))
        layout.addWidget(save_btn)
        
        dialog.setLayout(layout)
        dialog.exec_()
    
    def _save_blacklist(self, text, dialog):
        """Save blacklist from editor"""
        # Parse commands (one per line, strip whitespace)
        commands = [line.strip().lower() for line in text.split('\n') if line.strip()]
        
        self.set_config("cli_blacklist", commands)
        self.log(f"✅ Blacklist updated: {len(commands)} commands")
        
        dialog.accept()

    # ============ MCP TOOLS ============

    def get_tools(self):
        """Return the Windows CLI tool"""
        return [
            {"name": "windows_cli", "description": "Execute CLI command", "inputSchema": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}},
        ]

    def get_prompt_section(self):
        """Return detailed prompt section for Windows CLI"""
        return """=== WINDOWS CLI ===

- windows_cli: Execute Windows CLI commands
  * Available commands: ipconfig, tasklist, dir, ping, netstat, systeminfo, and more
  * Can manage processes, services, network, and system
  * The current access mode (Restricted/Full Access) is NOT announced here -
    it can change at any time from the plugin's GUI without reconnecting.
    Just call the tool; if it's blocked, the tool result will say so clearly
    and name the current mode. Don't assume a mode from earlier in the chat.

WINDOWS CLI USAGE EXAMPLES:

User: "Show network configuration"
→ {"id": "call_1", "tool": "windows_cli", "arguments": {"command": "ipconfig /all"}}

User: "List running processes"
→ {"id": "call_2", "tool": "windows_cli", "arguments": {"command": "tasklist"}}

User: "Check disk space"
→ {"id": "call_3", "tool": "windows_cli", "arguments": {"command": "wmic logicaldisk get size,freespace,caption"}}
"""

    def handle_tool_call(self, tool_name, arguments):
        """Execute tool"""
        try:
            if tool_name == "windows_cli":
                result = self._execute_cli(arguments or {})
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

    # ============ CLI EXECUTION ============

    def _execute_cli(self, args):
        """🔒 SECURE: Execute with blacklist check and shell=False"""
        command = args.get("command", "")
        
        if not command:
            return {"ok": False, "error": "No command provided"}
        
        access_level = self.get_config("cli_access_level", "restricted")
        
        # 🔒 SECURITY: Check blacklist in Restricted mode
        if access_level == "restricted":
            blacklist = self.get_config("cli_blacklist", DEFAULT_BLACKLIST)
            
            # Extract base command (first word)
            cmd_base = command.split()[0].lower() if command.split() else ""
            
            # Check if command is blacklisted
            if cmd_base in blacklist:
                return {
                    "ok": False,
                    "error": f"⚠️ Command '{cmd_base}' is BLACKLISTED in Restricted mode.\nSwitch to Full Access to execute, or remove from blacklist."
                }
        
        # Full Access mode: IGNORE blacklist, execute everything
        
        try:
            # 🔒 SECURITY: Use shell=False and pass command as list
            # Parse command into list for shell=False
            import shlex
            try:
                cmd_list = shlex.split(command)
            except:
                # If parsing fails, use simple split
                cmd_list = command.split()
            
            result = subprocess.run(
                cmd_list,
                shell=False,  # 🔒 SECURITY: Never use shell=True
                capture_output=True,
                text=True,
                timeout=30
            )
            
            return {
                "ok": True,
                "stdout": result.stdout,
                "stderr": result.stderr,
                "returncode": result.returncode
            }
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "Command timeout (30s)"}
        except FileNotFoundError:
            return {"ok": False, "error": f"Command not found: {cmd_list[0] if cmd_list else command}"}
        except Exception as e:
            return {"ok": False, "error": str(e)}
