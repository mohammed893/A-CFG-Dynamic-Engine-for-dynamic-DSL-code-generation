"""
Select-all, Home/End, undo/redo and paste in the query editor.

Real key events are sent to a real CTkTextbox, so these need tkinter,
customtkinter and a display; they are skipped anywhere that lacks them.
"""

import pytest

tkinter = pytest.importorskip("tkinter")
ctk = pytest.importorskip("customtkinter")

from app.gui.vertical_tab_view.editor_keys import (  # noqa: E402
    UNDO_OPTIONS,
    install_editor_shortcuts,
    replace_text,
    single_undo_step,
)


@pytest.fixture
def editor():
    try:
        root = ctk.CTk()
    except tkinter.TclError as exc:
        pytest.skip(f"no display available: {exc}")
    box = ctk.CTkTextbox(root, **UNDO_OPTIONS)
    box.pack()
    install_editor_shortcuts(box)
    root.update()
    box._textbox.focus_force()
    root.update()
    yield box
    root.destroy()


def press(box, sequence, **event_fields):
    box._textbox.event_generate(sequence, **event_fields)
    box.update()


def content(box):
    return box.get("1.0", "end-1c")


def type_in(box, text):
    box.insert("insert", text)


def selection(box):
    return box.get("sel.first", "sel.last") if box.tag_ranges("sel") else ""


@pytest.mark.parametrize("sequence", ["<Control-a>", "<Control-A>"])
def test_ctrl_a_selects_everything(editor, sequence):
    type_in(editor, "select *\nfrom x;")
    editor.mark_set("insert", "2.3")
    press(editor, sequence)
    assert selection(editor) == "select *\nfrom x;"


def test_home_and_end(editor):
    type_in(editor, "alpha beta\nsecond")
    editor.mark_set("insert", "1.5")
    press(editor, "<Home>")
    assert editor.index("insert") == "1.0"
    press(editor, "<End>")
    assert editor.index("insert") == "1.10"


def test_numeric_keypad_home_and_end(editor):
    type_in(editor, "alpha beta")
    editor.mark_set("insert", "1.5")
    press(editor, "<KP_Home>")
    assert editor.index("insert") == "1.0"
    press(editor, "<KP_End>")
    assert editor.index("insert") == "1.10"
    assert content(editor) == "alpha beta"


def test_ctrl_z_undoes_and_ctrl_shift_z_redoes(editor):
    type_in(editor, "abc")
    editor.edit_separator()
    type_in(editor, " def")
    press(editor, "<Control-z>")
    assert content(editor) == "abc"
    press(editor, "<Control-Shift-Key-Z>")
    assert content(editor) == "abc def"
    press(editor, "<Control-z>")
    press(editor, "<Control-y>")
    assert content(editor) == "abc def"


def test_ctrl_z_with_caps_lock_still_undoes(editor):
    type_in(editor, "abc")
    # What X11 sends: a capital Z with Control and Lock set, but not Shift.
    # (state must be given: Tk adds Shift to a generated capital letter.)
    press(editor, "<Control-Key-Z>", state=0x0004 | 0x0002)
    assert content(editor) == ""


def test_undo_and_redo_with_nothing_to_do_are_harmless(editor):
    press(editor, "<Control-z>")
    press(editor, "<Control-y>")
    assert content(editor) == ""


def test_paste_replaces_the_selection_in_one_step(editor):
    type_in(editor, "alpha beta")
    editor.edit_separator()
    editor.tag_add("sel", "1.0", "1.5")
    editor.clipboard_clear()
    editor.clipboard_append("gamma")
    press(editor, "<<Paste>>")
    assert content(editor) == "gamma beta"
    press(editor, "<Control-z>")
    assert content(editor) == "alpha beta"


def test_replace_text_is_a_single_undo_step(editor):
    type_in(editor, "select * from x;")
    editor.edit_separator()
    replace_text(editor, "select *\nfrom x;")
    press(editor, "<Control-z>")
    assert content(editor) == "select * from x;"


def test_single_undo_step_groups_several_edits(editor):
    type_in(editor, "one")
    editor.edit_separator()
    with single_undo_step(editor):
        editor.delete("1.0", "end")
        editor.insert("1.0", "two")
        editor.insert("end", " three")
    press(editor, "<Control-z>")
    assert content(editor) == "one"


def test_typing_is_undone_word_by_word(editor):
    for keysym in ("o", "n", "e", "space", "t", "w", "o"):
        press(editor, f"<KeyPress-{keysym}>")
    assert content(editor) == "one two"
    press(editor, "<Control-z>")
    assert content(editor) == "one"
