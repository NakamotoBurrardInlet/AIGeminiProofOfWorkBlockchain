# main_gui.py
"""
PROOF OF A.I. ALGORITHM (PoAIA) v2.0 — PyQt6 CORE WALLET, MINER, EXPLORER & P2P NODE
Guaranteed lightweight GPU-free raster rendering (works on any GPU, VM, integrated graphics,
X11, Wayland, or headless server via automatic QPA plugin bootstrapping & offscreen fallback).
"""

import argparse
import asyncio
import json
import os
import sys
from datetime import datetime
from typing import Dict, List, Optional


def _parse_args():
    parser = argparse.ArgumentParser(description="Proof of A.I. Algorithm (PoAIA) v2.0 Core Node")
    parser.add_argument("--db", default="poaia_blockchain.db", help="SQLite blockchain DB path")
    parser.add_argument("--host", default="127.0.0.1", help="P2P TCP listen host")
    parser.add_argument("--port", type=int, default=18333, help="P2P TCP listen port")
    parser.add_argument("--block-time", type=int, default=5, help="Target block cycle seconds (1-300)")
    parser.add_argument("--threads", type=int, default=1, help="PoW mining CPU threads (1-4)")
    parser.add_argument("--peer", action="append", help="Bootstrap peer host:port (repeatable)")
    parser.add_argument(
        "--renderer",
        choices=["auto", "software", "xcb", "wayland", "offscreen"],
        default="auto",
        help="Qt6 display backend override (default: auto safe raster mode)",
    )
    parser.add_argument("--headless", action="store_true", help="Run node purely in CLI with zero GUI")
    return parser.parse_args()


