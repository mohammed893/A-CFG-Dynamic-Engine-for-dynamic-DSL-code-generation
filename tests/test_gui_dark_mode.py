"""
The app starts in dark mode, with the "Dark Mode" switch showing it.

These build the real window, so they need the GUI packages and a display;
they are skipped anywhere that lacks either.
"""

import pytest

tkinter = pytest.importorskip("tkinter")
ctk = pytest.importorskip("customtkinter")
pytest.importorskip("tksheet")


@pytest.fixture
def app():
    from app.gui.ui_compiler import UICompiler

    try:
        window = UICompiler()
    except tkinter.TclError as exc:
        pytest.skip(f"no display available: {exc}")
    window.update()
    yield window
    window.destroy()


def test_app_starts_in_dark_mode_with_the_switch_on(app):
    assert ctk.get_appearance_mode() == "Dark"
    assert app.theme_switch.get() == 1
    tab = app.vertical_tab_view.tabs_contents[0]
    assert tab.sql_textbox_theme == "dark"
    assert tab.results_section.table_section.table_theme == "dark"


def test_switch_goes_to_light_and_back(app):
    tab = app.vertical_tab_view.tabs_contents[0]
    try:
        app.theme_switch.toggle()
        app.update()
        assert ctk.get_appearance_mode() == "Light"
        assert tab.sql_textbox_theme == "light"
    finally:
        if ctk.get_appearance_mode() != "Dark":
            app.theme_switch.toggle()
            app.update()
    assert ctk.get_appearance_mode() == "Dark"
    assert tab.sql_textbox_theme == "dark"
