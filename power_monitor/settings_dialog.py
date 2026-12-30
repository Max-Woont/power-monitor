# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Max-Woont
"""Settings dialog. Overlay and schedule window changes are previewed live and reverted on Cancel."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Optional, Union

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFontComboBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from power_monitor import autostart
from power_monitor.config import (
    AVAILABLE_REGIONS,
    INT_RANGES,
    MAX_QUEUES,
    NOTIFY_METHODS,
    OVERLAY_ANCHORS,
    OVERLAY_MODES,
    REGIONS,
    THEMES,
    TRAY_ICON_STYLES,
    AppConfig,
    QueueConfig,
)
from power_monitor.i18n import LANGUAGE_CHOICES, labels, language_label, tr
from power_monitor.models import Interval
from power_monitor.popup import SchedulePanel
from power_monitor.providers import data_attribution_html

DEFAULT_GROUPS = ["1.1", "1.2", "2.1", "2.2", "3.1", "3.2", "4.1", "4.2", "5.1", "5.2", "6.1", "6.2"]


class ColorPicker(QWidget):
    """Colour swatch button with an "auto" reset. ``value()`` is ``"#rrggbb"`` or ``""``."""

    changed = Signal()

    def __init__(self, value: str, auto_text: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._value = value
        self._auto_text = auto_text or tr("color.auto")
        self.button = QPushButton()
        self.button.setMinimumWidth(110)
        self.button.clicked.connect(self._pick)
        reset = QPushButton("×")
        reset.setFixedWidth(28)
        reset.setToolTip(tr("color.reset_tip"))
        reset.clicked.connect(lambda: self.set_value(""))
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.button)
        row.addWidget(reset)
        row.addStretch()
        self._refresh()

    def value(self) -> str:
        return self._value

    def set_value(self, value: str) -> None:
        self._value = value
        self._refresh()
        self.changed.emit()

    def _pick(self) -> None:
        color = QColorDialog.getColor(QColor(self._value or "#888888"), self, tr("color.pick"))
        if color.isValid():
            self.set_value(color.name())

    def _refresh(self) -> None:
        if self._value:
            text_color = "#000" if QColor(self._value).lightness() > 140 else "#fff"
            self.button.setText(self._value)
            self.button.setStyleSheet(f"background:{self._value}; color:{text_color};")
        else:
            self.button.setText(self._auto_text)
            self.button.setStyleSheet("")


def _combo(options: dict, current) -> QComboBox:
    combo = QComboBox()
    for key, label in options.items():
        combo.addItem(label, key)
    _select(combo, current)
    return combo


def _select(combo: QComboBox, value) -> None:
    idx = combo.findData(value)
    combo.setCurrentIndex(idx if idx >= 0 else 0)


def _spin(lo: int, hi: int, value: int, suffix: str = "", special: str = "") -> QSpinBox:
    spin = QSpinBox()
    spin.setRange(lo, hi)
    spin.setValue(value)
    if suffix:
        spin.setSuffix(suffix)
    if special:
        spin.setSpecialValueText(special)  # shown instead of the minimum value
    return spin


def _range_spin(field: str, value: int, suffix: str = "", special: str = "") -> QSpinBox:
    lo, hi = INT_RANGES[field]
    return _spin(lo, hi, value, suffix, special)


def _check(text: str, value: bool) -> QCheckBox:
    box = QCheckBox(text)
    box.setChecked(value)
    return box


def _slider(field: str, value: int, suffix: str = " %") -> tuple[QWidget, QSlider]:
    lo, hi = INT_RANGES[field]
    slider = QSlider(Qt.Horizontal)
    slider.setRange(lo, hi)
    slider.setValue(value)
    label = QLabel(f"{value}{suffix}")
    label.setMinimumWidth(44)
    slider.valueChanged.connect(lambda v: label.setText(f"{v}{suffix}"))
    box = QWidget()
    row = QHBoxLayout(box)
    row.setContentsMargins(0, 0, 0, 0)
    row.addWidget(slider)
    row.addWidget(label)
    return box, slider


def _hint(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setStyleSheet("color: gray;")
    return label


class LookControls:
    """Theme, colours, scale, opacity, width, radius, border and font for one ``prefix_*`` group.

    The overlay (``overlay_``) and the schedule window (``popup_``) share this set of settings.
    """

    def __init__(self, config: AppConfig, prefix: str, width_label: str) -> None:
        self.prefix = prefix
        g = lambda name: getattr(config, f"{prefix}_{name}")  # noqa: E731
        self.theme = _combo(labels("theme", THEMES), g("theme"))
        self.accent = ColorPicker(g("accent_color"), tr("color.status"))
        self.bg = ColorPicker(g("bg_color"))
        self.text = ColorPicker(g("text_color"), tr("color.auto_contrast"))
        self.scale_box, self.scale = _slider(f"{prefix}_scale", g("scale"))
        self.bg_opacity_box, self.bg_opacity = _slider(f"{prefix}_bg_opacity", g("bg_opacity"))
        self.width = _range_spin(f"{prefix}_width", g("width"), tr("unit.px"))
        self.radius = _range_spin(f"{prefix}_corner_radius", g("corner_radius"), tr("unit.px"))
        self.border = _check(tr("settings.border"), g("border"))
        self.system_font = _check(tr("settings.system_font"), not g("font_family"))
        self.font = QFontComboBox()
        if g("font_family"):
            self.font.setCurrentFont(QFont(g("font_family")))
        self.font_row = QWidget()
        fr = QHBoxLayout(self.font_row)
        fr.setContentsMargins(0, 0, 0, 0)
        fr.addWidget(self.system_font)
        fr.addWidget(self.font, 1)
        self.width_label = width_label

    def add_rows(self, form: QFormLayout, extra_after_text: Optional[list] = None) -> None:
        form.addRow(tr("settings.theme"), self.theme)
        form.addRow(tr("settings.accent"), self.accent)
        form.addRow(tr("settings.bg_color"), self.bg)
        form.addRow(tr("settings.text_color"), self.text)
        form.addRow(tr("settings.scale"), self.scale_box)
        for label, widget in extra_after_text or []:
            form.addRow(label, widget)
        form.addRow(tr("settings.bg_opacity"), self.bg_opacity_box)
        form.addRow(self.width_label, self.width)
        form.addRow(tr("settings.radius"), self.radius)
        form.addRow(tr("settings.font"), self.font_row)
        form.addRow("", self.border)

    def widgets(self) -> list[QWidget]:
        return [
            self.theme, self.accent, self.bg, self.text, self.scale, self.bg_opacity,
            self.width, self.radius, self.border, self.system_font, self.font,
        ]  # fmt: skip

    def sync_enabled(self) -> None:
        custom = self.theme.currentData() == "custom"
        self.bg.setEnabled(custom)
        self.text.setEnabled(custom)
        self.font.setEnabled(not self.system_font.isChecked())

    def load(self, c: AppConfig) -> None:
        g = lambda name: getattr(c, f"{self.prefix}_{name}")  # noqa: E731
        _select(self.theme, g("theme"))
        self.accent.set_value(g("accent_color"))
        self.bg.set_value(g("bg_color"))
        self.text.set_value(g("text_color"))
        self.scale.setValue(g("scale"))
        self.bg_opacity.setValue(g("bg_opacity"))
        self.width.setValue(g("width"))
        self.radius.setValue(g("corner_radius"))
        self.border.setChecked(g("border"))
        self.system_font.setChecked(not g("font_family"))

    def collect(self, c: AppConfig) -> None:
        def s(name, value):
            setattr(c, f"{self.prefix}_{name}", value)

        s("theme", self.theme.currentData())
        s("accent_color", self.accent.value())
        s("bg_color", self.bg.value())
        s("text_color", self.text.value())
        s("scale", self.scale.value())
        s("bg_opacity", self.bg_opacity.value())
        s("width", self.width.value())
        s("corner_radius", self.radius.value())
        s("border", self.border.isChecked())
        s("font_family", "" if self.system_font.isChecked() else self.font.currentFont().family())


def sample_schedule(now: datetime) -> list[Interval]:
    """Example data for the schedule window preview when no real schedule is loaded."""
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    spans = [(4, 7, "off"), (11, 13, "possible"), (18, 21, "off"), (28, 31, "off")]
    return [Interval(day + timedelta(hours=a), day + timedelta(hours=b), kind) for a, b, kind in spans]


def _signal_of(widget: QWidget):
    for name in ("currentIndexChanged", "valueChanged", "toggled", "changed", "currentFontChanged"):
        if hasattr(widget, name):
            return getattr(widget, name)
    raise TypeError(f"No change signal on {widget!r}")


def region_short_name(region: str) -> str:
    """ "Mykolaiv region (off.energy.mk.ua)" -> "Mykolaiv region"."""
    return tr(f"region.{region}").split(" (")[0]


class SettingsDialog(QDialog):
    TAB_GENERAL, TAB_QUEUES, TAB_OVERLAY_LOOK, TAB_OVERLAY_BEHAVIOUR, TAB_POPUP, TAB_NOTIFY = range(6)
    TAB_DATA = TAB_GENERAL  # name used by 1.2

    def __init__(
        self,
        config: AppConfig,
        available_groups: Union[dict[str, list[str]], list[str], None] = None,
        preview: Optional[Callable[[AppConfig], None]] = None,
        parent: Optional[QWidget] = None,
        initial_tab: int = 0,
        notifier=None,
        schedule: Optional[tuple[list[Interval], datetime]] = None,
        queue_id: Optional[str] = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self._preview = preview
        self._notifier = notifier
        self._draft = config.copy()  # edited in place; the live config changes only on OK
        self._queues = self._draft.queues
        self._schedule = schedule
        if isinstance(available_groups, dict):
            self._groups = {r: list(g) for r, g in available_groups.items() if g}
        else:  # a plain list: groups of the (single) current region
            self._groups = {config.queues[0].region: list(available_groups)} if available_groups else {}
        self._current = next((i for i, q in enumerate(self._queues) if q.id == queue_id), 0)
        self._loading = False
        self.setWindowTitle(tr("settings.title"))

        self.tabs = QTabWidget()
        self.tabs.setUsesScrollButtons(False)
        self.tabs.addTab(self._build_general_tab(), tr("settings.tab.general"))
        self.tabs.addTab(self._build_queues_tab(), tr("settings.tab.queues"))
        self.tabs.addTab(self._build_look_tab(), tr("settings.tab.overlay_look"))
        self.tabs.addTab(self._build_behaviour_tab(), tr("settings.tab.overlay_behaviour"))
        self.tabs.addTab(self._build_popup_tab(), tr("settings.tab.popup"))
        self.tabs.addTab(self._build_notify_tab(), tr("settings.tab.notify"))
        self.tabs.setCurrentIndex(initial_tab)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText(tr("common.ok"))
        buttons.button(QDialogButtonBox.Cancel).setText(tr("common.cancel"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        root = QVBoxLayout(self)
        root.addWidget(self.tabs)
        root.addWidget(buttons)

        self._refresh_queue_lists()
        self._load_queue(self.current_queue)
        self._wire_preview()
        self._sync_enabled()

    @property
    def current_queue(self) -> QueueConfig:
        return self._queues[self._current]

    def groups_for(self, region: str) -> list[str]:
        return self._groups.get(region) or DEFAULT_GROUPS

    # ------------------------------------------------------------------ tabs
    def _build_general_tab(self) -> QWidget:
        c = self.config
        tab = QWidget()
        form = QFormLayout(tab)
        self.language_combo = _combo({code: language_label(code) for code in LANGUAGE_CHOICES}, c.language)
        self.poll_spin = _range_spin("poll_interval_min", c.poll_interval_min, tr("unit.min"))
        self.charge_min_spin = _range_spin("min_charge_window_min", c.min_charge_window_min, tr("unit.min"))
        self.possible_as_off_check = _check(tr("settings.possible_as_off"), c.treat_possible_as_off)
        self.windows_check = _check(tr("settings.show_windows"), c.show_outage_windows)
        self.autostart_check = _check(tr("settings.autostart"), c.autostart)
        form.addRow(tr("settings.language"), self.language_combo)
        form.addRow("", _hint(tr("settings.language_hint")))
        form.addRow("", self.autostart_check)
        if not autostart.is_supported():
            self.autostart_check.setEnabled(False)
            form.addRow("", _hint(tr("settings.autostart_unsupported")))
        form.addRow(tr("settings.poll"), self.poll_spin)
        form.addRow(tr("settings.charge"), self.charge_min_spin)
        form.addRow("", self.possible_as_off_check)
        form.addRow("", self.windows_check)
        form.addRow("", _hint(tr("settings.show_windows_hint")))
        source = _hint(data_attribution_html())
        source.setOpenExternalLinks(True)
        form.addRow(source)
        return tab

    def _build_queues_tab(self) -> QWidget:
        tab = QWidget()
        row = QHBoxLayout(tab)

        left = QVBoxLayout()
        self.queue_list = QListWidget()
        self.queue_list.setMinimumWidth(260)
        self.queue_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)  # long names end with "…"
        self.queue_list.setTextElideMode(Qt.ElideRight)
        self.queue_list.currentRowChanged.connect(self._on_queue_row_changed)
        buttons = QHBoxLayout()
        self.add_queue_btn = QPushButton(tr("settings.queue_add"))
        self.remove_queue_btn = QPushButton(tr("settings.queue_remove"))
        self.add_queue_btn.clicked.connect(self.add_queue)
        self.remove_queue_btn.clicked.connect(self.remove_queue)
        buttons.addWidget(self.add_queue_btn)
        buttons.addWidget(self.remove_queue_btn)
        left.addWidget(self.queue_list)
        left.addLayout(buttons)
        left.addWidget(_hint(tr("settings.queues_hint", max=MAX_QUEUES)))

        box = QGroupBox(tr("settings.group.queue"))
        form = QFormLayout(box)
        self.name_edit = QLineEdit()
        self.name_edit.setMaxLength(40)
        self.name_edit.setPlaceholderText(tr("settings.queue_name_hint"))
        self.region_combo = _combo(labels("region", REGIONS), self.current_queue.region)
        # Regions without a working data source stay in the list, greyed out.
        for i in range(self.region_combo.count()):
            region = self.region_combo.itemData(i)
            if region not in AVAILABLE_REGIONS:
                self.region_combo.setItemText(
                    i, tr("region.unavailable", region=self.region_combo.itemText(i))
                )
                self.region_combo.model().item(i).setEnabled(False)
        self.queue_combo = QComboBox()
        self.queue_combo.setEditable(True)
        self.notify_check = _check(tr("settings.queue_notify"), True)
        self.rem_off_spin = _range_spin("remind_before_off_min", 15, tr("unit.min"), tr("common.off"))
        self.rem_on_spin = _range_spin("remind_before_on_min", 5, tr("unit.min"), tr("common.off"))
        self.rem_window_spin = _range_spin("remind_before_window_min", 10, tr("unit.min"), tr("common.off"))
        self.rem_window_spin.setToolTip(tr("settings.remind_window_tip"))
        form.addRow(tr("settings.queue_name"), self.name_edit)
        form.addRow(tr("settings.region"), self.region_combo)
        form.addRow(tr("settings.queue"), self.queue_combo)
        form.addRow("", self.notify_check)
        form.addRow(tr("settings.remind_off"), self.rem_off_spin)
        form.addRow(tr("settings.remind_on"), self.rem_on_spin)
        form.addRow(tr("settings.remind_window"), self.rem_window_spin)
        self.queue_error_label = QLabel()
        self.queue_error_label.setWordWrap(True)
        self.queue_error_label.setStyleSheet("color: #dc2626;")
        self.queue_error_label.hide()
        form.addRow(self.queue_error_label)

        row.addLayout(left)
        row.addWidget(box, 1)
        return tab

    def _queue_selector(self) -> tuple[QWidget, QComboBox]:
        """ "Overlay of queue: [combo]" row for the overlay tabs; hidden when there is one queue."""
        holder = QWidget()
        lay = QHBoxLayout(holder)
        lay.setContentsMargins(0, 0, 0, 0)
        combo = QComboBox()
        combo.currentIndexChanged.connect(self._select_queue)
        lay.addWidget(QLabel(tr("settings.overlay_for")))
        lay.addWidget(combo, 1)
        return holder, combo

    def _build_look_tab(self) -> QWidget:
        c = self.current_queue
        tab = QWidget()
        layout = QVBoxLayout(tab)
        self.look_selector, self.look_queue_combo = self._queue_selector()

        style_box = QGroupBox(tr("settings.group.style"))
        form = QFormLayout(style_box)
        self.mode_combo = _combo(labels("overlay_mode", OVERLAY_MODES), c.overlay_mode)
        self.overlay_look = LookControls(c, "overlay", tr("settings.width_overlay"))
        opacity_box, self.opacity_slider = _slider("overlay_opacity", c.overlay_opacity)
        form.addRow(tr("settings.mode"), self.mode_combo)
        self.overlay_look.add_rows(form, [(tr("settings.opacity"), opacity_box)])

        elem_box = QGroupBox(tr("settings.group.elements"))
        ef = QFormLayout(elem_box)
        self.show_status_check = _check(tr("settings.el.status"), c.overlay_show_status)
        self.show_queue_check = _check(tr("settings.el.queue"), c.overlay_show_queue)
        self.show_next_check = _check(tr("settings.el.next"), c.overlay_show_next)
        self.show_hint_check = _check(tr("settings.el.hint"), c.overlay_show_hint)
        self.show_seconds_check = _check(tr("settings.el.seconds"), c.overlay_show_seconds)
        self.timeline_check = _check(tr("settings.el.timeline"), c.overlay_show_timeline)
        self.timeline_hours_spin = _range_spin(
            "overlay_timeline_hours", c.overlay_timeline_hours, tr("unit.h")
        )
        self.warn_spin = _range_spin("overlay_warn_min", c.overlay_warn_min, tr("unit.min"), tr("common.off"))
        grid = QHBoxLayout()
        col1, col2 = QVBoxLayout(), QVBoxLayout()
        for w in (self.show_status_check, self.show_queue_check, self.show_next_check):
            col1.addWidget(w)
        for w in (self.show_hint_check, self.show_seconds_check, self.timeline_check):
            col2.addWidget(w)
        grid.addLayout(col1)
        grid.addLayout(col2)
        ef.addRow(grid)
        ef.addRow(tr("settings.timeline_hours"), self.timeline_hours_spin)
        ef.addRow(tr("settings.warn"), self.warn_spin)

        reset_btn = QPushButton(tr("settings.reset_look"))
        reset_btn.clicked.connect(self._reset_look)

        layout.addWidget(self.look_selector)
        layout.addWidget(style_box)
        layout.addWidget(elem_box)
        layout.addWidget(reset_btn, 0, Qt.AlignRight)
        return tab

    def _build_behaviour_tab(self) -> QWidget:
        c = self.current_queue
        tab = QWidget()
        outer = QVBoxLayout(tab)
        self.behaviour_selector, self.behaviour_queue_combo = self._queue_selector()
        outer.addWidget(self.behaviour_selector)
        form = QFormLayout()
        outer.addLayout(form)
        outer.addStretch()
        self.overlay_vis_check = _check(tr("settings.show_overlay"), c.overlay_visible)
        self.on_top_check = _check(tr("settings.on_top"), c.overlay_always_on_top)
        self.click_through_check = _check(tr("settings.click_through"), c.overlay_click_through)
        self.lock_check = _check(tr("settings.lock"), c.overlay_lock_position)
        self.anchor_combo = _combo(labels("anchor", OVERLAY_ANCHORS), c.overlay_anchor)
        self.margin_spin = _range_spin("overlay_margin", c.overlay_margin, tr("unit.px"))
        self.auto_hide_spin = _range_spin(
            "overlay_auto_hide_min", c.overlay_auto_hide_min, tr("unit.min"), tr("common.never")
        )
        self.auto_hide_spin.setToolTip(tr("settings.auto_hide_tip"))
        form.addRow("", self.overlay_vis_check)
        form.addRow("", self.on_top_check)
        form.addRow("", self.click_through_check)
        form.addRow("", self.lock_check)
        form.addRow(tr("settings.anchor"), self.anchor_combo)
        form.addRow(tr("settings.margin"), self.margin_spin)
        form.addRow(tr("settings.auto_hide"), self.auto_hide_spin)
        form.addRow(_hint(tr("settings.overlay_tips")))
        return tab

    def _build_popup_tab(self) -> QWidget:
        c = self.config
        tab = QWidget()
        row = QHBoxLayout(tab)

        left = QVBoxLayout()
        look_box = QGroupBox(tr("settings.group.look"))
        form = QFormLayout(look_box)
        self.popup_look = LookControls(c, "popup", tr("settings.width"))
        self.popup_look.add_rows(form)
        elem_box = QGroupBox(tr("settings.group.elements"))
        ef = QVBoxLayout(elem_box)
        self.popup_status_check = _check(tr("settings.el.header_status"), c.popup_show_status)
        self.popup_day_bar_check = _check(tr("settings.el.day_bar"), c.popup_show_day_bar)
        self.popup_durations_check = _check(tr("settings.el.durations"), c.popup_show_durations)
        self.popup_summary_check = _check(tr("settings.el.summary"), c.popup_show_summary)
        for w in (
            self.popup_status_check,
            self.popup_day_bar_check,
            self.popup_durations_check,
            self.popup_summary_check,
        ):
            ef.addWidget(w)
        reset_btn = QPushButton(tr("settings.reset_look"))
        reset_btn.clicked.connect(self._reset_popup_look)
        left.addWidget(look_box)
        left.addWidget(elem_box)
        left.addWidget(_hint(tr("settings.popup_hint")))
        left.addWidget(reset_btn, 0, Qt.AlignRight)
        left.addStretch()

        preview_box = QGroupBox(tr("settings.group.preview"))
        pv = QVBoxLayout(preview_box)
        self.popup_preview = SchedulePanel(self._draft)
        intervals, now = self._schedule or ([], datetime.now().astimezone())
        self.popup_preview.update_schedule(intervals or sample_schedule(now), now, self._queues[0].label())
        holder = QWidget()
        hl = QVBoxLayout(holder)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.addWidget(self.popup_preview, 0, Qt.AlignHCenter | Qt.AlignTop)
        hl.addStretch()
        self.popup_scroll = QScrollArea()
        self.popup_scroll.setWidget(holder)
        self.popup_scroll.setWidgetResizable(True)
        self.popup_scroll.setFrameShape(QFrame.NoFrame)
        self.popup_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        pv.addWidget(self.popup_scroll)
        self._fit_popup_preview()

        left_widget = QWidget()
        left_widget.setLayout(left)
        row.addWidget(left_widget, 1)
        row.addWidget(preview_box)
        return tab

    def _build_notify_tab(self) -> QWidget:
        c = self.config
        tab = QWidget()
        form = QFormLayout(tab)
        self.tray_style_combo = _combo(labels("tray_style", TRAY_ICON_STYLES), c.tray_icon_style)
        self.tray_queue_combo = QComboBox()  # filled by _refresh_queue_lists
        self._tray_queue = c.tray_queue
        self.quiet_check = _check(tr("settings.quiet"), c.quiet_hours_enabled)
        self.quiet_start_spin = _range_spin("quiet_start_hour", c.quiet_start_hour, ":00")
        self.quiet_end_spin = _range_spin("quiet_end_hour", c.quiet_end_hour, ":00")
        form.addRow(tr("settings.tray_icon"), self.tray_style_combo)
        form.addRow(tr("settings.tray_queue"), self.tray_queue_combo)
        form.addRow("", self.quiet_check)
        form.addRow(tr("settings.quiet_from"), self.quiet_start_spin)
        form.addRow(tr("settings.quiet_to"), self.quiet_end_spin)

        self.notify_method_combo = _combo(labels("notify_method", NOTIFY_METHODS), c.notify_method)
        self.notify_duration_spin = _range_spin("notify_duration_sec", c.notify_duration_sec, tr("unit.s"))
        form.addRow(tr("settings.notify_method"), self.notify_method_combo)
        form.addRow(tr("settings.notify_duration"), self.notify_duration_spin)
        self.notify_diag_label: Optional[QLabel] = None
        if self._notifier is not None:
            test_btn = QPushButton(tr("settings.notify_test"))
            test_btn.clicked.connect(self._send_test_notification)
            self.notify_diag_label = _hint(self._notifier.diagnostics())
            form.addRow("", test_btn)
            form.addRow(self.notify_diag_label)
        form.addRow(_hint(tr("settings.notify_reminders_moved")))
        form.addRow(_hint(tr("settings.notify_help")))
        return tab

    def _send_test_notification(self) -> None:
        """Sends a test notification using the values currently selected in the dialog."""
        draft = self.config.copy()
        self._collect_globals(draft)
        saved = self._notifier.config
        self._notifier.config = draft
        try:
            channels = self._notifier.send_test()
        finally:
            self._notifier.config = saved
        sent = ", ".join(tr(f"channel.{ch}") for ch in channels) or tr("channel.none")
        self.notify_diag_label.setText(
            tr("settings.notify_sent", channels=sent) + "\n" + self._notifier.diagnostics()
        )

    # ---------------------------------------------------------------- queues
    def _queue_item_text(self, q: QueueConfig) -> str:
        return f"{q.label()} · {region_short_name(q.region)}"

    def _refresh_queue_lists(self) -> None:
        """Re-fills the queue list and the overlay tabs' queue selectors from the drafts."""
        self._loading = True
        try:
            texts = [self._queue_item_text(q) for q in self._queues]
            if [self.queue_list.item(i).text() for i in range(self.queue_list.count())] != texts:
                self.queue_list.clear()
                self.queue_list.addItems(texts)
            self.queue_list.setCurrentRow(self._current)
            for combo in (self.look_queue_combo, self.behaviour_queue_combo):
                combo.clear()
                combo.addItems([q.label() for q in self._queues])
                combo.setCurrentIndex(self._current)
            # Tray icon: all queues, or one of them (kept when queues are renamed or reordered).
            if self.tray_queue_combo.count():
                self._tray_queue = self.tray_queue_combo.currentData()
            self.tray_queue_combo.clear()
            self.tray_queue_combo.addItem(tr("tray_queue.all"), "")
            for q in self._queues:
                self.tray_queue_combo.addItem(q.label(), q.id)
            index = self.tray_queue_combo.findData(self._tray_queue)
            self.tray_queue_combo.setCurrentIndex(max(0, index))
            several = len(self._queues) > 1
            self.tray_queue_combo.setEnabled(several)
            self.look_selector.setVisible(several)
            self.behaviour_selector.setVisible(several)
            self.remove_queue_btn.setEnabled(several)
            self.add_queue_btn.setEnabled(len(self._queues) < MAX_QUEUES)
        finally:
            self._loading = False

    def _fill_queue_combo(self, region: str, value: str) -> None:
        self.queue_combo.clear()
        self.queue_combo.addItems(self.groups_for(region))
        self.queue_combo.setCurrentText(value)

    def _load_queue(self, q: QueueConfig) -> None:
        """Shows one queue's settings in the Queues and Overlay tabs."""
        self._loading = True
        try:
            self.name_edit.setText(q.name)
            _select(self.region_combo, q.region)
            self._fill_queue_combo(q.region, q.queue)
            self.notify_check.setChecked(q.notify_enabled)
            self.rem_off_spin.setValue(q.remind_before_off_min)
            self.rem_on_spin.setValue(q.remind_before_on_min)
            self.rem_window_spin.setValue(q.remind_before_window_min)

            _select(self.mode_combo, q.overlay_mode)
            self.opacity_slider.setValue(q.overlay_opacity)
            self.overlay_look.load(q)
            self.show_status_check.setChecked(q.overlay_show_status)
            self.show_queue_check.setChecked(q.overlay_show_queue)
            self.show_next_check.setChecked(q.overlay_show_next)
            self.show_hint_check.setChecked(q.overlay_show_hint)
            self.show_seconds_check.setChecked(q.overlay_show_seconds)
            self.timeline_check.setChecked(q.overlay_show_timeline)
            self.timeline_hours_spin.setValue(q.overlay_timeline_hours)
            self.warn_spin.setValue(q.overlay_warn_min)

            self.overlay_vis_check.setChecked(q.overlay_visible)
            self.on_top_check.setChecked(q.overlay_always_on_top)
            self.click_through_check.setChecked(q.overlay_click_through)
            self.lock_check.setChecked(q.overlay_lock_position)
            _select(self.anchor_combo, q.overlay_anchor)
            self.margin_spin.setValue(q.overlay_margin)
            self.auto_hide_spin.setValue(q.overlay_auto_hide_min)
        finally:
            self._loading = False
        self._sync_enabled()

    def _store_queue(self, q: QueueConfig) -> None:
        """Writes the Queues and Overlay tab values into one queue's draft."""
        q.name = self.name_edit.text()
        q.region = self.region_combo.currentData()
        q.queue = self.queue_combo.currentText().strip()
        q.notify_enabled = self.notify_check.isChecked()
        q.remind_before_off_min = self.rem_off_spin.value()
        q.remind_before_on_min = self.rem_on_spin.value()
        q.remind_before_window_min = self.rem_window_spin.value()

        q.overlay_mode = self.mode_combo.currentData()
        q.overlay_opacity = self.opacity_slider.value()
        self.overlay_look.collect(q)
        q.overlay_show_status = self.show_status_check.isChecked()
        q.overlay_show_queue = self.show_queue_check.isChecked()
        q.overlay_show_next = self.show_next_check.isChecked()
        q.overlay_show_hint = self.show_hint_check.isChecked()
        q.overlay_show_seconds = self.show_seconds_check.isChecked()
        q.overlay_show_timeline = self.timeline_check.isChecked()
        q.overlay_timeline_hours = self.timeline_hours_spin.value()
        q.overlay_warn_min = self.warn_spin.value()

        q.overlay_visible = self.overlay_vis_check.isChecked()
        q.overlay_always_on_top = self.on_top_check.isChecked()
        q.overlay_click_through = self.click_through_check.isChecked()
        q.overlay_lock_position = self.lock_check.isChecked()
        q.overlay_anchor = self.anchor_combo.currentData()
        q.overlay_margin = self.margin_spin.value()
        q.overlay_auto_hide_min = self.auto_hide_spin.value()

    def _select_queue(self, index: int) -> None:
        if self._loading or index < 0 or index == self._current or index >= len(self._queues):
            return
        self._store_queue(self.current_queue)
        self._current = index
        self._refresh_queue_lists()
        self._load_queue(self.current_queue)

    def _on_queue_row_changed(self, row: int) -> None:
        self._select_queue(row)

    def _free_queue(self, region: str) -> str:
        used = {q.queue for q in self._queues if q.region == region}
        return next((g for g in self.groups_for(region) if g not in used), "")

    def add_queue(self) -> None:
        """Adds a queue with the current queue's overlay look; it gets its own overlay."""
        if len(self._queues) >= MAX_QUEUES:
            return
        self._store_queue(self.current_queue)
        base = self.current_queue
        self._queues.append(base.copy_for_new_queue(self._free_queue(base.region) or base.queue))
        self._current = len(self._queues) - 1
        self._refresh_queue_lists()
        self._load_queue(self.current_queue)
        self._validate_queues()
        self.name_edit.setFocus()

    def remove_queue(self) -> None:
        if len(self._queues) <= 1:
            return
        del self._queues[self._current]
        self._current = max(0, self._current - 1)
        self._refresh_queue_lists()
        self._load_queue(self.current_queue)
        self._validate_queues()
        self._on_overlay_changed()

    def _on_queue_details_changed(self, *_) -> None:
        if self._loading:
            return
        q = self.current_queue
        if self.region_combo.currentData() != q.region:  # new region: offer its own queue list
            self._loading = True
            try:
                self._fill_queue_combo(self.region_combo.currentData(), self.queue_combo.currentText())
            finally:
                self._loading = False
        self._store_queue(q)
        self._refresh_queue_lists()
        self._validate_queues()
        self._sync_enabled()

    def _validate_queues(self) -> bool:
        """The same region + queue twice would give two identical overlays; points it out."""
        seen: set[tuple[str, str]] = set()
        for q in self._queues:
            if not q.queue.strip():
                self.queue_error_label.setText(tr("settings.queue_empty"))
                self.queue_error_label.show()
                return False
            if q.key in seen:
                self.queue_error_label.setText(tr("settings.queue_duplicate", queue_label=q.label()))
                self.queue_error_label.show()
                return False
            seen.add(q.key)
        self.queue_error_label.hide()
        return True

    def accept(self) -> None:
        self._store_queue(self.current_queue)
        if not self._validate_queues():
            self.tabs.setCurrentIndex(self.TAB_QUEUES)
            return
        super().accept()

    # --------------------------------------------------------------- preview
    def _overlay_widgets(self) -> list[QWidget]:
        return [
            self.mode_combo, self.opacity_slider, *self.overlay_look.widgets(),
            self.show_status_check, self.show_queue_check, self.show_next_check, self.show_hint_check,
            self.show_seconds_check, self.timeline_check, self.timeline_hours_spin, self.warn_spin,
            self.overlay_vis_check, self.on_top_check, self.click_through_check, self.lock_check,
            self.anchor_combo, self.margin_spin, self.auto_hide_spin,
        ]  # fmt: skip

    def _queue_detail_widgets(self) -> list[QWidget]:
        return [
            self.region_combo, self.notify_check, self.rem_off_spin, self.rem_on_spin,
            self.rem_window_spin,
        ]  # fmt: skip

    def _popup_widgets(self) -> list[QWidget]:
        return [
            *self.popup_look.widgets(),
            self.popup_status_check, self.popup_day_bar_check,
            self.popup_durations_check, self.popup_summary_check,
        ]  # fmt: skip

    def _wire_preview(self) -> None:
        for w in self._overlay_widgets():
            _signal_of(w).connect(self._on_overlay_changed)
        for w in self._queue_detail_widgets():
            _signal_of(w).connect(self._on_queue_details_changed)
        self.name_edit.textChanged.connect(self._on_queue_details_changed)
        self.queue_combo.currentTextChanged.connect(self._on_queue_details_changed)
        for w in self._popup_widgets():
            _signal_of(w).connect(self._on_popup_changed)

    def _on_overlay_changed(self, *_) -> None:
        if self._loading:
            return
        self._sync_enabled()
        self._store_queue(self.current_queue)
        if self._preview is not None:
            self._preview(self._draft)

    def _on_popup_changed(self, *_) -> None:
        self._sync_enabled()
        self._collect_globals(self._draft)
        self.popup_preview.apply_config(self._draft)
        self._fit_popup_preview()

    def _fit_popup_preview(self) -> None:
        """Preview area as wide as the schedule window (capped; wider windows scroll)."""
        self.popup_preview.adjustSize()
        bar = self.popup_scroll.verticalScrollBar().sizeHint().width()
        self.popup_scroll.setMinimumWidth(min(self.popup_preview.width(), 480) + bar + 8)

    def _sync_enabled(self) -> None:
        self.overlay_look.sync_enabled()
        self.popup_look.sync_enabled()
        self.timeline_hours_spin.setEnabled(
            self.timeline_check.isChecked() or self.mode_combo.currentData() == "bar"
        )
        self.margin_spin.setEnabled(self.anchor_combo.currentData() != "free")
        reminders = self.notify_check.isChecked()
        self.rem_off_spin.setEnabled(reminders)
        self.rem_on_spin.setEnabled(reminders)
        self.rem_window_spin.setEnabled(reminders)

    def _reset_look(self) -> None:
        """Default look for the overlay of the selected queue (position and behaviour stay)."""
        defaults = replace(self.current_queue)
        defaults.reset_overlay_look()
        self._load_queue(defaults)
        self._on_overlay_changed()

    def _reset_popup_look(self) -> None:
        defaults = self.config.copy()
        defaults.reset_popup_look()
        self.popup_look.load(defaults)
        self.popup_status_check.setChecked(defaults.popup_show_status)
        self.popup_day_bar_check.setChecked(defaults.popup_show_day_bar)
        self.popup_durations_check.setChecked(defaults.popup_show_durations)
        self.popup_summary_check.setChecked(defaults.popup_show_summary)

    # ----------------------------------------------------------------- apply
    def _collect_globals(self, c: AppConfig) -> None:
        """Settings shared by all queues (General, Schedule window and Notifications tabs)."""
        c.language = self.language_combo.currentData()
        c.autostart = self.autostart_check.isChecked()
        c.poll_interval_min = self.poll_spin.value()
        c.treat_possible_as_off = self.possible_as_off_check.isChecked()
        c.show_outage_windows = self.windows_check.isChecked()
        c.min_charge_window_min = self.charge_min_spin.value()

        self.popup_look.collect(c)
        c.popup_show_status = self.popup_status_check.isChecked()
        c.popup_show_day_bar = self.popup_day_bar_check.isChecked()
        c.popup_show_durations = self.popup_durations_check.isChecked()
        c.popup_show_summary = self.popup_summary_check.isChecked()

        c.tray_icon_style = self.tray_style_combo.currentData()
        c.tray_queue = self.tray_queue_combo.currentData() or ""
        c.quiet_hours_enabled = self.quiet_check.isChecked()
        c.quiet_start_hour = self.quiet_start_spin.value()
        c.quiet_end_hour = self.quiet_end_spin.value()
        c.notify_method = self.notify_method_combo.currentData()
        c.notify_duration_sec = self.notify_duration_spin.value()

    def apply_to_config(self) -> bool:
        """Writes the dialog values into the live config and saves it.

        Returns True if the set of downloaded regions changed.
        """
        self._store_queue(self.current_queue)
        old_regions = set(self.config.regions)
        self._collect_globals(self.config)
        self.config.queues = [replace(q) for q in self._queues]
        self.config.sanitize()
        self.config.save()
        return set(self.config.regions) != old_regions
