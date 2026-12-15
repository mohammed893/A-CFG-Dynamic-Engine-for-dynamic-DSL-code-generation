"""
Text-editing shortcuts for the query editor.

tkinter's Text widget does not give a desktop user the keys they expect out
of the box: undo is switched off unless the widget is created with
undo=True, Ctrl+A means "go to the start of the line" (the Emacs
convention) instead of "select all", pasting over a selection on Linux
keeps the selected text, and the numeric keypad's Home/End (NumLock off)
are not bound at all.

Create the textbox with undo=True (see UNDO_OPTIONS) and pass it to
install_editor_shortcuts().
"""

from contextlib import contextmanager
from tkinter import TclError

UNDO_OPTIONS = {"undo": True, "autoseparators": True, "maxundo": -1}

_SHIFT_MASK = 0x0001


@contextmanager
def single_undo_step(textbox):
    """Group every edit made inside the block into one Ctrl+Z step.

    Without this, a delete followed by an insert is recorded as two steps,
    so the first Ctrl+Z would leave the editor empty.
    """
    textbox.edit_separator()
    textbox.configure(autoseparators=False)
    try:
        yield
    finally:
        textbox.configure(autoseparators=True)
        textbox.edit_separator()


def replace_text(textbox, new_text: str) -> None:
    """Replace the editor's whole content, as one undoable step. Does
    nothing when the content is already new_text, so that no empty step is
    added to the undo history."""
    if textbox.get("1.0", "end-1c") == new_text:
        return
    with single_undo_step(textbox):
        textbox.delete("1.0", "end")
        textbox.insert("1.0", new_text)


def install_editor_shortcuts(textbox, on_change=None) -> None:
    """Bind the standard editing shortcuts to a CTkTextbox.

    on_change, if given, is called after a shortcut has changed the text
    (to refresh syntax highlighting, for instance). Every handler returns
    "break" so tkinter's own class binding does not also run.
    """

    def changed():
        textbox.see("insert")
        if on_change:
            on_change()

    def select_all(_event=None):
        textbox.tag_add("sel", "1.0", "end-1c")
        textbox.mark_set("insert", "end-1c")
        return "break"

    def step(edit_operation):
        try:
            edit_operation()
        except TclError:
            pass  # nothing left to undo / redo
        else:
            textbox.tag_remove("sel", "1.0", "end")
            changed()
        return "break"

    def undo(_event=None):
        return step(textbox.edit_undo)

    def redo(_event=None):
        return step(textbox.edit_redo)

    def z_key(event):
        # Decide from the Shift key, not from the letter's case: with Caps
        # Lock on, plain Ctrl+Z arrives as a capital "Z".
        return redo() if event.state & _SHIFT_MASK else undo()

    def paste(_event=None):
        try:
            clipboard = textbox.clipboard_get()
        except TclError:
            return "break"  # empty clipboard, or it does not hold text
        with single_undo_step(textbox):
            if textbox.tag_ranges("sel"):
                textbox.mark_set("insert", "sel.first")
                textbox.delete("sel.first", "sel.last")
            textbox.insert("insert", clipboard)
        changed()
        return "break"

    def keypad(virtual_event):
        def handler(_event):
            textbox._textbox.event_generate(virtual_event)
            return "break"

        return handler

    def word_boundary(_event):
        # Tk records an uninterrupted run of typing as one undo step, so a
        # single Ctrl+Z could wipe a whole query. Start a new step at each
        # word; returning None lets the character be typed as usual.
        textbox.edit_separator()

    for sequence in ("<space>", "<Return>"):
        textbox.bind(sequence, word_boundary)
    for sequence in ("<Control-a>", "<Control-A>"):
        textbox.bind(sequence, select_all)
    for sequence in ("<Control-z>", "<Control-Z>"):
        textbox.bind(sequence, z_key)
    for sequence in ("<Control-y>", "<Control-Y>"):
        textbox.bind(sequence, redo)
    textbox.bind("<<Paste>>", paste)
    for key, virtual_event in (
        ("<KP_Home>", "<<LineStart>>"),
        ("<KP_End>", "<<LineEnd>>"),
        ("<Shift-KP_Home>", "<<SelectLineStart>>"),
        ("<Shift-KP_End>", "<<SelectLineEnd>>"),
    ):
        textbox.bind(key, keypad(virtual_event))
