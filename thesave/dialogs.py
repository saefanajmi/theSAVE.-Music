"""Dialog: pengaturan studio (audio/EQ/folder), metadata lagu & album, konfirmasi hapus."""

from collections import Counter
from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtMultimedia import QMediaDevices
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDialog, QFileDialog, QFormLayout, QFrame, QGridLayout, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
    QSlider, QStackedWidget, QTabWidget, QTableWidget, QTableWidgetItem, QTextBrowser, QTextEdit, QVBoxLayout, QWidget
)

from .config import APP_NAME, EQ_BAND_LABELS, EQ_PRESETS, logger
from .i18n import tr
from .icons import make_icon
from .media_utils import create_placeholder_cover, get_rounded_cover, get_track_cover_bytes
from .release_notes import render_html
from .tags import extract_lyrics_for_track, read_extra_tags
from .theme import T
from .visualizers import VISUALIZER_STYLES, VisualizerWidget, normalize_style
from .widgets import ClickSlider, SpectrumBarWidget


class StudioSettingsDialog(QDialog):
    """
    Dialog Pengaturan Studio Terpadu:
      - Tab 0: Output Audio (DAC/Speaker), Crossfade (0-10 detik), & 10-Band Equalizer + FFT Spectrum.
      - Tab 1: Pengelola Folder Pantauan (Watched Folders) + Pindai Ulang Sekarang.
      - Tab 2: Visualisasi (gaya visualizer banner album), lengkap dengan pratinjau langsung.
    """
    output_device_changed = Signal(bytes)
    crossfade_changed = Signal(int)
    eq_changed = Signal(str, int, list)
    add_folder_requested = Signal()
    rescan_requested = Signal()
    auto_scan_changed = Signal(bool)
    close_to_tray_changed = Signal(bool)
    remove_folder_requested = Signal(str, bool)
    viz_style_changed = Signal(str)

    def __init__(
        self,
        lang: str,
        current_device_id: bytes,
        crossfade_sec: int,
        eq_preset: str,
        eq_preamp: int,
        eq_gains: list[int],
        watched_folders: list[str],
        parent=None,
        eq_available: bool = False,
        eq_note: str = "",
        auto_scan: bool = False,
        close_to_tray: bool = False,
        viz_style: str = "bars",
    ):
        super().__init__(parent)
        self._lang = lang
        self.setWindowTitle(tr(lang, "settings_win_title", app=APP_NAME))
        self.setModal(True)
        self.resize(660, 650)
        self.setMinimumSize(580, 580)

        self._eq_preset = eq_preset
        self._eq_preamp = max(-12, min(12, int(eq_preamp)))
        self._eq_gains = list(eq_gains)
        self._devices = list(QMediaDevices.audioOutputs())

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(14)

        lbl_head = QLabel(tr(lang, "settings_head"))
        lbl_head.setObjectName("DialogTitle")
        lbl_sub = QLabel(tr(lang, "settings_sub"))
        lbl_sub.setObjectName("DialogSub")
        lbl_sub.setWordWrap(True)
        root.addWidget(lbl_head)
        root.addWidget(lbl_sub)

        # Tab switcher
        tab_bar = QHBoxLayout()
        tab_bar.setSpacing(8)
        self.btn_tab_audio = QPushButton(tr(lang, "tab_audio_dsp").replace("&", "&&"))
        self.btn_tab_folders = QPushButton(tr(lang, "tab_watched_folders"))
        self.btn_tab_visual = QPushButton(tr(lang, "tab_visual"))
        for idx, btn in enumerate((self.btn_tab_audio, self.btn_tab_folders, self.btn_tab_visual)):
            btn.setObjectName("SettingsTabBtn")
            btn.setCheckable(True)
            btn.setFixedHeight(34)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFocusPolicy(Qt.NoFocus)
            btn.clicked.connect(lambda _=False, i=idx: self._switch_tab(i))
        self.btn_tab_audio.setChecked(True)
        tab_bar.addWidget(self.btn_tab_audio)
        tab_bar.addWidget(self.btn_tab_folders)
        tab_bar.addWidget(self.btn_tab_visual)
        tab_bar.addStretch()
        root.addLayout(tab_bar)

        self.stack = QStackedWidget()

        # ---------------- TAB 0: AUDIO & EQUALIZER ----------------
        audio_page = QWidget()
        ap_layout = QVBoxLayout(audio_page)
        ap_layout.setContentsMargins(0, 6, 0, 0)
        ap_layout.setSpacing(14)

        # Output Device Selector
        dev_box = QFrame()
        dev_box.setObjectName("SettingsCard")
        dev_v = QVBoxLayout(dev_box)
        dev_v.setContentsMargins(14, 12, 14, 12)
        dev_v.setSpacing(8)

        lbl_dev = QLabel(tr(lang, "lbl_output_device"))
        lbl_dev.setObjectName("DialogSection")
        dev_v.addWidget(lbl_dev)

        self.device_list = QListWidget()
        self.device_list.setObjectName("DeviceList")
        self.device_list.setFixedHeight(84)
        self.device_list.setFocusPolicy(Qt.NoFocus)

        default_item = QListWidgetItem(f"🔊  {tr(lang, 'default_system_device')}")
        default_item.setData(Qt.UserRole, b"")
        self.device_list.addItem(default_item)
        selected_item = default_item

        for dev in self._devices:
            dev_id = bytes(dev.id())
            desc = dev.description()
            item = QListWidgetItem(f"🎧  {desc}")
            item.setData(Qt.UserRole, dev_id)
            self.device_list.addItem(item)
            if current_device_id and dev_id == current_device_id:
                selected_item = item

        self.device_list.setCurrentItem(selected_item)
        self.device_list.currentItemChanged.connect(self._on_device_selected)
        dev_v.addWidget(self.device_list)

        # Crossfade slider
        cf_row = QHBoxLayout()
        cf_row.setSpacing(12)
        lbl_cf = QLabel(tr(lang, "lbl_crossfade"))
        lbl_cf.setObjectName("FieldLabel")
        self.slider_cf = ClickSlider(Qt.Horizontal)
        self.slider_cf.setRange(0, 10)
        self.slider_cf.setValue(crossfade_sec)
        self.slider_cf.setFixedHeight(18)
        self.lbl_cf_val = QLabel(self._format_cf(crossfade_sec))
        self.lbl_cf_val.setObjectName("AccentValue")
        self.lbl_cf_val.setFixedWidth(105)
        self.lbl_cf_val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.slider_cf.valueChanged.connect(self._on_cf_changed)
        cf_row.addWidget(lbl_cf)
        cf_row.addWidget(self.slider_cf, 1)
        cf_row.addWidget(self.lbl_cf_val)
        dev_v.addLayout(cf_row)
        ap_layout.addWidget(dev_box)

        # 10-Band EQ Box
        eq_box = QFrame()
        eq_box.setObjectName("SettingsCard")
        eq_v = QVBoxLayout(eq_box)
        eq_v.setContentsMargins(14, 12, 14, 12)
        eq_v.setSpacing(10)

        eq_top = QHBoxLayout()
        lbl_eq = QLabel(tr(lang, "lbl_eq_section"))
        lbl_eq.setObjectName("DialogSection")
        eq_top.addWidget(lbl_eq)
        eq_top.addStretch()

        btn_reset_eq = QPushButton(tr(lang, "btn_reset_eq"))
        btn_reset_eq.setObjectName("DialogBtnSecondary")
        btn_reset_eq.setFixedSize(94, 28)
        btn_reset_eq.setCursor(Qt.PointingHandCursor)
        btn_reset_eq.clicked.connect(lambda: self._apply_preset("Flat"))
        eq_top.addWidget(btn_reset_eq)
        eq_v.addLayout(eq_top)

        self.lbl_eq_note = QLabel(eq_note or tr(lang, "eq_inactive_note"))
        self.lbl_eq_note.setObjectName("EqNote")
        self.lbl_eq_note.setWordWrap(True)
        self.lbl_eq_note.setMinimumHeight(40)
        eq_v.addWidget(self.lbl_eq_note)

        # Preset pills row
        preset_row = QHBoxLayout()
        preset_row.setSpacing(6)
        self._preset_btns: dict[str, QPushButton] = {}
        for p_name in EQ_PRESETS.keys():
            pb = QPushButton(p_name)
            pb.setObjectName("PresetPill")
            pb.setCheckable(True)
            pb.setChecked(p_name == eq_preset)
            pb.setFixedHeight(26)
            pb.setCursor(Qt.PointingHandCursor)
            pb.setFocusPolicy(Qt.NoFocus)
            pb.clicked.connect(lambda _=False, n=p_name: self._apply_preset(n))
            preset_row.addWidget(pb)
            self._preset_btns[p_name] = pb
        preset_row.addStretch()
        eq_v.addLayout(preset_row)

        # Real-time spectrum meter
        self.spectrum_bar = SpectrumBarWidget()
        eq_v.addWidget(self.spectrum_bar)

        # 10-band vertical sliders
        bands_row = QHBoxLayout()
        bands_row.setSpacing(6)
        self._band_sliders: list[QSlider] = []
        self._band_val_labels: list[QLabel] = []

        for idx, freq_lbl in enumerate(EQ_BAND_LABELS):
            col = QVBoxLayout()
            col.setSpacing(3)
            col.setAlignment(Qt.AlignHCenter)

            val_lbl = QLabel(f"{self._eq_gains[idx]:+d}")
            val_lbl.setObjectName("EqValue")
            val_lbl.setAlignment(Qt.AlignCenter)
            val_lbl.setFixedWidth(36)

            sl = QSlider(Qt.Vertical)
            sl.setRange(-12, 12)
            sl.setValue(self._eq_gains[idx])
            sl.setFixedHeight(92)
            sl.setCursor(Qt.PointingHandCursor)
            sl.valueChanged.connect(lambda v, i=idx: self._on_band_moved(i, v))

            f_lbl = QLabel(freq_lbl)
            f_lbl.setObjectName("EqFreq")
            f_lbl.setAlignment(Qt.AlignCenter)

            col.addWidget(val_lbl)
            col.addWidget(sl, 0, Qt.AlignHCenter)
            col.addWidget(f_lbl)
            bands_row.addLayout(col)
            self._band_sliders.append(sl)
            self._band_val_labels.append(val_lbl)

        eq_v.addLayout(bands_row)

        # Preamp: penguat/peredam keseluruhan (mis. -2 dB pada preset bass agar tidak pecah)
        preamp_row = QHBoxLayout()
        preamp_row.setSpacing(8)
        lbl_preamp = QLabel(tr(lang, "eq_preamp_label"))
        lbl_preamp.setObjectName("EqFreq")
        self.slider_preamp = QSlider(Qt.Horizontal)
        self.slider_preamp.setRange(-12, 12)
        self.slider_preamp.setValue(self._eq_preamp)
        self.slider_preamp.setCursor(Qt.PointingHandCursor)
        self.lbl_preamp_val = QLabel(f"{self._eq_preamp:+d} dB")
        self.lbl_preamp_val.setObjectName("EqValue")
        self.lbl_preamp_val.setFixedWidth(56)
        self.slider_preamp.valueChanged.connect(self._on_preamp_moved)
        preamp_row.addWidget(lbl_preamp)
        preamp_row.addWidget(self.slider_preamp, 1)
        preamp_row.addWidget(self.lbl_preamp_val)
        eq_v.addLayout(preamp_row)
        ap_layout.addWidget(eq_box)
        self.stack.addWidget(audio_page)

        # ---------------- TAB 1: WATCHED FOLDERS ----------------
        folder_page = QWidget()
        fp_layout = QVBoxLayout(folder_page)
        fp_layout.setContentsMargins(0, 6, 0, 0)
        fp_layout.setSpacing(12)

        lbl_f_desc = QLabel(tr(lang, "lbl_watched_desc"))
        lbl_f_desc.setObjectName("DialogSub")
        lbl_f_desc.setWordWrap(True)
        fp_layout.addWidget(lbl_f_desc)

        self.folders_list = QListWidget()
        self.folders_list.setObjectName("FolderManagerList")
        self.folders_list.setFocusPolicy(Qt.NoFocus)
        fp_layout.addWidget(self.folders_list, 1)

        self.chk_remove_tracks = QCheckBox(tr(lang, "chk_remove_folder_tracks"))
        self.chk_remove_tracks.setChecked(True)
        fp_layout.addWidget(self.chk_remove_tracks)

        f_btn_row = QHBoxLayout()
        f_btn_row.setSpacing(10)

        btn_add_f = QPushButton(tr(lang, "add_folder_btn"))
        btn_add_f.setObjectName("DialogBtnPrimary")
        btn_add_f.setFixedHeight(36)
        btn_add_f.setCursor(Qt.PointingHandCursor)
        btn_add_f.clicked.connect(self._on_add_folder)

        btn_rescan = QPushButton(tr(lang, "btn_rescan_all"))
        btn_rescan.setObjectName("DialogBtnSecondary")
        btn_rescan.setFixedHeight(36)
        btn_rescan.setCursor(Qt.PointingHandCursor)
        btn_rescan.clicked.connect(self.rescan_requested.emit)

        self.btn_rem_f = QPushButton(tr(lang, "btn_remove_folder"))
        self.btn_rem_f.setObjectName("DialogBtnSecondary")
        self.btn_rem_f.setFixedHeight(36)
        self.btn_rem_f.setCursor(Qt.PointingHandCursor)
        self.btn_rem_f.clicked.connect(self._on_remove_folder)

        f_btn_row.addWidget(btn_add_f)
        f_btn_row.addWidget(btn_rescan)
        f_btn_row.addStretch()
        f_btn_row.addWidget(self.btn_rem_f)
        fp_layout.addLayout(f_btn_row)

        self.chk_auto_scan = QCheckBox(tr(lang, "chk_auto_scan"))
        self.chk_auto_scan.setChecked(bool(auto_scan))
        self.chk_auto_scan.setCursor(Qt.PointingHandCursor)
        self.chk_auto_scan.toggled.connect(self.auto_scan_changed.emit)
        lbl_auto_hint = QLabel(tr(lang, "hint_auto_scan"))
        lbl_auto_hint.setObjectName("DialogSub")
        lbl_auto_hint.setWordWrap(True)
        fp_layout.addWidget(self.chk_auto_scan)
        fp_layout.addWidget(lbl_auto_hint)

        self.chk_close_to_tray = QCheckBox(tr(lang, "chk_close_to_tray"))
        self.chk_close_to_tray.setChecked(bool(close_to_tray))
        self.chk_close_to_tray.setCursor(Qt.PointingHandCursor)
        self.chk_close_to_tray.toggled.connect(self.close_to_tray_changed.emit)
        lbl_tray_hint = QLabel(tr(lang, "hint_close_to_tray"))
        lbl_tray_hint.setObjectName("DialogSub")
        lbl_tray_hint.setWordWrap(True)
        fp_layout.addWidget(self.chk_close_to_tray)
        fp_layout.addWidget(lbl_tray_hint)

        self.refresh_folders_list(watched_folders)
        self.stack.addWidget(folder_page)

        # ---------------- TAB 2: VISUALISASI ----------------
        viz_page = QWidget()
        vp_layout = QVBoxLayout(viz_page)
        vp_layout.setContentsMargins(0, 6, 0, 0)
        vp_layout.setSpacing(12)

        viz_box = QFrame()
        viz_box.setObjectName("SettingsCard")
        viz_v = QVBoxLayout(viz_box)
        viz_v.setContentsMargins(14, 12, 14, 12)
        viz_v.setSpacing(10)
        lbl_viz = QLabel(tr(lang, "lbl_viz_style"))
        lbl_viz.setObjectName("DialogSection")
        viz_v.addWidget(lbl_viz)

        self._viz_style = normalize_style(viz_style)
        self.viz_preview = VisualizerWidget(style=self._viz_style, preview=True)
        self.viz_preview.setFixedHeight(170)
        viz_v.addWidget(self.viz_preview)

        grid = QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(6)
        self._viz_btns: dict[str, QPushButton] = {}
        for i, style_id in enumerate(VISUALIZER_STYLES):
            pb = QPushButton(tr(lang, f"viz_{style_id}"))
            pb.setObjectName("PresetPill")
            pb.setCheckable(True)
            pb.setChecked(style_id == self._viz_style)
            pb.setFixedHeight(28)
            pb.setCursor(Qt.PointingHandCursor)
            pb.setFocusPolicy(Qt.NoFocus)
            pb.clicked.connect(lambda _=False, s=style_id: self._on_viz_style(s))
            grid.addWidget(pb, i // 4, i % 4)
            self._viz_btns[style_id] = pb
        viz_v.addLayout(grid)
        lbl_viz_hint = QLabel(tr(lang, "hint_viz_style"))
        lbl_viz_hint.setObjectName("DialogSub")
        lbl_viz_hint.setWordWrap(True)
        viz_v.addWidget(lbl_viz_hint)
        vp_layout.addWidget(viz_box)

        vp_layout.addStretch()
        self.stack.addWidget(viz_page)

        root.addWidget(self.stack, 1)

        bottom_row = QHBoxLayout()
        bottom_row.addStretch()
        btn_close = QPushButton(tr(lang, "btn_close"))
        btn_close.setObjectName("DialogBtnPrimary")
        btn_close.setFixedSize(110, 36)
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.clicked.connect(self.accept)
        bottom_row.addWidget(btn_close)
        root.addLayout(bottom_row)

        self._btn_reset_eq = btn_reset_eq
        self.set_eq_available(eq_available, eq_note)

        self._apply_style()

    def set_eq_available(self, available: bool, note: str = ""):
        """Mengaktifkan/menonaktifkan kontrol EQ sesuai status mesin DSP, dan menampilkan catatannya."""
        for ctl in [self._btn_reset_eq, self.slider_preamp, *self._preset_btns.values(), *self._band_sliders]:
            ctl.setEnabled(bool(available))
        if note:
            self.lbl_eq_note.setText(note)

    def _switch_tab(self, idx: int):
        self.btn_tab_audio.setChecked(idx == 0)
        self.btn_tab_folders.setChecked(idx == 1)
        self.btn_tab_visual.setChecked(idx == 2)
        self.stack.setCurrentIndex(idx)
        self.viz_preview.set_playing(idx == 2)      # pratinjau hanya beranimasi saat tabnya terlihat

    def _on_viz_style(self, style_id: str):
        self._viz_style = normalize_style(style_id)
        for sid, btn in self._viz_btns.items():
            btn.setChecked(sid == self._viz_style)
        self.viz_preview.set_style(self._viz_style)
        self.viz_style_changed.emit(self._viz_style)

    def _format_cf(self, sec: int) -> str:
        return tr(self._lang, "crossfade_off") if sec <= 0 else tr(self._lang, "crossfade_sec", sec=sec)

    def _on_device_selected(self, current, _previous):
        if current is not None:
            dev_id = current.data(Qt.UserRole) or b""
            self.output_device_changed.emit(dev_id)

    def _on_cf_changed(self, val: int):
        self.lbl_cf_val.setText(self._format_cf(val))
        self.crossfade_changed.emit(val)

    def _apply_preset(self, preset_name: str):
        if preset_name not in EQ_PRESETS:
            return
        preamp, gains = EQ_PRESETS[preset_name]
        self._eq_preset = preset_name
        self._eq_preamp = preamp
        self._eq_gains = list(gains)
        for name, btn in self._preset_btns.items():
            btn.setChecked(name == preset_name)
        for i, val in enumerate(self._eq_gains):
            self._band_sliders[i].blockSignals(True)
            self._band_sliders[i].setValue(val)
            self._band_sliders[i].blockSignals(False)
            self._band_val_labels[i].setText(f"{val:+d}")
        self.slider_preamp.blockSignals(True)
        self.slider_preamp.setValue(self._eq_preamp)
        self.slider_preamp.blockSignals(False)
        self.lbl_preamp_val.setText(f"{self._eq_preamp:+d} dB")
        self.eq_changed.emit(self._eq_preset, self._eq_preamp, list(self._eq_gains))

    def _on_preamp_moved(self, val: int):
        self._eq_preamp = val
        self.lbl_preamp_val.setText(f"{val:+d} dB")
        self._eq_preset = "Custom"
        for btn in self._preset_btns.values():
            btn.setChecked(False)
        self.eq_changed.emit(self._eq_preset, self._eq_preamp, list(self._eq_gains))

    def _on_band_moved(self, idx: int, val: int):
        self._eq_gains[idx] = val
        self._band_val_labels[idx].setText(f"{val:+d}")
        self._eq_preset = "Custom"
        for btn in self._preset_btns.values():
            btn.setChecked(False)
        self.eq_changed.emit(self._eq_preset, self._eq_preamp, list(self._eq_gains))

    def refresh_folders_list(self, folders: list[str]):
        self.folders_list.clear()
        if not folders:
            item = QListWidgetItem(tr(self._lang, "no_watched_folders"))
            item.setFlags(Qt.NoItemFlags)
            self.folders_list.addItem(item)
            self.btn_rem_f.setEnabled(False)
            return
        self.btn_rem_f.setEnabled(True)
        for f in folders:
            item = QListWidgetItem(make_icon("folder", 15, T.ACCENT_TEXT), f"  {f}")
            item.setData(Qt.UserRole, f)
            item.setSizeHint(QSize(0, 38))
            self.folders_list.addItem(item)
        self.folders_list.setCurrentRow(0)

    def _on_add_folder(self):
        self.add_folder_requested.emit()

    def _on_remove_folder(self):
        item = self.folders_list.currentItem()
        if not item:
            return
        folder_path = item.data(Qt.UserRole)
        if folder_path:
            self.remove_folder_requested.emit(folder_path, self.chk_remove_tracks.isChecked())

    def _apply_style(self):
        self.setStyleSheet(f"""
            QDialog {{ background-color: {T.SURFACE}; color: {T.TEXT}; font-family: {T.FONT}; }}
            #DialogTitle {{ font-size: 20px; font-weight: 800; color: #ffffff; }}
            #DialogSub {{ font-size: 12px; color: {T.TEXT_2}; }}
            #DialogSection {{ font-size: 12px; font-weight: 700; color: #ffffff; }}
            #FieldLabel {{ font-size: 12px; font-weight: 600; color: {T.TEXT_2}; }}
            #AccentValue {{ font-size: 12px; font-weight: 700; color: {T.ACCENT_TEXT}; }}
            #EqValue {{ font-size: 11px; font-weight: 700; color: {T.TEXT_2}; }}
            #EqFreq {{ font-size: 10px; font-weight: 600; color: {T.TEXT_3}; }}
            #EqNote {{ font-size: 11px; color: {T.TEXT_2}; padding: 2px 0 6px 0; }}
            QSlider::handle:vertical:disabled {{ background: #555566; }}
            QSlider::add-page:vertical:disabled {{ background: #3a3a46; }}
            #SettingsCard {{
                background-color: {T.SURFACE_2}; border: 1px solid {T.BORDER}; border-radius: 12px;
            }}
            #SettingsTabBtn {{
                background-color: {T.BG}; color: {T.TEXT_2}; border: 1px solid {T.BORDER};
                border-radius: 9px; padding: 0 16px; font-size: 12px; font-weight: 700;
            }}
            #SettingsTabBtn:checked {{
                background-color: rgba(250, 36, 60, 38); color: #ffffff; border-color: {T.ACCENT};
            }}
            #PresetPill {{
                background-color: {T.BG}; color: {T.TEXT_2}; border: 1px solid {T.BORDER};
                border-radius: 13px; padding: 0 10px; font-size: 11px; font-weight: 600;
            }}
            #PresetPill:hover {{ border-color: {T.BORDER_HI}; color: #ffffff; }}
            #PresetPill:checked {{
                background-color: {T.ACCENT}; color: #ffffff; border-color: {T.ACCENT};
            }}
            QListWidget#DeviceList, QListWidget#FolderManagerList {{
                background-color: {T.BG}; border: 1px solid {T.BORDER};
                border-radius: 9px; padding: 4px; color: {T.TEXT}; font-size: 12px; outline: none;
            }}
            QListWidget#DeviceList::item, QListWidget#FolderManagerList::item {{
                padding: 6px 10px; border-radius: 6px;
            }}
            QListWidget#DeviceList::item:selected, QListWidget#FolderManagerList::item:selected {{
                background-color: rgba(250, 36, 60, 42); color: #ffffff; font-weight: 600;
            }}
            QCheckBox {{ color: {T.TEXT_2}; font-size: 12px; spacing: 8px; }}
            QCheckBox::indicator {{
                width: 16px; height: 16px; border-radius: 4px;
                border: 1px solid {T.BORDER_HI}; background-color: {T.BG};
            }}
            QCheckBox::indicator:checked {{ background-color: {T.ACCENT}; border-color: {T.ACCENT}; }}
            QSlider::groove:vertical {{ width: 4px; background: #2c2c36; border-radius: 2px; }}
            QSlider::add-page:vertical {{ background: {T.ACCENT}; border-radius: 2px; }}
            QSlider::handle:vertical {{
                background: #ffffff; width: 12px; height: 12px; margin: 0 -4px; border-radius: 6px;
            }}
            #DialogBtnPrimary {{
                background-color: {T.ACCENT}; color: #ffffff; border: none;
                border-radius: 9px; padding: 0 16px; font-size: 12px; font-weight: 700;
            }}
            #DialogBtnPrimary:hover {{ background-color: {T.ACCENT_HI}; }}
            #DialogBtnSecondary {{
                background-color: {T.SURFACE_2}; color: {T.TEXT}; border: 1px solid {T.BORDER_HI};
                border-radius: 9px; padding: 0 14px; font-size: 12px; font-weight: 600;
            }}
            #DialogBtnSecondary:hover {{ background-color: #262630; }}
        """)


TAB_STYLE = f"""
    QTabWidget::pane {{ border: none; }}
    QTabBar::tab {{ background: {T.SURFACE_2}; color: {T.TEXT_2}; padding: 7px 22px; border: 1px solid {T.BORDER}; }}
    QTabBar::tab:selected {{ background: {T.ACCENT}; color: #ffffff; }}
    QCheckBox {{ color: {T.TEXT_2}; font-size: 12px; }}
"""


def _number_row(first: QLineEdit, second: QLineEdit, sep: str) -> QHBoxLayout:
    row = QHBoxLayout()
    for w in (first, second):
        w.setFixedSize(70, 34)
        w.setMaxLength(5)
    row.addWidget(first)
    row.addWidget(QLabel(sep))
    row.addWidget(second)
    row.addStretch()
    return row


class TrackMetadataDialog(QDialog):
    """Dialog untuk mengedit metadata satu lagu satuan (Judul, Artis, Album, Genre, Tahun, No Trek, Lirik)."""

    def __init__(self, track: dict, parent=None, lang: str = "id"):
        super().__init__(parent)
        self._lang = lang
        self.setWindowTitle(tr(lang, "dlg_edit_track_win", title=track["title"]))
        self.setModal(True)
        self.resize(540, 660)
        self.track = track

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 20)
        root.setSpacing(14)

        lbl_head = QLabel(tr(lang, "dlg_edit_track_head"))
        lbl_head.setObjectName("DialogTitle")
        lbl_sub = QLabel(Path(track["path"]).name)
        lbl_sub.setObjectName("DialogSub")
        root.addWidget(lbl_head)
        root.addWidget(lbl_sub)

        tabs = QTabWidget()
        page = QWidget()
        form = QFormLayout(page)
        form.setSpacing(8)
        self._extra = read_extra_tags(track["path"])
        self.inp_album_artist = QLineEdit(track.get("album_artist", ""))
        self.inp_extra = {k: QLineEdit(self._extra[k]) for k in
                          ("composer", "grouping", "comment", "bpm", "disc_no", "disc_total", "track_total")}

        self.inp_title = QLineEdit(track["title"])
        self.inp_artist = QLineEdit(track["artist"])
        self.inp_album = QLineEdit(track["album"])
        self.inp_genre = QLineEdit("" if track["genre"] == "Unknown Genre" else track["genre"])
        self.inp_year = QLineEdit(track.get("year", ""))
        self.inp_year.setMaxLength(4)
        self.inp_track_no = QLineEdit("" if track["track_no"] == 999 else str(track["track_no"]))

        for w in (self.inp_title, self.inp_artist, self.inp_album, self.inp_genre, self.inp_year,
                  self.inp_album_artist, *self.inp_extra.values()):
            w.setFixedHeight(34)

        form.addRow(self._lbl(tr(lang, "dlg_field_title")), self.inp_title)
        form.addRow(self._lbl(tr(lang, "dlg_field_artist")), self.inp_artist)
        form.addRow(self._lbl(tr(lang, "dlg_field_album")), self.inp_album)
        form.addRow(self._lbl(tr(lang, "dlg_field_album_artist")), self.inp_album_artist)
        form.addRow(self._lbl(tr(lang, "dlg_field_composer")), self.inp_extra["composer"])
        form.addRow(self._lbl(tr(lang, "dlg_field_grouping")), self.inp_extra["grouping"])
        form.addRow(self._lbl(tr(lang, "dlg_field_genre")), self.inp_genre)

        form.addRow(self._lbl(tr(lang, "dlg_field_year")), self.inp_year)
        form.addRow(self._lbl(tr(lang, "dlg_field_track_no")),
                    _number_row(self.inp_track_no, self.inp_extra["track_total"], "/"))
        form.addRow(self._lbl(tr(lang, "dlg_field_disc")),
                    _number_row(self.inp_extra["disc_no"], self.inp_extra["disc_total"], "/"))
        self.chk_compilation = QCheckBox(tr(lang, "dlg_compilation"))
        self.chk_compilation.setChecked(self._extra["compilation"])
        form.addRow("", self.chk_compilation)
        form.addRow(self._lbl("BPM"), self.inp_extra["bpm"])
        form.addRow(self._lbl(tr(lang, "dlg_field_comment")), self.inp_extra["comment"])
        tabs.addTab(page, tr(lang, "dlg_tab_details"))

        self.txt_lyrics = QTextEdit()
        self.txt_lyrics.setPlaceholderText(tr(lang, "dlg_lyrics_placeholder"))
        self.txt_lyrics.setPlainText(extract_lyrics_for_track(track["path"]))
        tabs.addTab(self.txt_lyrics, tr(lang, "dlg_tab_lyrics"))
        root.addWidget(tabs, 1)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addStretch()
        btn_cancel = QPushButton(tr(lang, "btn_cancel"))
        btn_cancel.setObjectName("DialogBtnSecondary")
        btn_cancel.setFixedSize(96, 36)
        btn_cancel.clicked.connect(self.reject)

        btn_save = QPushButton(tr(lang, "btn_save"))
        btn_save.setObjectName("DialogBtnPrimary")
        btn_save.setFixedSize(120, 36)
        btn_save.clicked.connect(self.accept)

        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_save)
        root.addLayout(btn_row)

        self.setStyleSheet(TAB_STYLE + f"""
            QDialog {{ background-color: {T.SURFACE}; color: {T.TEXT}; font-family: {T.FONT}; }}
            #DialogTitle {{ font-size: 19px; font-weight: 800; color: #ffffff; }}
            #DialogSub {{ font-size: 12px; color: {T.TEXT_3}; }}
            #DialogSection {{ font-size: 12px; font-weight: 700; color: {T.TEXT_2}; }}
            #FieldLabel {{ font-size: 12px; font-weight: 600; color: {T.TEXT_2}; }}
            QLineEdit, QTextEdit {{
                background-color: {T.BG}; border: 1px solid {T.BORDER};
                border-radius: 9px; padding: 6px 10px; font-size: 13px; color: {T.TEXT};
            }}
            QLineEdit:focus, QTextEdit:focus {{ border: 1px solid {T.ACCENT}; background-color: {T.SURFACE_2}; }}
            #DialogBtnPrimary {{
                background-color: {T.ACCENT}; color: #ffffff; border: none;
                border-radius: 9px; font-size: 13px; font-weight: 700;
            }}
            #DialogBtnPrimary:hover {{ background-color: {T.ACCENT_HI}; }}
            #DialogBtnSecondary {{
                background-color: {T.SURFACE_2}; color: {T.TEXT}; border: 1px solid {T.BORDER_HI};
                border-radius: 9px; font-size: 12px; font-weight: 600;
            }}
            #DialogBtnSecondary:hover {{ background-color: #262630; }}
        """)

    @staticmethod
    def _lbl(txt: str) -> QLabel:
        l = QLabel(txt)
        l.setObjectName("FieldLabel")
        return l

    def _changed_extra(self) -> dict:
        now = {k: w.text().strip() for k, w in self.inp_extra.items()}
        now["compilation"] = self.chk_compilation.isChecked()
        return {k: v for k, v in now.items() if v != self._extra[k]}

    def get_values(self) -> dict:
        no_str = self.inp_track_no.text().strip()
        yr_str = self.inp_year.text().strip()
        return {
            "title": self.inp_title.text().strip() or self.track["title"],
            "artist": self.inp_artist.text().strip() or "Unknown Artist",
            "album": self.inp_album.text().strip() or "Unknown Album",
            "genre": self.inp_genre.text().strip() or "Unknown Genre",
            "year": yr_str if (yr_str.isdigit() and len(yr_str) == 4) else "",
            "track_no": int(no_str) if no_str.isdigit() else 999,
            "album_artist": self.inp_album_artist.text().strip(),
            "extra": self._changed_extra(),
            "lyrics": self.txt_lyrics.toPlainText(),
        }