def _bootstrap_qt_environment(renderer_mode: str) -> str:
    """
    Configures safe GPU-free Qt6 raster rendering & verifies plugin paths BEFORE importing PyQt6.
    Eliminates 'Could not find the Qt platform plugin xcb' & driver-related segfaults.
    """
    # Force pure CPU/software paths for any internal Qt graphics surface (0% GPU driver risk)
    os.environ.setdefault("QT_QUICK_BACKEND", "software")
    os.environ.setdefault("QT_OPENGL", "software")
    os.environ.setdefault("LIBGL_ALWAYS_SOFTWARE", "1")
    os.environ.setdefault("QT_XCB_GL_INTEGRATION", "none")

    # Drop stale Qt5 plugin overrides that commonly cause Qt5/Qt6 ABI segfaults
    for var in ("QT_PLUGIN_PATH", "QML2_IMPORT_PATH"):
        val = os.environ.get(var, "")
        if "qt5" in val.lower() or "pyqt5" in val.lower():
            os.environ.pop(var, None)

    # Probe valid Qt6 platforms directory without forcing an empty string
    cur_plugin = os.environ.get("QT_QPA_PLATFORM_PLUGIN_PATH", "")
    if not cur_plugin or not os.path.isdir(cur_plugin) or "qt5" in cur_plugin.lower():
        os.environ.pop("QT_QPA_PLATFORM_PLUGIN_PATH", None)
        candidates: List[str] = []
        try:
            import importlib.util
            spec = importlib.util.find_spec("PyQt6")
            if spec and spec.submodule_search_locations:
                base = list(spec.submodule_search_locations)[0]
                candidates.extend([
                    os.path.join(base, "Qt6", "plugins", "platforms"),
                    os.path.join(base, "Qt", "plugins", "platforms"),
                ])
        except Exception:
            pass
        candidates.extend([
            "/usr/lib/x86_64-linux-gnu/qt6/plugins/platforms",
            "/usr/lib/aarch64-linux-gnu/qt6/plugins/platforms",
            "/usr/lib/qt6/plugins/platforms",
        ])
        for path in candidates:
            if os.path.isdir(path) and (
                os.path.isfile(os.path.join(path, "libqxcb.so"))
                or os.path.isfile(os.path.join(path, "libqwayland-generic.so"))
                or os.path.isfile(os.path.join(path, "libqoffscreen.so"))
            ):
                os.environ["QT_QPA_PLATFORM_PLUGIN_PATH"] = path
                break

    if renderer_mode == "offscreen":
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        return "offscreen"
    if renderer_mode == "xcb":
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        return "xcb"
    if renderer_mode == "wayland":
        os.environ["QT_QPA_PLATFORM"] = "wayland"
        return "wayland"
    if renderer_mode == "software":
        if os.environ.get("DISPLAY"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"
            return "xcb-software"
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        return "offscreen"

    # Auto mode: pick active desktop session safely, else offscreen
    if sys.platform.startswith("linux"):
        has_display = bool(os.environ.get("DISPLAY"))
        has_wayland = bool(os.environ.get("WAYLAND_DISPLAY"))
        if not has_display and not has_wayland:
            os.environ["QT_QPA_PLATFORM"] = "offscreen"
            return "offscreen (no DISPLAY)"
        if has_display:
            os.environ.setdefault("QT_QPA_PLATFORM", "xcb")
            return "xcb-raster"
        os.environ.setdefault("QT_QPA_PLATFORM", "wayland")
        return "wayland-raster"
    return "native-raster"


def _run_headless(args):
    """Zero-GUI CLI daemon mode for servers, SSH sessions, or background mining nodes."""
    from ai_algo_manager import AIAlgoManager

    class _StdoutTerminal:
        def insertHtml(self, _html):
            pass

        def ensureCursorVisible(self):
            pass

    mgr = AIAlgoManager(
        log_terminal=None,
        db_path=args.db,
        listen_host=args.host,
        listen_port=args.port,
        block_time_sec=args.block_time,
        miner_threads=args.threads,
        bootstrap_peers=args.peer or [],
    )
    orig_log = mgr.log_message

    def cli_log(msg: str, color: str = "teal"):
        ts = datetime.now().strftime("%H:%M:%S")
        print(f"[{ts}] {msg}", flush=True)
        orig_log(msg, color)

    mgr.log_message = cli_log
    mgr.set_api_key(os.environ.get("GEMINI_API_KEY", ""), model_id=mgr.selected_model)
    try:
        asyncio.run(mgr.engine.start_engine())
    except KeyboardInterrupt:
        print("\nStopping PoAIA node cleanly...")
        mgr.engine.stop_engine()
    finally:
        mgr.shutdown()


def _run_gui(args):
    active_backend = _bootstrap_qt_environment(args.renderer)

    import qrcode
    from PyQt6.QtCore import QPointF, Qt, QThread, QTimer, pyqtSignal
    from PyQt6.QtGui import (
        QAction,
        QBrush,
        QColor,
        QFont,
        QImage,
        QPainter,
        QPalette,
        QPen,
        QPixmap,
        QPolygonF,
    )
    from PyQt6.QtWidgets import (
        QAbstractItemView,
        QApplication,
        QComboBox,
        QDialog,
        QDialogButtonBox,
        QDoubleSpinBox,
        QFileDialog,
        QFormLayout,
        QFrame,
        QGridLayout,
        QGroupBox,
        QHBoxLayout,
        QHeaderView,
        QInputDialog,
        QLabel,
        QLineEdit,
        QMainWindow,
        QMenuBar,
        QMessageBox,
        QPushButton,
        QSizePolicy,
        QSpinBox,
        QTableWidget,
        QTableWidgetItem,
        QTabWidget,
        QTextEdit,
        QVBoxLayout,
        QWidget,
    )

    from ai_algo_manager import SUPPORTED_MODELS, AIAlgoManager
    from blockchain_core import MIN_TX_FEE_SATS, sats_to_aia
    from wallet_crypto import is_valid_address

    def render_qr_pixmap(data: str, module_px: int = 4, quiet: int = 2) -> QPixmap:
        """Pure-Python qrcode matrix -> QImage/QPixmap (zero Pillow/ImageQt C-extension risk)."""
        qr = qrcode.QRCode(
            version=None,
            error_correction=qrcode.constants.ERROR_CORRECT_L,
            box_size=1,
            border=quiet,
        )
        qr.add_data(data)
        qr.make(fit=True)
        matrix = qr.get_matrix()
        dim = len(matrix)
        px_size = dim * module_px
        img = QImage(px_size, px_size, QImage.Format.Format_RGB32)
        img.fill(QColor(255, 255, 255))
        painter = QPainter(img)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0))
        for r, row in enumerate(matrix):
            for c, dark in enumerate(row):
                if dark:
                    painter.drawRect(c * module_px, r * module_px, module_px, module_px)
        painter.end()
        return QPixmap.fromImage(img)

    # --- Lightweight Pure-QPainter Telemetry Widgets ---

    class DifficultyChartWidget(QWidget):
        """Zero-GPU dual-curve difficulty + AI swirl multiplier chart using pure QPainter."""

        def __init__(self, parent=None):
            super().__init__(parent)
            self._series: List[Dict] = []
            self.setMinimumHeight(180)
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        def set_series(self, series: List[Dict]):
            self._series = series
            self.update()

        def paintEvent(self, _event):
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            w, h = self.width(), self.height()

            # Dark matte backdrop
            painter.fillRect(0, 0, w, h, QColor(18, 22, 26))
            painter.setPen(QPen(QColor(0, 180, 180), 1))
            painter.drawRect(0, 0, w - 1, h - 1)

            pad_l, pad_r, pad_t, pad_b = 58, 18, 26, 26
            pw = max(10, w - pad_l - pad_r)
            ph = max(10, h - pad_t - pad_b)

            # Header legend
            painter.setFont(QFont("Monospace", 9, QFont.Weight.Bold))
            painter.setPen(QColor(0, 255, 204))
            painter.drawText(pad_l, 16, "— PoAIA Final Diff")
            painter.setPen(QColor(255, 215, 0))
            painter.drawText(pad_l + 150, 16, "-- BTC Base Diff")
            painter.setPen(QColor(255, 85, 170))
            painter.drawText(pad_l + 290, 16, "▮ AI Swirl (0.75x–1.35x)")

            if not self._series or len(self._series) < 2:
                painter.setPen(QColor(130, 170, 170))
                painter.drawText(
                    self.rect(),
                    Qt.AlignmentFlag.AlignCenter,
                    "Mine at least 2 blocks to render live BTC vs. AI Difficulty Curve",
                )
                painter.end()
                return

            btc_vals = [float(d["btc_difficulty"]) for d in self._series]
            fin_vals = [float(d["final_difficulty"]) for d in self._series]
            ai_mults = [float(d["ai_multiplier"]) for d in self._series]
            y_min = min(min(btc_vals), min(fin_vals)) * 0.90
            y_max = max(max(btc_vals), max(fin_vals)) * 1.10
            if y_max <= y_min:
                y_max = y_min + 1.0

            # Horizontal grid lines
            painter.setFont(QFont("Monospace", 8))
            for i in range(5):
                frac = i / 4.0
                gy = pad_t + ph * (1.0 - frac)
                val = y_min + frac * (y_max - y_min)
                painter.setPen(QPen(QColor(42, 58, 62), 1, Qt.PenStyle.DashLine))
                painter.drawLine(int(pad_l), int(gy), int(pad_l + pw), int(gy))
                painter.setPen(QColor(160, 200, 200))
                painter.drawText(6, int(gy + 4), f"{val:.3f}")

            n = len(self._series)
            step_x = pw / max(1, n - 1)

            # AI swirl vertical indicator bars (subtle bottom band)
            bar_w = max(2.0, min(8.0, step_x * 0.45))
            for i, m in enumerate(ai_mults):
                cx = pad_l + i * step_x
                norm = max(0.0, min(1.0, (m - 0.75) / 0.60))
                bh = max(3.0, norm * ph * 0.30)
                color = QColor(0, 230, 118, 95) if m >= 1.0 else QColor(255, 64, 150, 95)
                painter.fillRect(int(cx - bar_w / 2), int(pad_t + ph - bh), int(bar_w), int(bh), color)

            def to_poly(vals: List[float]) -> QPolygonF:
                pts = []
                for idx, v in enumerate(vals):
                    x = pad_l + idx * step_x
                    y = pad_t + ph * (1.0 - (v - y_min) / (y_max - y_min))
                    pts.append(QPointF(x, y))
                return QPolygonF(pts)

            # BTC base dashed curve
            painter.setPen(QPen(QColor(255, 215, 0), 2, Qt.PenStyle.DashLine))
            painter.drawPolyline(to_poly(btc_vals))

            # Final PoAIA difficulty curve
            painter.setPen(QPen(QColor(0, 255, 204), 2, Qt.PenStyle.SolidLine))
            painter.drawPolyline(to_poly(fin_vals))

            # X-axis block height labels
            painter.setPen(QColor(150, 185, 185))
            painter.drawText(pad_l, h - 8, f"#{self._series[0]['block_height']}")
            mid = len(self._series) // 2
            painter.drawText(int(pad_l + pw / 2 - 12), h - 8, f"#{self._series[mid]['block_height']}")
            painter.drawText(int(pad_l + pw - 36), h - 8, f"#{self._series[-1]['block_height']}")
            painter.end()

    # --- Dedicated Asyncio Worker Thread ---

    class AsyncEngineThread(QThread):
        log_signal = pyqtSignal(str, str)

        def __init__(self, manager: AIAlgoManager, parent=None):
            super().__init__(parent)
            self.manager = manager
            self.engine = manager.engine
            self.loop: Optional[asyncio.AbstractEventLoop] = None

        def run(self):
            self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.loop)
            self.manager.active_loop = self.loop
            self.manager.log_signal = self.log_signal
            self.engine.task = self.loop.create_task(self.engine.start_engine())
            try:
                self.loop.run_until_complete(self.engine.task)
            except asyncio.CancelledError:
                pass
            finally:
                pending = asyncio.all_tasks(self.loop)
                for t in pending:
                    t.cancel()
                if pending:
                    self.loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                self.loop.close()
                self.manager.active_loop = None

        def stop(self):
            if self.loop and self.loop.is_running():
                self.loop.call_soon_threadsafe(self.engine.stop_engine)
            self.wait(5000)

    # --- Send Transaction Dialog ---

    class SendTxDialog(QDialog):
        def __init__(self, manager: AIAlgoManager, prefill_address: str = "", parent=None):
            super().__init__(parent)
            self.manager = manager
            self.setWindowTitle("Send %AIA% — Signed secp256k1 UTXO Transaction")
            self.setMinimumWidth(490)
            self.setStyleSheet("background-color: #181C20; color: #00FFFF;")

            layout = QVBoxLayout(self)
            form = QFormLayout()

            bal = sats_to_aia(manager.db.get_balance_sats(manager.wallet_address))
            bal_lbl = QLabel(f"{bal:.8f} %AIA% (confirmed & unspent)")
            bal_lbl.setStyleSheet("color: #00FF88; font-weight: bold;")
            form.addRow("Spendable Balance:", bal_lbl)

            self.to_input = QLineEdit(prefill_address)
            self.to_input.setPlaceholderText("Recipient Base58Check Address (A...)")
            self.to_input.textChanged.connect(self._check_addr)
            form.addRow("Recipient:", self.to_input)

            self.addr_status = QLabel("Enter valid Base58Check %AIA% address")
            self.addr_status.setStyleSheet("color: #FFD700; font-size: 9pt;")
            form.addRow("", self.addr_status)

            self.amount_spin = QDoubleSpinBox()
            self.amount_spin.setDecimals(6)
            self.amount_spin.setRange(0.000010, max(0.000010, bal))
            self.amount_spin.setValue(min(1.0, max(0.000010, bal * 0.5)) if bal > 0 else 0.000010)
            form.addRow("Amount (%AIA%):", self.amount_spin)

            self.fee_spin = QDoubleSpinBox()
            self.fee_spin.setDecimals(6)
            self.fee_spin.setRange(sats_to_aia(MIN_TX_FEE_SATS), 10.0)
            self.fee_spin.setValue(sats_to_aia(MIN_TX_FEE_SATS))
            form.addRow("Miner Fee (%AIA%):", self.fee_spin)

            self.pass_input = QLineEdit()
            self.pass_input.setEchoMode(QLineEdit.EchoMode.Password)
            self.pass_input.setPlaceholderText("Only required if wallet is passphrase-encrypted")
            form.addRow("Passphrase:", self.pass_input)

            layout.addLayout(form)

            buttons = QDialogButtonBox(
                QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
            )
            buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Sign & Broadcast TX")
            buttons.accepted.connect(self.accept)
            buttons.rejected.connect(self.reject)
            layout.addWidget(buttons)
            self._check_addr(prefill_address)

        def _check_addr(self, text: str):
            t = text.strip()
            if not t:
                self.addr_status.setText("Enter valid Base58Check %AIA% address")
                self.addr_status.setStyleSheet("color: #FFD700; font-size: 9pt;")
            elif is_valid_address(t):
                self.addr_status.setText("Valid Base58Check checksum")
                self.addr_status.setStyleSheet("color: #00FF88; font-size: 9pt;")
            else:
                self.addr_status.setText("Invalid address checksum / format")
                self.addr_status.setStyleSheet("color: #FF5566; font-size: 9pt;")

        def values(self):
            return (
                self.to_input.text().strip(),
                self.amount_spin.value(),
                self.fee_spin.value(),
                self.pass_input.text(),
            )

    # --- Main PyQt6 Window ---

    class AIAlgoGUI(QMainWindow):
        def __init__(self, cli_args):
            super().__init__()
            self.setWindowTitle(
                f"PoAIA CORE v2.0 (PyQt6) — Port {cli_args.port} [{active_backend}]"
            )
            self.setGeometry(80, 60, 1240, 840)
            self._last_ui_sig = None
            self.apply_dark_theme()

            central = QWidget()
            self.setCentralWidget(central)
            self.main_layout = QVBoxLayout(central)
            self.main_layout.setContentsMargins(10, 6, 10, 8)
            self.main_layout.setSpacing(6)

            self.create_menu_bar()

            self.log_terminal = QTextEdit()
            self.log_terminal.setReadOnly(True)
            self.log_terminal.document().setMaximumBlockCount(1500)
            self.log_terminal.setFont(QFont("Monospace", 9))
            self.log_terminal.setStyleSheet(
                "QTextEdit { background-color: #14181C; color: #00FFCC; border: 1px solid #00AAAA; }"
            )

            self.manager = AIAlgoManager(
                log_terminal=self.log_terminal,
                db_path=cli_args.db,
                listen_host=cli_args.host,
                listen_port=cli_args.port,
                block_time_sec=cli_args.block_time,
                miner_threads=cli_args.threads,
                bootstrap_peers=cli_args.peer or [],
            )
            self.engine_thread: Optional[AsyncEngineThread] = None

            self.create_wallet_panel()
            self.create_api_panel()
            self.create_tabs()

            self.status_timer = QTimer(self)
            self.status_timer.timeout.connect(self.refresh_all_ui)
            self.status_timer.start(900)

            self.refresh_all_ui(force=True)
            self.manager.log_message(
                f"PyQt6 Raster Renderer active ({active_backend}). Zero OpenGL/GPU dependency."
            )

        def apply_dark_theme(self):
            palette = QPalette()
            palette.setColor(QPalette.ColorRole.Window, QColor(18, 22, 26))
            palette.setColor(QPalette.ColorRole.WindowText, QColor(0, 255, 240))
            palette.setColor(QPalette.ColorRole.Base, QColor(24, 30, 35))
            palette.setColor(QPalette.ColorRole.AlternateBase, QColor(30, 37, 44))
            palette.setColor(QPalette.ColorRole.Text, QColor(0, 255, 204))
            palette.setColor(QPalette.ColorRole.Button, QColor(36, 44, 52))
            palette.setColor(QPalette.ColorRole.ButtonText, QColor(0, 255, 240))
            palette.setColor(QPalette.ColorRole.Highlight, QColor(0, 128, 140))
            palette.setColor(QPalette.ColorRole.HighlightedText, QColor(255, 255, 255))
            self.setPalette(palette)
            self.setStyleSheet(
                "QGroupBox { border: 1px solid #008899; margin-top: 8px; padding-top: 8px; "
                "color: #FFD700; font-weight: bold; }"
                "QTableWidget { background-color: #161B20; alternate-background-color: #1C2329; "
                "gridline-color: #2A3D42; color: #00FFCC; border: 1px solid #2A4F55; }"
                "QHeaderView::section { background-color: #222B33; color: #FFD700; padding: 4px; "
                "border: 1px solid #354A50; font-weight: bold; }"
                "QTabBar::tab { background: #202830; color: #00FFFF; padding: 7px 14px; "
                "border: 1px solid #006677; }"
                "QTabBar::tab:selected { background: #004E5C; color: #FFD700; font-weight: bold; }"
                "QPushButton { background-color: #25303A; color: #00FFFF; border: 1px solid #008899; "
                "padding: 4px 10px; border-radius: 3px; }"
                "QPushButton:hover { background-color: #2E414E; }"
                "QLineEdit, QComboBox, QSpinBox { background-color: #161B20; color: #00FFCC; "
                "border: 1px solid #007788; padding: 3px 6px; }"
            )

        def create_menu_bar(self):
            mb = QMenuBar()
            self.setMenuBar(mb)

            f_menu = mb.addMenu("File")
            a_log = QAction("Save Terminal Log (JSON / CSV / LOG)", self)
            a_log.triggered.connect(self.save_log_popup)
            f_menu.addAction(a_log)

            a_exp = QAction("Export Full Blockchain (JSON)", self)
            a_exp.triggered.connect(self.export_chain_popup)
            f_menu.addAction(a_exp)

            a_exit = QAction("Exit", self)
            a_exit.triggered.connect(self.close)
            f_menu.addAction(a_exit)

            w_menu = mb.addMenu("Wallet")
            a_new = QAction("Generate New secp256k1 Address", self)
            a_new.triggered.connect(self.create_wallet_popup)
            w_menu.addAction(a_new)

            a_wif_exp = QAction("Export Active Key (WIF)", self)
            a_wif_exp.triggered.connect(self.export_wif_popup)
            w_menu.addAction(a_wif_exp)

            a_wif_imp = QAction("Import Key (WIF)", self)
            a_wif_imp.triggered.connect(self.import_wif_popup)
            w_menu.addAction(a_wif_imp)

            a_send = QAction("Send %AIA% Token (Signed TX)", self)
            a_send.triggered.connect(lambda: self.send_token_popup())
            w_menu.addAction(a_send)

            n_menu = mb.addMenu("Network")
            a_audit = QAction("Verify Full Blockchain (MTP-11 + PoW + ECDSA)", self)
            a_audit.triggered.connect(self.verify_chain_action)
            n_menu.addAction(a_audit)

            a_spv = QAction("Verify Transaction SPV Merkle Proof", self)
            a_spv.triggered.connect(self.verify_spv_popup)
            n_menu.addAction(a_spv)

            h_menu = mb.addMenu("Help")
            a_about = QAction("About PoAIA v2.0", self)
            a_about.triggered.connect(
                lambda: QMessageBox.information(
                    self,
                    "PoAIA Core v2.0 (PyQt6)",
                    "Proof of A.I. Algorithm (PoAIA) v2.0\n"
                    "• UI: Lightweight PyQt6 pure raster engine (no OpenGL/GPU required)\n"
                    "• Crypto: secp256k1 ECDSA, WIF backup, Base58Check (A...), SPV Merkle proofs\n"
                    "• Consensus: SHA256d PoW + MTP-11 + smoothed BTC retarget × AI swirl [0.75×–1.35×]\n"
                    "• Economics: 5.0 %AIA% halving / 210k blocks ±15% deterministic luck\n"
                    "• Storage: SQLite WAL atomic UTXO DB + isolated per-node .mccos stamps",
                )
            )
            h_menu.addAction(a_about)

        def create_wallet_panel(self):
            panel = QFrame()
            panel.setFrameShape(QFrame.Shape.Box)
            panel.setStyleSheet("QFrame { border: 1px solid #00CCCC; background-color: #1D242B; }")
            grid = QGridLayout(panel)
            grid.setContentsMargins(10, 8, 10, 8)

            grid.addWidget(QLabel("Active Address:"), 0, 0)
            self.address_label = QLabel(self.manager.wallet_address)
            self.address_label.setFont(QFont("Monospace", 10, QFont.Weight.Bold))
            self.address_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.address_label.setStyleSheet("color: #FFD700; border: none;")
            grid.addWidget(self.address_label, 0, 1)

            btn_copy = QPushButton("Copy")
            btn_copy.setMaximumWidth(64)
            btn_copy.clicked.connect(lambda: QApplication.clipboard().setText(self.manager.wallet_address))
            grid.addWidget(btn_copy, 0, 2)

            grid.addWidget(QLabel("Confirmed Balance:"), 1, 0)
            self.balance_label = QLabel("0.0000 %AIA%")
            self.balance_label.setFont(QFont("SansSerif", 16, QFont.Weight.Bold))
            self.balance_label.setStyleSheet("color: #00FF88; border: none;")
            grid.addWidget(self.balance_label, 1, 1, 1, 2)

            grid.addWidget(QLabel("Difficulty / Hashrate:"), 2, 0)
            self.difficulty_label = QLabel("1.0000 | 0 H/s")
            self.difficulty_label.setFont(QFont("Monospace", 10, QFont.Weight.Bold))
            self.difficulty_label.setStyleSheet("color: #FF6677; border: none;")
            grid.addWidget(self.difficulty_label, 2, 1, 1, 2)

            kpi = QHBoxLayout()
            self.block_label = QLabel("Block: #0")
            self.supply_label = QLabel("Supply: 0 %AIA%")
            self.peer_label = QLabel("Peers: 0")
            self.phase_label = QLabel("Status: Idle")
            for w in (self.block_label, self.supply_label, self.peer_label, self.phase_label):
                w.setStyleSheet("color: #FFD700; font-weight: bold; border: none;")
                kpi.addWidget(w)
            kpi.addStretch(1)
            grid.addLayout(kpi, 3, 0, 1, 3)

            self.qr_label = QLabel()
            self.qr_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.qr_label.setStyleSheet("border: 1px solid #355058; background: white; padding: 2px;")
            self.qr_label.setPixmap(render_qr_pixmap(self.manager.wallet_address, module_px=3, quiet=2))
            grid.addWidget(self.qr_label, 0, 3, 3, 1)

            btn_send = QPushButton("Send Token (TX)")
            btn_send.setStyleSheet(
                "background-color: #007799; color: white; font-weight: bold; padding: 5px 10px;"
            )
            btn_send.clicked.connect(lambda: self.send_token_popup())

            btn_qr = QPushButton("Scan / Paste QR")
            btn_qr.setStyleSheet(
                "background-color: #6E1E8C; color: white; font-weight: bold; padding: 5px 10px;"
            )
            btn_qr.clicked.connect(self.scan_qr_popup)

            actions = QHBoxLayout()
            actions.addWidget(btn_send)
            actions.addWidget(btn_qr)
            grid.addLayout(actions, 3, 3)

            self.main_layout.addWidget(panel)

        def create_api_panel(self):
            row = QHBoxLayout()
            self.api_key_input = QLineEdit()
            self.api_key_input.setPlaceholderText("Gemini API Key (optional — blank runs Local Heuristic)")
            self.api_key_input.setEchoMode(QLineEdit.EchoMode.Password)
            if self.manager.api_key:
                self.api_key_input.setText(self.manager.api_key)
            row.addWidget(self.api_key_input, 3)

            self.model_combo = QComboBox()
            self.model_combo.addItems(SUPPORTED_MODELS)
            row.addWidget(self.model_combo, 1)

            load_btn = QPushButton("Load Key")
            load_btn.clicked.connect(self.load_api_key)
            row.addWidget(load_btn)

            self.start_btn = QPushButton("START AI ALGORITHM")
            self.start_btn.setStyleSheet(
                "background-color: #D94826; color: white; font-weight: bold; padding: 6px 14px;"
            )
            self.start_btn.clicked.connect(self.toggle_algorithm)
            row.addWidget(self.start_btn)

            self.main_layout.addLayout(row)

        def create_tabs(self):
            self.tabs = QTabWidget()

            # Tab 1: Live Terminal + AI Rationale bar
            t_term = QWidget()
            tl = QVBoxLayout(t_term)
            self.rationale_label = QLabel(f"Latest AI Retarget: {self.manager.last_ai_rationale}")
            self.rationale_label.setFont(QFont("Monospace", 9))
            self.rationale_label.setStyleSheet("color: #00FF88; padding: 2px 4px;")
            tl.addWidget(self.rationale_label)
            tl.addWidget(self.log_terminal)
            brow = QHBoxLayout()
            clear_btn = QPushButton("Clear Terminal")
            clear_btn.clicked.connect(self.log_terminal.clear)
            save_btn = QPushButton("Export Log")
            save_btn.clicked.connect(self.save_log_popup)
            brow.addStretch(1)
            brow.addWidget(clear_btn)
            brow.addWidget(save_btn)
            tl.addLayout(brow)
            self.tabs.addTab(t_term, "Live Terminal")

            # Tab 2: Blockchain Explorer + SPV Verifier
            t_exp = QWidget()
            el = QVBoxLayout(t_exp)
            top_exp = QHBoxLayout()
            top_exp.addWidget(QLabel("Double-click any block to inspect header, Merkle root, TXs & .mccos stamp."))
            top_exp.addStretch(1)
            spv_btn = QPushButton("Verify TX SPV Proof")
            spv_btn.clicked.connect(self.verify_spv_popup)
            top_exp.addWidget(spv_btn)
            el.addLayout(top_exp)

            self.blocks_table = QTableWidget(0, 9)
            self.blocks_table.setAlternatingRowColors(True)
            self.blocks_table.setHorizontalHeaderLabels([
                "Height", "Block Hash", "Nonce", "Difficulty", "AI Mult", "Model", "TXs", "Reward %AIA%", "Miner"
            ])
            self.blocks_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
            self.blocks_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            self.blocks_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            self.blocks_table.cellDoubleClicked.connect(self.inspect_block_popup)
            el.addWidget(self.blocks_table)
            self.tabs.addTab(t_exp, "Blockchain Explorer")

            # Tab 3: Wallets & Mempool
            t_wal = QWidget()
            wl = QVBoxLayout(t_wal)
            wg = QGroupBox("Saved secp256k1 Wallets (SQLite)")
            wgl = QVBoxLayout(wg)
            self.wallets_table = QTableWidget(0, 5)
            self.wallets_table.setAlternatingRowColors(True)
            self.wallets_table.setHorizontalHeaderLabels(
                ["Active", "Label", "Base58Check Address", "Encrypted", "Balance (%AIA%)"]
            )
            self.wallets_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
            self.wallets_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            self.wallets_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            wgl.addWidget(self.wallets_table)

            wb = QHBoxLayout()
            for text, fn in [
                ("New Address", self.create_wallet_popup),
                ("Switch Selected", self.switch_selected_wallet),
                ("Export WIF", self.export_wif_popup),
                ("Import WIF", self.import_wif_popup),
            ]:
                b = QPushButton(text)
                b.clicked.connect(fn)
                wb.addWidget(b)
            wb.addStretch(1)
            wgl.addLayout(wb)
            wl.addWidget(wg)

            mg = QGroupBox("Pending Mempool Transactions")
            mgl = QVBoxLayout(mg)
            self.mempool_table = QTableWidget(0, 3)
            self.mempool_table.setHorizontalHeaderLabels(["TXID", "Fee (%AIA%)", "Received"])
            self.mempool_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
            self.mempool_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            mgl.addWidget(self.mempool_table)
            wl.addWidget(mg)
            self.tabs.addTab(t_wal, "Wallets & Mempool")

            # Tab 4: P2P Network, CPU Threads & Live QPainter Difficulty Chart
            t_net = QWidget()
            nl = QVBoxLayout(t_net)

            ctrl = QGroupBox("P2P Node Controls & Consensus Parameters")
            cl = QHBoxLayout(ctrl)
            self.peer_input = QLineEdit()
            self.peer_input.setPlaceholderText("Peer host:port (e.g. 127.0.0.1:18333)")
            c_btn = QPushButton("Connect Peer")
            c_btn.clicked.connect(self.connect_peer_action)
            cl.addWidget(self.peer_input, 2)
            cl.addWidget(c_btn)

            cl.addWidget(QLabel("Target (s):"))
            self.cycle_spin = QSpinBox()
            self.cycle_spin.setRange(1, 300)
            self.cycle_spin.setValue(self.manager.BLOCK_TIME_SECONDS)
            self.cycle_spin.valueChanged.connect(lambda v: setattr(self.manager, "BLOCK_TIME_SECONDS", v))
            cl.addWidget(self.cycle_spin)

            cl.addWidget(QLabel("Threads:"))
            self.threads_spin = QSpinBox()
            self.threads_spin.setRange(1, 4)
            self.threads_spin.setValue(self.manager.engine.miner_threads)
            self.threads_spin.valueChanged.connect(self.manager.engine.set_miner_threads)
            cl.addWidget(self.threads_spin)

            audit_btn = QPushButton("Verify Full Chain")
            audit_btn.clicked.connect(self.verify_chain_action)
            cl.addWidget(audit_btn)
            nl.addWidget(ctrl)

            self.net_info_label = QLabel(
                f"Listening: {self.manager.p2p.host}:{self.manager.p2p.port} | TX: 0 B | RX: 0 B"
            )
            self.net_info_label.setFont(QFont("Monospace", 9))
            nl.addWidget(self.net_info_label)

            self.peers_table = QTableWidget(0, 4)
            self.peers_table.setHorizontalHeaderLabels(["Endpoint", "Node ID", "Height", "Latency (ms)"])
            self.peers_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
            self.peers_table.setMaximumHeight(120)
            nl.addWidget(self.peers_table)

            self.diff_chart = DifficultyChartWidget()
            nl.addWidget(self.diff_chart, 2)

            self.ai_table = QTableWidget(0, 7)
            self.ai_table.setAlternatingRowColors(True)
            self.ai_table.setHorizontalHeaderLabels([
                "Height", "BTC Base", "AI Mult", "Final Diff", "Solve (s)", "Hashes", "Model / Rationale"
            ])
            self.ai_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
            nl.addWidget(self.ai_table, 2)
            self.tabs.addTab(t_net, "P2P & AI Telemetry")

            self.main_layout.addWidget(self.tabs, 1)

        # --- Thread-Safe Log Slot ---

        def thread_log_message(self, message: str, color: str):
            self.manager.log_message(message, color)

        # --- Smart Low-CPU Refresh ---

        def refresh_all_ui(self, force: bool = False):
            self.manager.refresh_state_from_db()
            stats = self.manager.db.get_chain_stats()
            mp_rows = self.manager.db.get_mempool_summary()
            peers = self.manager.p2p.get_peer_rows()

            # Always update cheap text HUD labels
            self.address_label.setText(self.manager.wallet_address)
            self.balance_label.setText(f"{self.manager.balance:.4f} %AIA%")
            self.block_label.setText(f"Block: #{self.manager.block_height}")
            self.supply_label.setText(f"Supply: {stats['total_supply_aia']:.2f} %AIA% ({stats['utxo_count']} UTXOs)")
            self.peer_label.setText(f"Peers: {len(peers)}")
            self.phase_label.setText(f"Status: {self.manager.engine.current_phase}")
            shown_hps = (
                self.manager.engine.current_hashrate_hps
                if self.manager.engine.current_hashrate_hps > 0
                else self.manager.engine.last_hashrate_hps
            )
            self.difficulty_label.setText(f"{self.manager.current_difficulty:.4f} | {shown_hps:,.0f} H/s")
            self.rationale_label.setText(f"Latest AI Retarget: {self.manager.last_ai_rationale}")
            self.net_info_label.setText(
                f"Listening: {self.manager.p2p.host}:{self.manager.p2p.port} | "
                f"TX: {self.manager.p2p.bytes_sent:,} B | RX: {self.manager.p2p.bytes_recv:,} B | "
                f"Chain Work: 2^{stats['work_bits']}"
            )

            # Refresh heavier tables & chart only when ledger state actually changed
            sig = (self.manager.block_height, self.manager.last_block_hash, len(mp_rows), self.manager.wallet_address)
            if force or sig != self._last_ui_sig:
                self._last_ui_sig = sig

                rows = self.manager.db.get_recent_blocks_summary(limit=60)
                self.blocks_table.setRowCount(len(rows))
                for r_idx, r in enumerate(rows):
                    vals = [
                        str(r["height"]),
                        r["block_hash"][:16] + "...",
                        f"{int(r['nonce']):,}",
                        f"{float(r['difficulty']):.4f}",
                        f"x{float(r['ai_difficulty_factor']):.3f}",
                        r["ai_model_id"],
                        str(r["tx_count"]),
                        f"{sats_to_aia(int(r['reward_sats'])):.4f}",
                        r["miner_address"][:14] + "...",
                    ]
                    for c_idx, v in enumerate(vals):
                        self.blocks_table.setItem(r_idx, c_idx, QTableWidgetItem(v))

                wallets = self.manager.db.list_wallets()
                self.wallets_table.setRowCount(len(wallets))
                for r_idx, w in enumerate(wallets):
                    vals = [
                        "YES" if w["is_active"] else "",
                        w["label"],
                        w["address"],
                        "Yes" if w["is_encrypted"] else "No",
                        f"{sats_to_aia(int(w['balance_sats'])):.6f}",
                    ]
                    for c_idx, v in enumerate(vals):
                        self.wallets_table.setItem(r_idx, c_idx, QTableWidgetItem(v))

                self.mempool_table.setRowCount(len(mp_rows))
                for r_idx, m in enumerate(mp_rows):
                    ts = datetime.fromtimestamp(int(m["received_at"])).strftime("%H:%M:%S")
                    self.mempool_table.setItem(r_idx, 0, QTableWidgetItem(m["txid"]))
                    self.mempool_table.setItem(r_idx, 1, QTableWidgetItem(f"{sats_to_aia(int(m['fee_sats'])):.6f}"))
                    self.mempool_table.setItem(r_idx, 2, QTableWidgetItem(ts))

                series = self.manager.db.get_difficulty_series(limit=50)
                self.diff_chart.set_series(series)

                tel = self.manager.db.get_ai_telemetry(limit=40)
                self.ai_table.setRowCount(len(tel))
                for r_idx, t in enumerate(tel):
                    vals = [
                        str(t["block_height"]),
                        f"{float(t['btc_difficulty']):.4f}",
                        f"x{float(t['ai_multiplier']):.4f}",
                        f"{float(t['final_difficulty']):.4f}",
                        f"{float(t['solve_time_sec']):.2f}",
                        f"{int(t['nonce_attempts']):,}",
                        f"{t['ai_model']} — {t['ai_summary'][:44]}",
                    ]
                    for c_idx, v in enumerate(vals):
                        self.ai_table.setItem(r_idx, c_idx, QTableWidgetItem(v))

            self.peers_table.setRowCount(len(peers))
            for r_idx, p in enumerate(peers):
                self.peers_table.setItem(r_idx, 0, QTableWidgetItem(p["endpoint"]))
                self.peers_table.setItem(r_idx, 1, QTableWidgetItem(p["node_id"]))
                self.peers_table.setItem(r_idx, 2, QTableWidgetItem(str(p["best_height"])))
                self.peers_table.setItem(r_idx, 3, QTableWidgetItem(f"{p['latency_ms']:.1f}"))

        # --- Actions ---

        def load_api_key(self):
            self.manager.set_api_key(self.api_key_input.text().strip(), model_id=self.model_combo.currentText())

        def toggle_algorithm(self):
            if not self.manager.is_running:
                self.load_api_key()
                self.engine_thread = AsyncEngineThread(self.manager)
                self.engine_thread.log_signal.connect(self.thread_log_message)
                self.engine_thread.start()
                self.manager.is_running = True
                self.start_btn.setText("STOP ALGORITHM")
                self.start_btn.setStyleSheet(
                    "background-color: #008040; color: white; font-weight: bold; padding: 6px 14px;"
                )
            else:
                if self.engine_thread:
                    self.engine_thread.stop()
                    self.engine_thread = None
                self.manager.is_running = False
                self.start_btn.setText("START AI ALGORITHM")
                self.start_btn.setStyleSheet(
                    "background-color: #D94826; color: white; font-weight: bold; padding: 6px 14px;"
                )

        def send_token_popup(self, prefill_address: str = ""):
            dlg = SendTxDialog(self.manager, prefill_address=prefill_address, parent=self)
            if dlg.exec() == QDialog.DialogCode.Accepted:
                to_addr, amount, fee, pw = dlg.values()
                ok, msg = self.manager.create_and_send_transaction(
                    to_addr, amount, fee, passphrase=pw or None
                )
                if ok:
                    QMessageBox.information(self, "TX Broadcasted", msg)
                else:
                    QMessageBox.warning(self, "TX Error", msg)
                self.refresh_all_ui(force=True)

        def scan_qr_popup(self):
            choice = QMessageBox.question(
                self,
                "Scan / Import QR Address",
                "Select 'Yes' to decode a QR image file (requires optional Pillow + pyzbar),\n"
                "or 'No' to paste a recipient address manually.",
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.No
                | QMessageBox.StandardButton.Cancel,
            )
            if choice == QMessageBox.StandardButton.Yes:
                path, _ = QFileDialog.getOpenFileName(
                    self, "Open QR Image", "", "Images (*.png *.jpg *.jpeg *.bmp)"
                )
                if not path:
                    return
                try:
                    from PIL import Image
                    from pyzbar.pyzbar import decode as qr_decode

                    decoded = qr_decode(Image.open(path))
                    if not decoded:
                        QMessageBox.warning(self, "QR Decode", "No QR code detected in that image.")
                        return
                    self.send_token_popup(prefill_address=decoded[0].data.decode("utf-8").strip())
                except ImportError:
                    QMessageBox.information(
                        self,
                        "Optional Dependency Missing",
                        "Install optional `Pillow` and `pyzbar` (plus `libzbar0`) to decode QR images.",
                    )
            elif choice == QMessageBox.StandardButton.No:
                addr, ok = QInputDialog.getText(self, "Paste Address", "Recipient Base58Check Address:")
                if ok and addr.strip():
                    self.send_token_popup(prefill_address=addr.strip())

        def create_wallet_popup(self):
            label, ok = QInputDialog.getText(self, "New secp256k1 Wallet", "Wallet label:")
            if not ok:
                return
            pw, ok_pw = QInputDialog.getText(
                self,
                "Optional Passphrase Encryption",
                "Passphrase for PKCS#8 encryption at rest (blank for dev/unencrypted):",
                QLineEdit.EchoMode.Password,
            )
            if not ok_pw:
                return
            addr = self.manager.create_new_wallet(label or "Wallet", passphrase=pw or None, set_active=True)
            self.qr_label.setPixmap(render_qr_pixmap(addr, module_px=3, quiet=2))
            self.refresh_all_ui(force=True)

        def export_wif_popup(self):
            pw, ok = QInputDialog.getText(
                self,
                "Export Private Key (WIF)",
                f"Enter passphrase for {self.manager.wallet_address[:16]}... (blank if unencrypted):",
                QLineEdit.EchoMode.Password,
            )
            if not ok:
                return
            success, res = self.manager.export_wallet_wif(self.manager.wallet_address, pw or None)
            if success:
                QMessageBox.warning(
                    self,
                    "SENSITIVE — WIF Private Key",
                    f"Keep this key secret! Anyone with it can spend this wallet's %AIA%:\n\n{res}",
                )
            else:
                QMessageBox.critical(self, "WIF Export Failed", res)

        def import_wif_popup(self):
            wif, ok = QInputDialog.getText(
                self, "Import Compressed WIF Key", "Paste PoAIA WIF private key:", QLineEdit.EchoMode.Password
            )
            if not ok or not wif.strip():
                return
            label, ok_l = QInputDialog.getText(self, "Wallet Label", "Label for imported wallet:")
            if not ok_l:
                return
            pw, ok_p = QInputDialog.getText(
                self, "Optional Passphrase", "Encrypt imported key in DB (or blank):", QLineEdit.EchoMode.Password
            )
            if not ok_p:
                return
            success, res = self.manager.import_wallet_from_wif(wif, label or "Imported WIF", pw or None)
            if success:
                self.qr_label.setPixmap(render_qr_pixmap(res, module_px=3, quiet=2))
                QMessageBox.information(self, "WIF Imported", f"Active address set to:\n{res}")
                self.refresh_all_ui(force=True)
            else:
                QMessageBox.critical(self, "WIF Import Failed", res)

        def switch_selected_wallet(self):
            row = self.wallets_table.currentRow()
            if row < 0:
                return
            addr = self.wallets_table.item(row, 2).text()
            if self.manager.switch_wallet(addr):
                self.qr_label.setPixmap(render_qr_pixmap(addr, module_px=3, quiet=2))
                self.refresh_all_ui(force=True)

        def inspect_block_popup(self, row: int, _col: int):
            height = int(self.blocks_table.item(row, 0).text())
            blk = self.manager.db.get_block_by_height(height)
            if not blk:
                return
            dlg = QDialog(self)
            dlg.setWindowTitle(f"Block #{height} Full Inspection")
            dlg.resize(760, 560)
            vl = QVBoxLayout(dlg)
            txt = QTextEdit()
            txt.setReadOnly(True)
            txt.setFont(QFont("Monospace", 9))
            pretty = json.dumps(json.loads(blk["raw_block_json"]), indent=2)
            txt.setPlainText(
                f".mccos Proof File: {self.manager.db.mccos_dir}/{blk['mccos_ref']}\n"
                f"Reward: {sats_to_aia(int(blk['reward_sats'])):.8f} %AIA% | "
                f"Fees: {sats_to_aia(int(blk['fees_sats'])):.8f} %AIA%\n"
                f"AI Source: {blk['ai_swirl_source']} | Model: {blk['ai_model_id']}\n"
                f"{'-' * 72}\n{pretty}"
            )
            vl.addWidget(txt)
            dlg.exec()

        def verify_spv_popup(self):
            txid, ok = QInputDialog.getText(self, "SPV Merkle Proof", "Enter confirmed Transaction ID (TXID):")
            if not ok or not txid.strip():
                return
            valid, report = self.manager.verify_tx_spv(txid)
            dlg = QDialog(self)
            dlg.setWindowTitle("SPV Merkle Proof Verification")
            dlg.resize(620, 380)
            vl = QVBoxLayout(dlg)
            txt = QTextEdit()
            txt.setReadOnly(True)
            txt.setFont(QFont("Monospace", 9))
            txt.setPlainText(report)
            vl.addWidget(txt)
            if not valid:
                dlg.setStyleSheet("QTextEdit { color: #FF5566; }")
            dlg.exec()

        def connect_peer_action(self):
            ep = self.peer_input.text().strip()
            if ":" not in ep:
                QMessageBox.warning(self, "Invalid Peer", "Use host:port format (e.g. 127.0.0.1:18333)")
                return
            if not (self.manager.active_loop and self.manager.active_loop.is_running()):
                self.manager.bootstrap_peers.append(ep)
                self.manager.log_message(f"Queued bootstrap peer {ep} (connects on START).", color="gold")
                return
            host, port_s = ep.rsplit(":", 1)
            try:
                port = int(port_s)
            except ValueError:
                QMessageBox.warning(self, "Invalid Port", "Port must be numeric.")
                return
            asyncio.run_coroutine_threadsafe(
                self.manager.p2p.connect_to_peer(host, port), self.manager.active_loop
            )

        def verify_chain_action(self):
            ok, msg, _count = self.manager.db.verify_entire_chain()
            if ok:
                self.manager.log_message(f"AUDIT PASSED: {msg}", color="teal")
                QMessageBox.information(self, "Chain Integrity Verified", msg)
            else:
                self.manager.log_message(f"AUDIT FAILED: {msg}", color="red")
                QMessageBox.critical(self, "Chain Integrity Failure", msg)

        def save_log_popup(self):
            default_name = f"PoAIA_Log_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
            file_name, file_filter = QFileDialog.getSaveFileName(
                self, "Save Log File", default_name, "JSON Files (*.json);;CSV Files (*.csv);;Text Log (*.log)"
            )
            if not file_name:
                return
            fl = file_filter.lower()
            if "json" in fl or file_name.lower().endswith(".json"):
                fmt = "json"
            elif "csv" in fl or file_name.lower().endswith(".csv"):
                fmt = "csv"
            else:
                fmt = "log"
            if not file_name.lower().endswith(f".{fmt}"):
                file_name += f".{fmt}"
            self.manager.save_log(file_name, fmt)

        def export_chain_popup(self):
            default_name = f"PoAIA_Chain_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
            file_name, _ = QFileDialog.getSaveFileName(
                self, "Export Blockchain JSON", default_name, "JSON Files (*.json)"
            )
            if file_name:
                self.manager.export_chain_json(file_name)

        def closeEvent(self, event):
            self.status_timer.stop()
            if self.manager.is_running:
                self.toggle_algorithm()
            self.manager.shutdown()
            super().closeEvent(event)

    app = QApplication(sys.argv)
    window = AIAlgoGUI(args)
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    sys.path.insert(0, ".")
    cli_args = _parse_args()
    if cli_args.headless:
        _run_headless(cli_args)
    else:
        _run_gui(cli_args)

