"""
Tabs, and saving/opening queries.

Builds the real window (file and message dialogs are replaced), so these
need the GUI packages and a display; they are skipped anywhere without.
"""

import pytest

tkinter = pytest.importorskip("tkinter")
ctk = pytest.importorskip("customtkinter")
pytest.importorskip("tksheet")


@pytest.fixture
def app(tmp_path, monkeypatch):
    from app.gui.ui_compiler import UICompiler

    monkeypatch.chdir(tmp_path)  # saved_queries/ is created under the cwd
    try:
        window = UICompiler()
    except tkinter.TclError as exc:
        pytest.skip(f"no display available: {exc}")
    window.update()
    yield window
    window.destroy()


@pytest.fixture
def tabs(app):
    return app.vertical_tab_view


@pytest.fixture
def dialogs(monkeypatch):
    """Scripted answers for the dialogs, and a record of which were shown."""
    from tkinter import filedialog, messagebox

    answers = {"save": "", "open": "", "confirm": None, "shown": []}

    def scripted(key, name):
        def dialog(*_args, **kwargs):
            answers["shown"].append((name, kwargs.get("initialfile")))
            return answers[key]

        return dialog

    monkeypatch.setattr(filedialog, "asksaveasfilename", scripted("save", "save"))
    monkeypatch.setattr(filedialog, "askopenfilename", scripted("open", "open"))
    monkeypatch.setattr(messagebox, "askyesnocancel", scripted("confirm", "confirm"))
    monkeypatch.setattr(messagebox, "showerror", scripted("confirm", "error"))
    return answers


def type_query(app, content, text):
    content.sql_textbox.insert("end", text)
    app.update()


def titles(tabs):
    return [button.title for button in tabs.tabs_buttons]


def test_new_tab_is_shown_and_highlighted(app, tabs):
    tabs.add_tab()
    assert tabs.current_tab_index == 1
    assert titles(tabs) == ["Query 1", "Query 2"]
    first, second = tabs.tabs_buttons
    assert second.cget("fg_color") != first.cget("fg_color")


def test_save_writes_the_text_on_screen_without_compiling(app, tabs, dialogs, tmp_path):
    content = tabs.current_tab
    type_query(app, content, "select * from {csv:a.csv};")
    assert content.is_dirty()
    assert tabs.tabs_buttons[0].tab_button.cget("text").startswith("●")

    dialogs["save"] = str(tmp_path / "first.sql")
    assert tabs.save_current()
    assert (tmp_path / "first.sql").read_text() == "select * from {csv:a.csv};"
    assert not content.is_dirty()
    assert tabs.tabs_buttons[0].tab_button.cget("text") == "first"

    # Saving again goes to the same file without asking.
    type_query(app, content, "\n/* more */")
    assert tabs.save_current()
    assert (tmp_path / "first.sql").read_text().endswith("/* more */")
    assert [name for name, _ in dialogs["shown"]] == ["save"]


def test_cancelling_the_save_dialog_changes_nothing(app, tabs, dialogs):
    type_query(app, tabs.current_tab, "select 1")
    assert not tabs.save_current()
    assert tabs.current_tab.file_path is None
    assert tabs.current_tab.is_dirty()


def test_open_uses_the_empty_tab_and_does_not_open_a_file_twice(app, tabs, tmp_path):
    (tmp_path / "a.sql").write_text("select * from {csv:a.csv};")
    (tmp_path / "b.sql").write_text("select * from {csv:b.csv};")

    assert tabs.open_file(str(tmp_path / "a.sql"))
    assert titles(tabs) == ["a"]
    assert not tabs.current_tab.is_dirty()

    tabs.open_file(str(tmp_path / "b.sql"))
    assert titles(tabs) == ["a", "b"]
    tabs.open_file(str(tmp_path / "a.sql"))
    assert titles(tabs) == ["a", "b"] and tabs.current_tab_index == 0


def test_undo_does_not_empty_an_opened_file(app, tabs, tmp_path):
    (tmp_path / "a.sql").write_text("select 1;")
    tabs.open_file(str(tmp_path / "a.sql"))
    with pytest.raises(tkinter.TclError):
        tabs.current_tab.sql_textbox.edit_undo()
    assert tabs.current_tab.query_text() == "select 1;"