class AlbumMetadataDialog(QDialog):
    """Dialog modern untuk mengedit metadata album & daftar lagu di dalamnya."""

    def __init__(self, album_name: str, tracks: list[dict], parent=None, lang: str = "id"):
        super().__init__(parent)
        self._lang = lang
        self.setWindowTitle(tr(lang, "dlg_edit_album_win", album=album_name))
        self.setModal(True)
        self.resize(700, 760)
        self.setMinimumSize(560, 520)

        self.tracks = tracks
        cover_track = next((t for t in tracks if get_track_cover_bytes(t)), None)
        self._cover_bytes: bytes | None = get_track_cover_bytes(cover_track) if cover_track else None
        self._cover_changed = False

        self._setup_ui(album_name)
        self._apply_style()

    def _setup_ui(self, album_name: str):
        lang = self._lang
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 20)
        root.setSpacing(16)

        lbl_head = QLabel(tr(lang, "dlg_edit_album_head"))
        lbl_head.setObjectName("DialogTitle")
        lbl_sub = QLabel(tr(lang, "dlg_edit_album_sub"))
        lbl_sub.setObjectName("DialogSub")
        lbl_sub.setWordWrap(True)
        root.addWidget(lbl_head)
        root.addWidget(lbl_sub)

        top_row = QHBoxLayout()
        top_row.setSpacing(20)

        cover_col = QVBoxLayout()
        cover_col.setSpacing(8)
        self.lbl_cover_preview = QLabel()
        self.lbl_cover_preview.setFixedSize(148, 148)
        self.lbl_cover_preview.setAlignment(Qt.AlignCenter)
        self.lbl_cover_preview.setPixmap(get_rounded_cover(self._cover_bytes, 148, radius=12))
        cover_col.addWidget(self.lbl_cover_preview)

        self.btn_change_cover = QPushButton(tr(lang, "btn_change_cover"))
        self.btn_change_cover.setObjectName("DialogBtnSecondary")
        self.btn_change_cover.setIcon(make_icon("image", 14, T.TEXT))
        self.btn_change_cover.setCursor(Qt.PointingHandCursor)
        self.btn_change_cover.setFixedHeight(32)
        self.btn_change_cover.clicked.connect(self._pick_new_cover)
        cover_col.addWidget(self.btn_change_cover)

        self.btn_remove_cover = QPushButton(tr(lang, "btn_remove_cover"))
        self.btn_remove_cover.setObjectName("DialogBtnGhost")
        self.btn_remove_cover.setCursor(Qt.PointingHandCursor)
        self.btn_remove_cover.setFixedHeight(28)
        self.btn_remove_cover.clicked.connect(self._clear_cover)
        cover_col.addWidget(self.btn_remove_cover)
        cover_col.addStretch()
        top_row.addLayout(cover_col)

        form_wrap = QWidget()
        form = QFormLayout(form_wrap)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(10)
        form.setLabelAlignment(Qt.AlignLeft)

        def common(values) -> str | None:
            """Nilai yang sama di semua lagu; None bila berbeda-beda ("Beragam")."""
            found = set(values)
            return found.pop() if len(found) == 1 else None

        default_artist = common(t["artist"] for t in self.tracks)
        default_genre = common("" if t["genre"] == "Unknown Genre" else t["genre"] for t in self.tracks)
        default_year = common(t.get("year", "") for t in self.tracks)
        default_album_artist = Counter(
            t["album_artist"] for t in self.tracks if t.get("album_artist")).most_common(1)
        if default_album_artist:
            default_album_artist = default_album_artist[0][0]
        else:
            name, count = Counter(t["artist"] for t in self.tracks).most_common(1)[0]
            default_album_artist = name if count * 2 > len(self.tracks) and name != "Unknown Artist" else ""
        self._defaults = {"artist": default_artist, "genre": default_genre, "year": default_year}

        extras = [read_extra_tags(t["path"]) for t in self.tracks]
        self._extra_defaults = {k: common(e[k] for e in extras) for k in
                                ("composer", "grouping", "comment", "disc_no", "disc_total",
                                 "track_total", "compilation")}
        self.inp_extra = {k: QLineEdit(v or "") for k, v in self._extra_defaults.items() if k != "compilation"}

        self.inp_album = QLineEdit(album_name)
        self.inp_artist = QLineEdit(default_artist or "")
        self.inp_album_artist = QLineEdit(default_album_artist)
        self.inp_genre = QLineEdit(default_genre or "")
        self.inp_year = QLineEdit(default_year or "")
        self.inp_year.setMaxLength(4)
        self.inp_year.setPlaceholderText(tr(lang, "dlg_year_placeholder"))

        for inp in (self.inp_album, self.inp_artist, self.inp_album_artist, self.inp_genre, self.inp_year,
                    *self.inp_extra.values()):
            inp.setFixedHeight(34)
        mixed = tr(lang, "dlg_mixed")
        for key, inp in (("artist", self.inp_artist), ("genre", self.inp_genre), ("year", self.inp_year)):
            if self._defaults[key] is None:
                inp.setPlaceholderText(mixed)
        for key, inp in self.inp_extra.items():
            if self._extra_defaults[key] is None:
                inp.setPlaceholderText(mixed)

        form.addRow(self._field_label(tr(lang, "dlg_field_album_name")), self.inp_album)
        form.addRow(self._field_label(tr(lang, "dlg_field_artist_name")), self.inp_artist)
        form.addRow(self._field_label(tr(lang, "dlg_field_album_artist")), self.inp_album_artist)
        form.addRow(self._field_label(tr(lang, "dlg_field_composer")), self.inp_extra["composer"])
        form.addRow(self._field_label(tr(lang, "dlg_field_grouping")), self.inp_extra["grouping"])
        form.addRow(self._field_label(tr(lang, "dlg_field_genre")), self.inp_genre)
        form.addRow(self._field_label(tr(lang, "dlg_field_release_year")), self.inp_year)
        form.addRow(self._field_label(tr(lang, "dlg_field_track_total")),
                    self.inp_extra["track_total"])
        form.addRow(self._field_label(tr(lang, "dlg_field_disc")),
                    _number_row(self.inp_extra["disc_no"], self.inp_extra["disc_total"], "/"))
        self.chk_compilation = QCheckBox(tr(lang, "dlg_compilation"))
        if self._extra_defaults["compilation"] is None:
            self.chk_compilation.setTristate(True)
            self.chk_compilation.setCheckState(Qt.PartiallyChecked)
        else:
            self.chk_compilation.setChecked(self._extra_defaults["compilation"])
        form.addRow("", self.chk_compilation)
        form.addRow(self._field_label(tr(lang, "dlg_field_comment")), self.inp_extra["comment"])

        top_row.addWidget(form_wrap, 1)
        tabs = QTabWidget()
        details = QWidget()
        details.setLayout(top_row)
        tabs.addTab(details, tr(lang, "dlg_tab_details"))
        track_page = QWidget()
        track_box = QVBoxLayout(track_page)
        root.addWidget(tabs, 1)

        lbl_tracks = QLabel(tr(lang, "dlg_tracks_section", count=len(self.tracks)))
        lbl_tracks.setObjectName("DialogSection")
        track_box.addWidget(lbl_tracks)

        self.tracks_table = QTableWidget(len(self.tracks), 3)
        self.tracks_table.setHorizontalHeaderLabels([
            "#", tr(lang, "col_track_title"), tr(lang, "col_artist")
        ])
        hdr = self.tracks_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.Fixed)
        self.tracks_table.setColumnWidth(0, 54)
        hdr.setSectionResizeMode(1, QHeaderView.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.Stretch)
        self.tracks_table.verticalHeader().setVisible(False)
        self.tracks_table.verticalHeader().setDefaultSectionSize(36)
        self.tracks_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tracks_table.setShowGrid(False)

        for row, t in enumerate(self.tracks):
            num_str = str(t["track_no"]) if t["track_no"] != 999 else str(row + 1)
            item_no = QTableWidgetItem(num_str)
            item_no.setTextAlignment(Qt.AlignCenter)
            item_title = QTableWidgetItem(t["title"])
            item_artist = QTableWidgetItem(t["artist"])
            self.tracks_table.setItem(row, 0, item_no)
            self.tracks_table.setItem(row, 1, item_title)
            self.tracks_table.setItem(row, 2, item_artist)

        track_box.addWidget(self.tracks_table, 1)
        tabs.addTab(track_page, tr(lang, "dlg_tab_tracks"))

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addStretch()

        self.btn_cancel = QPushButton(tr(lang, "btn_cancel"))
        self.btn_cancel.setObjectName("DialogBtnSecondary")
        self.btn_cancel.setFixedSize(104, 38)
        self.btn_cancel.setCursor(Qt.PointingHandCursor)
        self.btn_cancel.clicked.connect(self.reject)

        self.btn_save = QPushButton(tr(lang, "btn_save_changes"))
        self.btn_save.setObjectName("DialogBtnPrimary")
        self.btn_save.setFixedSize(164, 38)
        self.btn_save.setCursor(Qt.PointingHandCursor)
        self.btn_save.clicked.connect(self.accept)

        btn_row.addWidget(self.btn_cancel)
        btn_row.addWidget(self.btn_save)
        root.addLayout(btn_row)

    @staticmethod
    def _field_label(text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("FieldLabel")
        return lbl

    def _pick_new_cover(self):
        img_path, _ = QFileDialog.getOpenFileName(
            self, tr(self._lang, "dlg_pick_cover_title"), "",
            "Gambar (*.jpg *.jpeg *.png *.webp *.bmp)"
        )
        if not img_path:
            return
        try:
            with open(img_path, "rb") as f:
                raw = f.read()
            pix = QPixmap()
            if pix.loadFromData(raw):
                self._cover_bytes = raw
                self._cover_changed = True
                self.lbl_cover_preview.setPixmap(get_rounded_cover(raw, 148, radius=12))
                return
        except Exception:
            logger.warning("Gagal membuka gambar sampul %s", img_path, exc_info=True)
        QMessageBox.warning(self, APP_NAME, tr(self._lang, "msg_cover_fail"))

    def _clear_cover(self):
        self._cover_bytes = None
        self._cover_changed = True
        self.lbl_cover_preview.setPixmap(create_placeholder_cover(148, radius=12))

    def get_edited_data(self) -> dict:
        album_val = self.inp_album.text().strip() or "Unknown Album"
        artist_val = self.inp_artist.text().strip()
        # Kolom Artis hanya diterapkan ke semua lagu bila pengguna mengubahnya.
        apply_artist_all = bool(artist_val) and artist_val != self._defaults["artist"]
        genre_raw = self.inp_genre.text().strip()
        year_raw = self.inp_year.text().strip()
        year_val = year_raw if (year_raw.isdigit() and len(year_raw) == 4) else ""
        # None = dibiarkan per lagu (nilai beragam dan tidak diisi).
        genre_val = None if (not genre_raw and self._defaults["genre"] is None) else (genre_raw or "Unknown Genre")
        if not year_raw and self._defaults["year"] is None:
            year_val = None

        extra = {}
        for key, inp in self.inp_extra.items():
            if inp.text().strip() != (self._extra_defaults[key] or ""):
                extra[key] = inp.text().strip()
        state = self.chk_compilation.checkState()
        if state != Qt.PartiallyChecked:
            checked = state == Qt.Checked
            if checked != self._extra_defaults["compilation"]:
                extra["compilation"] = checked

        track_edits = []
        for row, t in enumerate(self.tracks):
            no_text = (self.tracks_table.item(row, 0).text() or "").strip()
            track_no = int(no_text) if no_text.isdigit() else t["track_no"]
            title_text = (self.tracks_table.item(row, 1).text() or "").strip() or t["title"]
            row_artist = (self.tracks_table.item(row, 2).text() or "").strip() or t["artist"]
            final_artist = artist_val if apply_artist_all else row_artist
            track_edits.append({
                "path": t["path"],
                "track_no": track_no,
                "title": title_text,
                "artist": final_artist,
            })

        return {
            "album": album_val,
            "album_artist": self.inp_album_artist.text().strip(),
            "extra": extra,
            "genre": genre_val,
            "year": year_val,
            "cover_bytes": self._cover_bytes,
            "cover_changed": self._cover_changed,
            "tracks": track_edits,
        }

    def _apply_style(self):
        self.setStyleSheet(TAB_STYLE + f"""
            QDialog {{ background-color: {T.SURFACE}; color: {T.TEXT}; font-family: {T.FONT}; }}
            #DialogTitle {{ font-size: 20px; font-weight: 800; color: #ffffff; }}
            #DialogSub {{ font-size: 12px; color: {T.TEXT_2}; }}
            #DialogSection {{ font-size: 12px; font-weight: 700; color: {T.TEXT_2}; margin-top: 4px; }}
            #FieldLabel {{ font-size: 12px; font-weight: 600; color: {T.TEXT_2}; }}
            QLineEdit {{
                background-color: {T.BG}; border: 1px solid {T.BORDER};
                border-radius: 9px; padding: 0 12px; font-size: 13px; color: {T.TEXT};
            }}
            QLineEdit:focus {{ border: 1px solid {T.ACCENT}; background-color: {T.SURFACE_2}; }}
            QCheckBox {{ color: {T.TEXT_2}; font-size: 12px; spacing: 8px; }}
            QCheckBox::indicator {{
                width: 16px; height: 16px; border-radius: 4px;
                border: 1px solid {T.BORDER_HI}; background-color: {T.BG};
            }}
            QCheckBox::indicator:checked {{ background-color: {T.ACCENT}; border-color: {T.ACCENT}; }}
            QTableWidget {{
                background-color: {T.BG}; border: 1px solid {T.BORDER};
                border-radius: 10px; color: {T.TEXT}; font-size: 13px; outline: none;
            }}
            QTableWidget::item {{ padding: 4px 8px; border-bottom: 1px solid rgba(255, 255, 255, 10); }}
            QTableWidget::item:selected {{ background-color: rgba(250, 36, 60, 45); color: #ffffff; }}
            QHeaderView::section {{
                background-color: {T.SURFACE_2}; color: {T.TEXT_3}; padding: 8px;
                border: none; border-bottom: 1px solid {T.BORDER}; font-size: 11px; font-weight: 700;
            }}
            #DialogBtnPrimary {{
                background-color: {T.ACCENT}; color: #ffffff; border: none;
                border-radius: 10px; font-size: 13px; font-weight: 700;
            }}
            #DialogBtnPrimary:hover {{ background-color: {T.ACCENT_HI}; }}
            #DialogBtnSecondary {{
                background-color: {T.SURFACE_2}; color: {T.TEXT}; border: 1px solid {T.BORDER_HI};
                border-radius: 9px; font-size: 12px; font-weight: 600;
            }}
            #DialogBtnSecondary:hover {{ background-color: #262630; }}
            #DialogBtnGhost {{ background-color: transparent; color: {T.TEXT_3}; border: none; font-size: 12px; }}
            #DialogBtnGhost:hover {{ color: {T.ACCENT_TEXT}; }}
        """)


class DeleteConfirmDialog(QDialog):
    """Dialog konfirmasi bertema gelap untuk menghapus album atau lagu."""

    def __init__(self, title_text: str, desc_text: str, parent=None, lang: str = "id"):
        super().__init__(parent)
        self.setWindowTitle(tr(lang, "dlg_confirm_del_win"))
        self.setModal(True)
        self.setFixedWidth(440)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 20)
        root.setSpacing(14)

        lbl_title = QLabel(title_text)
        lbl_title.setObjectName("DelTitle")
        lbl_title.setWordWrap(True)
        root.addWidget(lbl_title)

        lbl_desc = QLabel(desc_text)
        lbl_desc.setObjectName("DelDesc")
        lbl_desc.setWordWrap(True)
        root.addWidget(lbl_desc)

        self.chk_delete_disk = QCheckBox(tr(lang, "dlg_chk_del_disk"))
        root.addWidget(self.chk_delete_disk)

        root.addSpacing(6)
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addStretch()

        btn_cancel = QPushButton(tr(lang, "btn_cancel"))
        btn_cancel.setObjectName("BtnCancel")
        btn_cancel.setFixedSize(96, 36)
        btn_cancel.setCursor(Qt.PointingHandCursor)
        btn_cancel.clicked.connect(self.reject)

        btn_delete = QPushButton(tr(lang, "btn_delete"))
        btn_delete.setObjectName("BtnDanger")
        btn_delete.setFixedSize(110, 36)
        btn_delete.setCursor(Qt.PointingHandCursor)
        btn_delete.clicked.connect(self.accept)

        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_delete)
        root.addLayout(btn_row)

        self.setStyleSheet(f"""
            QDialog {{ background-color: {T.SURFACE}; color: {T.TEXT}; font-family: {T.FONT}; }}
            #DelTitle {{ font-size: 18px; font-weight: 800; color: #ffffff; }}
            #DelDesc {{ font-size: 13px; color: {T.TEXT_2}; }}
            QCheckBox {{ color: {T.TEXT_2}; font-size: 12px; spacing: 8px; }}
            QCheckBox::indicator {{
                width: 16px; height: 16px; border-radius: 4px;
                border: 1px solid {T.BORDER_HI}; background-color: {T.BG};
            }}
            QCheckBox::indicator:checked {{ background-color: {T.ACCENT}; border-color: {T.ACCENT}; }}
            #BtnCancel {{
                background-color: {T.SURFACE_2}; color: {T.TEXT}; border: 1px solid {T.BORDER_HI};
                border-radius: 9px; font-size: 13px; font-weight: 600;
            }}
            #BtnCancel:hover {{ background-color: #262630; }}
            #BtnDanger {{
                background-color: {T.ACCENT}; color: #ffffff; border: none;
                border-radius: 9px; font-size: 13px; font-weight: 700;
            }}
            #BtnDanger:hover {{ background-color: {T.ACCENT_HI}; }}
        """)

    def delete_from_disk(self) -> bool:
        return self.chk_delete_disk.isChecked()


