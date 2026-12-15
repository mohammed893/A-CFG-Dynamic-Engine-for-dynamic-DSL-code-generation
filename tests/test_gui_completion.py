"""
The autocomplete list in the real editor, driven by key events. Skipped
where the GUI packages or a display are missing.
"""

import pytest

tkinter = pytest.importorskip("tkinter")
ctk = pytest.importorskip("customtkinter")
pytest.importorskip("tksheet")


@pytest.fixture
def app(tmp_path, monkeypatch):
    from app.gui.ui_compiler import UICompiler

    monkeypatch.chdir(tmp_path)
    try:
        window = UICompiler()
    except tkinter.TclError as exc:
        pytest.skip(f"no display available: {exc}")
    window.update()
    yield window
    window.destroy()


@pytest.fixture
def content(app):
    content = app.vertical_tab_view.current_tab
    content.sql_textbox._textbox.focus_force()
    app.update()
    return content


def wait(app, milliseconds=120):
    app.after(milliseconds, app.quit)
    app.mainloop()


def press(app, content, *keys, **options):
    text = content.sql_textbox._textbox
    for key in keys:
        text.event_generate(f"<KeyPress-{key}>", **options)
        app.update()


def type_text(app, content, word):
    for char in word:
        press(app, content, {" ": "space", "{": "braceleft", ":": "colon"}.get(char, char))
    wait(app)


def test_list_opens_while_typing_and_enter_accepts(app, content):
    type_text(app, content, "se")
    completion = content.completion
    assert completion.is_open
    assert "SELECT" in completion.listbox.get(0)

    press(app, content, "Return")
    assert content.query_text() == "SELECT"  # accepted, no newline added
    assert not completion.is_open

    content.sql_textbox._textbox.edit_undo()  # one step
    assert content.query_text() == "se"


def test_arrows_choose_and_tab_accepts(app, content):
    type_text(app, content, "de")
    press(app, content, "Down", "Up", "Tab")
    assert content.query_text() == "DELETE FROM"


def test_escape_closes_and_enter_then_types_a_new_line(app, content):
    type_text(app, content, "se")
    press(app, content, "Escape")
    assert not content.completion.is_open
    press(app, content, "Return")
    assert content.query_text() == "se\n"


def test_enter_after_a_whole_keyword_is_a_new_line(app, content):
    type_text(app, content, "select")
    assert not content.completion.is_open
    press(app, content, "Return")
    assert content.query_text() == "select\n"


def test_columns_of_the_file_after_accepting_the_path(app, content, tmp_path):
    (tmp_path / "data.csv").write_text("alpha,beta\n1,2\n", encoding="utf-8")
    content.load_query(None, "select * from ")
    content.sql_textbox.mark_set("insert", "end-1c")
    type_text(app, content, "{")
    assert content.completion.is_open  # source types, before any letter
    type_text(app, content, "cs")
    press(app, content, "Return")
    wait(app)
    assert content.completion.is_open  # the files of the folder
    press(app, content, "Return")
    assert content.query_text() == "select * from {csv:data.csv}"

    type_text(app, content, " wh")
    press(app, content, "Return")
    type_text(app, content, " al")
    press(app, content, "Tab")
    assert content.query_text() == "select * from {csv:data.csv} WHERE alpha"


def test_ctrl_space_opens_it_without_typing(app, content):
    press(app, content, "space", state=0x0004)
    assert content.completion.is_open


def test_list_does_not_outlive_its_tab(app, content):
    type_text(app, content, "se")
    app.vertical_tab_view.add_tab()
    wait(app, 250)
    assert not content.completion.is_open