def test_moving_a_tab_keeps_each_button_with_its_own_query(app, tabs, dialogs, tmp_path):
    type_query(app, tabs.current_tab, "first")
    type_query(app, tabs.add_tab(), "second")

    tabs.move_tab(1, -1)

    assert titles(tabs) == ["Query 2", "Query 1"]
    assert [c.query_text() for c in tabs.tabs_contents] == ["second", "first"]
    assert tabs.current_tab.query_text() == "second"
    for button, content in zip(tabs.tabs_buttons, tabs.tabs_contents):
        assert button.content_frame is content
    # The button that moved still drives its own tab.
    tabs.tabs_buttons[1].tab_button.invoke()
    assert tabs.current_tab.query_text() == "first"
    dialogs["save"] = str(tmp_path / "x.sql")
    tabs.save_tab(1)
    assert (tmp_path / "x.sql").read_text() == "first"


@pytest.mark.parametrize("answer, remaining", [(None, "keep me"), (False, "")])
def test_closing_an_unsaved_tab_asks_first(app, tabs, dialogs, answer, remaining):
    type_query(app, tabs.current_tab, "keep me")
    dialogs["confirm"] = answer
    tabs.tabs_buttons[0].delete_button.invoke()
    app.update()
    assert [name for name, _ in dialogs["shown"]] == ["confirm"]
    assert len(tabs.tabs_buttons) == 1  # the last tab is replaced, never lost
    assert tabs.current_tab.query_text() == remaining


def test_closing_an_empty_tab_does_not_ask(app, tabs, dialogs):
    tabs.add_tab()
    tabs.close_current()
    assert dialogs["shown"] == [] and len(tabs.tabs_buttons) == 1


def test_window_close_can_be_cancelled_or_saves_first(app, tabs, dialogs, tmp_path):
    assert tabs.confirm_exit()  # nothing unsaved
    type_query(app, tabs.current_tab, "select 1;")
    assert not tabs.confirm_exit()  # Cancel
    dialogs["confirm"], dialogs["save"] = True, str(tmp_path / "exit.sql")
    assert tabs.confirm_exit()
    assert (tmp_path / "exit.sql").read_text() == "select 1;"


def test_rename_changes_the_title_and_saves_nothing(app, tabs, dialogs, tmp_path):
    type_query(app, tabs.current_tab, "select 1;")
    button = tabs.tabs_buttons[0]
    popup = ctk.CTkToplevel(button)
    button.rename_tab("  farm report  ", popup)
    assert button.title == "farm report"
    assert dialogs["shown"] == []
    assert not (tmp_path / "saved_queries").exists()


def test_save_shortcut_from_inside_the_editor(app, tabs, dialogs, tmp_path):
    content = tabs.current_tab
    type_query(app, content, "select 1;")
    dialogs["save"] = str(tmp_path / "k.sql")
    content.sql_textbox._textbox.focus_force()
    app.update()
    content.sql_textbox._textbox.event_generate("<Control-s>")
    app.update()
    assert (tmp_path / "k.sql").read_text() == "select 1;"
    # Ctrl+O must not also insert a line break into the editor.
    content.sql_textbox._textbox.event_generate("<Control-o>")
    app.update()
    assert content.query_text() == "select 1;"


def test_collapsing_and_showing_the_tab_list(app, tabs):
    app.toggle_tabs()
    app.update()
    assert not tabs.tabs_visible and app.toggle_button.cget("text") == "Show Tabs"
    app.toggle_tabs()
    app.update()
    assert tabs.tabs_visible and tabs.tabs_buttons_frame.winfo_ismapped()


@pytest.mark.parametrize("action", ["save", "open", "new tab", "rename"])
def test_keyboard_returns_to_the_editor(app, tabs, dialogs, tmp_path, action):
    type_query(app, tabs.current_tab, "select 1;")
    app.focus_set()  # a dialog leaves the keyboard outside the editor
    app.update()
    if action == "save":
        dialogs["save"] = str(tmp_path / "f.sql")
        tabs.save_current()
    elif action == "open":
        tabs.open_query_dialog()  # cancelled
    elif action == "rename":
        button = tabs.tabs_buttons[0]
        button.rename_tab("renamed", ctk.CTkToplevel(button))
    else:
        tabs.add_tab()
    app.update()
    assert app.focus_get() is tabs.current_tab.sql_textbox._textbox
