"""
The autocomplete list of the query editor.

A plain tk.Listbox laid over the window just below the word being typed. The
keyboard stays in the editor: the list takes Up/Down, Tab/Enter and Escape
only while it is open, and Ctrl+Space opens it on demand.
"""

import tkinter as tk

import customtkinter as ctk

from app.etl.autoComplete.completion import complete
from app.gui.vertical_tab_view.editor_keys import single_undo_step

VISIBLE_ROWS = 8

#: after one of these the list opens by itself, before any letter is typed
_OPENERS = "{:|.[(/"

_MODIFIERS = {
    "Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R",
    "Caps_Lock", "Num_Lock", "Super_L", "Super_R", "ISO_Level3_Shift",
}

_COLOURS = {
    "Dark": {"bg": "#252526", "fg": "#D4D4D4", "selectbackground": "#094771",
             "selectforeground": "#FFFFFF", "border": "#454545"},
    "Light": {"bg": "#FFFFFF", "fg": "#1E1E1E", "selectbackground": "#0060C0",
              "selectforeground": "#FFFFFF", "border": "#BBBBBB"},
}


class EditorCompletion:
    def __init__(self, textbox, on_change=None):
        self.textbox = textbox
        self.on_change = on_change
        self.text = textbox._textbox  # the tk.Text inside the CTkTextbox
        self.items = []
        self._start = None
        self._frame = None
        self.listbox = None
        self._pending = None

        # A binding tag of our own, ahead of the widget's, so an open list can
        # take Enter/Tab before they reach the text.
        tag = f"Completion{self.text}"
        self.text.bindtags((tag, *self.text.bindtags()))
        for sequence, handler in (
            ("<KeyPress>", self._on_key),
            ("<Control-space>", self._on_ctrl_space),
            ("<ButtonPress>", lambda _e: self.hide()),
            ("<MouseWheel>", lambda _e: self.hide()),
            # The textbox resizes itself when its scrollbar comes and goes,
            # so follow the text rather than close.
            ("<Configure>", lambda _e: self._place()),
            ("<FocusOut>", lambda _e: self.text.after(150, self._hide_if_focus_left)),
            ("<Destroy>", lambda _e: self._destroy()),
        ):
            self.text.bind_class(tag, sequence, handler)

    @property
    def is_open(self) -> bool:
        return self._frame is not None and bool(self._frame.winfo_manager())

    # ----- keys ----------------------------------------------------------

    def _on_key(self, event):
        key = event.keysym
        if self.is_open:
            if key in ("Up", "Down"):
                self._move(-1 if key == "Up" else 1)
                return "break"
            if key in ("Tab", "Return", "KP_Enter"):
                self.accept()
                return "break"
            if key == "Escape":
                self.hide()
                return "break"
        if key in _MODIFIERS:
            return None
        char = event.char
        if char and char.isprintable() and (char.isalnum() or char in _OPENERS + "_"):
            self._schedule()
        elif key == "BackSpace" and self.is_open:
            self._schedule()
        else:
            self.hide()
        return None

    def _on_ctrl_space(self, _event):
        self.refresh(forced=True)
        return "break"

    def _schedule(self) -> None:
        # The key has not reached the text yet, and typing is faster than
        # the list needs to be.
        if self._pending:
            self.text.after_cancel(self._pending)
        self._pending = self.text.after(40, self.refresh)

    # ----- the list -----------------------------------------------------

    def refresh(self, forced: bool = False) -> None:
        self._pending = None
        if self.text.tag_ranges("sel"):
            self.hide()
            return
        query = self.textbox.get("1.0", "end-1c")
        cursor = len(self.textbox.get("1.0", "insert"))
        start, items = complete(query, cursor)
        opener = cursor > 0 and query[cursor - 1] in _OPENERS
        if not items or (start == cursor and not forced and not opener):
            self.hide()
            return
        self.items = items
        self._start = self.text.index(f"insert - {cursor - start} chars")
        self._show()

    def _build(self) -> None:
        self._frame = tk.Frame(self.text.winfo_toplevel(), borderwidth=1)
        self.listbox = tk.Listbox(
            self._frame,
            activestyle="none",
            borderwidth=0,
            highlightthickness=0,
            exportselection=False,
            takefocus=0,
        )
        self.listbox.pack()
        self.listbox.bind("<ButtonRelease-1>", self._on_click)

    def _show(self) -> None:
        if self._frame is None:
            self._build()
        colours = dict(_COLOURS[ctk.get_appearance_mode()])
        self._frame.configure(bg=colours.pop("border"))
        widest = max(len(item.label) for item in self.items)
        rows = [f" {item.label.ljust(widest)}   {item.kind} " for item in self.items]
        self.listbox.configure(
            font=self.text.cget("font"),
            height=min(len(rows), VISIBLE_ROWS),
            width=max(len(row) for row in rows),
            **colours,
        )
        self.listbox.delete(0, "end")
        self.listbox.insert("end", *rows)
        self._select(0)
        self._place(opening=True)

    def _place(self, opening: bool = False) -> None:
        """Put the list just below (or above) the word being typed."""
        if not (opening or self.is_open):
            return
        box = self.text.bbox(self._start) or self.text.bbox("insert")
        if not box:
            self.hide()
            return
        window = self.text.winfo_toplevel()
        self._frame.update_idletasks()
        width, height = self._frame.winfo_reqwidth(), self._frame.winfo_reqheight()
        x = self.text.winfo_rootx() - window.winfo_rootx() + box[0]
        y = self.text.winfo_rooty() - window.winfo_rooty() + box[1] + box[3]
        if y + height > window.winfo_height():  # no room below: go above
            y -= box[3] + height
        x = max(0, min(x, window.winfo_width() - width))
        self._frame.place(x=x, y=max(0, y))
        self._frame.lift()

    def _select(self, index: int) -> None:
        self.listbox.selection_clear(0, "end")
        self.listbox.selection_set(index)
        self.listbox.see(index)

    def _selected(self) -> int:
        chosen = self.listbox.curselection()
        return chosen[0] if chosen else 0

    def _move(self, step: int) -> None:
        self._select((self._selected() + step) % len(self.items))

    def _on_click(self, event):
        self.accept(self.listbox.nearest(event.y))
        self.text.focus_set()

    def accept(self, index: int = None) -> None:
        """Put a suggestion in place of the word being typed (one undo step)."""
        if not self.is_open:
            return
        item = self.items[self._selected() if index is None else index]
        with single_undo_step(self.textbox):
            self.text.delete(self._start, "insert")
            self.text.insert("insert", item.text)
        self.hide()
        self.text.see("insert")
        if self.on_change:
            self.on_change()
        if item.text[-1] in _OPENERS:  # "{csv:" -> offer the files at once
            self._schedule()

    def hide(self) -> None:
        if self._pending:
            self.text.after_cancel(self._pending)
            self._pending = None
        if self._frame is not None:
            self._frame.place_forget()

    def _hide_if_focus_left(self) -> None:
        try:
            focused = self.text.focus_get()
        except KeyError:  # focus is in a popup tkinter cannot name
            focused = None
        if focused is not self.text and focused is not self.listbox:
            self.hide()

    def _destroy(self) -> None:
        if self._frame is not None:
            self._frame.destroy()
            self._frame = self.listbox = None