class ReleaseNotesDialog(QDialog):
    """Catatan rilis (riwayat perubahan dari release_notes.json), versi saat ini, developer, dan hak cipta."""

    def __init__(self, data: dict, version: str, parent=None, lang: str = "id", icon=None):
        super().__init__(parent)
        self.setWindowTitle(tr(lang, "menu_about", app=f"{APP_NAME} Music").rstrip("."))
        self.setModal(True)
        self.resize(600, 620)
        self.setMinimumSize(460, 360)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 18)
        root.setSpacing(10)

        lbl_head = QLabel(data.get("app") or f"{APP_NAME} Music")
        lbl_head.setObjectName("RnTitle")
        lbl_sub = QLabel(tr(lang, "rn_sub", app=data.get("app") or f"{APP_NAME} Music", version=version))
        lbl_sub.setObjectName("RnSub")
        head_row = QHBoxLayout()
        head_row.setSpacing(14)
        if icon is not None:
            logo = QLabel()
            logo.setPixmap(icon.pixmap(56, 56))
            head_row.addWidget(logo)
        head_col = QVBoxLayout()
        head_col.setSpacing(2)
        head_col.addWidget(lbl_head)
        head_col.addWidget(lbl_sub)
        head_row.addLayout(head_col, 1)
        root.addLayout(head_row)

        self.browser = QTextBrowser()
        self.browser.setObjectName("RnBody")
        self.browser.setOpenLinks(False)
        self.browser.setFrameShape(QFrame.NoFrame)
        if data.get("releases"):
            self.browser.setHtml(render_html(
                data, lang,
                {"text": T.TEXT, "muted": T.TEXT_3, "accent": T.ACCENT_TEXT, "border": T.BORDER},
                current_version=version, current_label=tr(lang, "rn_current"),
            ))
        else:
            self.browser.setPlainText(tr(lang, "rn_empty"))
        root.addWidget(self.browser, 1)

        # Developer dan hak cipta dalam satu baris; dialog ditutup lewat tombol X (atau Esc).
        parts = [tr(lang, "rn_developer", name=data.get("developer", "")), data.get("copyright", "")]
        lbl_foot = QLabel("  •  ".join(p for p in parts if p))
        lbl_foot.setObjectName("RnFoot")
        lbl_foot.setAlignment(Qt.AlignCenter)
        root.addWidget(lbl_foot)

        self.setStyleSheet(f"""
            QDialog {{ background-color: {T.SURFACE}; color: {T.TEXT}; font-family: {T.FONT}; }}
            #RnTitle {{ font-size: 20px; font-weight: 800; color: #ffffff; }}
            #RnSub {{ font-size: 12px; color: {T.TEXT_3}; }}
            #RnBody {{ background-color: {T.BG}; border: 1px solid {T.BORDER}; border-radius: 10px; padding: 6px 12px;
                      font-size: 13px; color: {T.TEXT}; }}
            #RnFoot {{ font-size: 11px; color: {T.TEXT_3}; }}
        """)
