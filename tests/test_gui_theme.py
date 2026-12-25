"""The window's colours: WCAG contrast in its own themes, system colours in high contrast (#88).

Built on Qt's offscreen platform; high contrast is faked, never read from the
machine running the tests.
"""

from __future__ import annotations

import re

import pytest

from install_os_in_usb.core.disks import Disk
from install_os_in_usb.gui import app as gui_app
from install_os_in_usb.gui import desktop

FAKE_DISK = Disk(device="/dev/sdz", model="Test Drive", size_gb=64.0, removable=True)

# Text roles and the backgrounds the style sheet draws each one on.
TEXT_ON = {
    "ink": ("paper", "canvas", "soft"),
    "muted": ("paper", "canvas", "soft"),
    "accent": ("paper", "tint", "soft"),
    "amber": ("paper", "canvas", "warm"),
    "green": ("mint",),
}
# Fixed colours: white text on the main, destructive and selected backgrounds.
WHITE_ON = ("#185bcf", "#104aa6", "#b42935", "#91212b")
TEXT_MINIMUM = 4.5  # WCAG 2.2 AA, 1.4.3, normal text
CONTROL_MINIMUM = 3.0  # WCAG 2.2 AA, 1.4.11, what shows where a control is


def contrast(first: str, second: str) -> float:
    """The WCAG contrast ratio of two #rrggbb colours."""

    def luminance(colour: str) -> float:
        channels = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        linear = [
            c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels
        ]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    high, low = sorted((luminance(first), luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def test_the_contrast_formula_matches_known_values():
    assert contrast("#000000", "#ffffff") == pytest.approx(21.0)
    assert contrast("#777777", "#ffffff") == pytest.approx(4.48, abs=0.01)


@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
def test_every_text_colour_meets_wcag_aa_on_its_backgrounds(dark):
    c = desktop.colours(dark)
    for text, backgrounds in TEXT_ON.items():
        for background in backgrounds:
            ratio = contrast(c[text], c[background])
            assert ratio >= TEXT_MINIMUM, (text, background, round(ratio, 2))
    for background in WHITE_ON:
        assert contrast("#ffffff", background) >= TEXT_MINIMUM, background


@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
def test_control_borders_stand_out_from_every_background(dark):
    c = desktop.colours(dark)
    for background in ("paper", "canvas", "soft"):
        ratio = contrast(c["line"], c[background])
        assert ratio >= CONTROL_MINIMUM, (background, round(ratio, 2))


@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
def test_controls_are_drawn_with_the_line_colour(dark):
    sheet = desktop.theme(dark)
    controls = r"QPushButton, QLineEdit, QComboBox, QSpinBox, QPlainTextEdit \{[^}]*\}"
    rule = re.search(controls, sheet)
    assert rule is not None
    assert f"border: 1px solid {desktop.colours(dark)['line']}" in rule.group()


def test_the_high_contrast_sheet_adds_no_colour_of_its_own():
    sheet = desktop.layout_sheet()
    assert re.search(r"#[0-9a-fA-F]{3,8}\b", sheet) is None
    assert re.search(r"\b(rgba?|hsla?)\(", sheet) is None
    named = r"\b(white|black|red|green|blue|yellow|gray|grey|orange|transparent)\b"
    assert re.search(named, sheet) is None
    # Every colour it does name is a role of the system palette.
    values = re.findall(r"(?:color|background|border)[^:;{}]*:\s*([^;}]*)", sheet)
    coloured = [v for v in values if "palette(" in v]
    assert coloured, "borders and backgrounds should come from palette() roles"


def test_disabled_controls_are_dashed_in_high_contrast():
    rule = re.search(r"QPushButton:disabled[^{]*\{[^}]*\}", desktop.layout_sheet())
    assert rule is not None
    assert "border-style: dashed" in rule.group()


def make_window(qapp, monkeypatch, *, contrast_on: bool):
    monkeypatch.setattr(gui_app.disks, "list_removable_disks", lambda: [FAKE_DISK])
    monkeypatch.setattr(gui_app.disks, "disks_holding", lambda path: set())
    monkeypatch.setattr(gui_app.registry, "host_problem", lambda mode: "")
    monkeypatch.setattr(gui_app.privileges, "privilege_hint", lambda: "")
    monkeypatch.setattr(gui_app.hostsettings, "time_zone", lambda: "")
    monkeypatch.setattr(gui_app.hostsettings, "locale_name", lambda: "")
    monkeypatch.setattr(desktop, "high_contrast", lambda: contrast_on)
    return gui_app.MainWindow()


@pytest.fixture
def contrast_window(qapp, monkeypatch):
    win = make_window(qapp, monkeypatch, contrast_on=True)
    yield win
    win.close()
    win.deleteLater()


@pytest.fixture
def themed_window(qapp, monkeypatch):
    win = make_window(qapp, monkeypatch, contrast_on=False)
    yield win
    win.close()
    win.deleteLater()


def test_high_contrast_keeps_the_system_palette(qapp, contrast_window):
    assert contrast_window.styleSheet() == desktop.layout_sheet()
    system = qapp.palette()
    for role in (
        gui_app.QPalette.ColorRole.Window,
        gui_app.QPalette.ColorRole.Base,
        gui_app.QPalette.ColorRole.Text,
        gui_app.QPalette.ColorRole.ButtonText,
    ):
        assert contrast_window.palette().color(role) == system.color(role), role


def test_high_contrast_hides_what_would_bring_the_programs_colours_back(contrast_window):
    contrast_window.show()
    assert not contrast_window.theme_btn.isVisible()
    assert not contrast_window.drive_art.isVisible()


def test_high_contrast_keeps_the_layout_and_the_safety_controls(contrast_window):
    contrast_window.show()
    assert contrast_window.start_btn.isVisible()
    assert contrast_window.disk_combo.isVisible()
    assert contrast_window.start_btn.objectName() == "primary"


def test_without_high_contrast_the_programs_theme_applies(themed_window):
    themed_window.show()
    assert themed_window.styleSheet() == desktop.theme(themed_window._dark)
    assert themed_window.theme_btn.isVisible()
    paper = desktop.colours(themed_window._dark)["paper"]
    window_colour = themed_window.palette().color(gui_app.QPalette.ColorRole.Window)
    assert window_colour.name() == paper


def test_turning_high_contrast_on_and_off_while_open(qapp, themed_window, monkeypatch):
    themed_window.show()
    monkeypatch.setattr(desktop, "high_contrast", lambda: True)
    themed_window._contrast_changed()
    assert themed_window.styleSheet() == desktop.layout_sheet()
    assert not themed_window.theme_btn.isVisible()
    monkeypatch.setattr(desktop, "high_contrast", lambda: False)
    themed_window._contrast_changed()
    assert themed_window.styleSheet() == desktop.theme(themed_window._dark)
    assert themed_window.theme_btn.isVisible()
    assert themed_window.drive_art.isVisible()


def test_high_contrast_follows_qt_when_it_reports_it(qapp, monkeypatch):
    class Hints:
        def __init__(self, preference):
            self._preference = preference

        def contrastPreference(self):  # Qt's name
            return self._preference

    contrast_preference = pytest.importorskip("PySide6.QtCore").Qt.ContrastPreference
    styles = qapp.styleHints()
    monkeypatch.setattr(desktop.os, "name", "posix")
    for preference, expected in (
        (contrast_preference.HighContrast, True),
        (contrast_preference.NoPreference, False),
    ):
        monkeypatch.setattr(
            type(styles), "accessibility", lambda self, p=preference: Hints(p), raising=False
        )
        assert desktop.high_contrast() is expected


def test_without_qts_hint_only_windows_is_asked(qapp, monkeypatch):
    monkeypatch.delattr(type(qapp.styleHints()), "accessibility", raising=False)
    monkeypatch.setattr(desktop.os, "name", "posix")
    assert desktop.high_contrast() is False
    monkeypatch.setattr(desktop.os, "name", "nt")
    monkeypatch.setattr(desktop, "_windows_high_contrast", lambda: True)
    assert desktop.high_contrast() is True
