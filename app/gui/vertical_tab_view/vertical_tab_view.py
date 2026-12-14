import os
from tkinter import filedialog, messagebox
from typing import Any
import customtkinter as ctk

from app.gui.base_frame import BaseFrame
from app.gui.vertical_tab_view.query_files import (
    EXTENSION,
    FILE_TYPES,
    default_filename,
    read_query_file,
    save_directory,
)
from app.gui.vertical_tab_view.content_frame import TabContent
from app.gui.vertical_tab_view.tab_button import TabButton


# Initialize customtkinter
ctk.set_appearance_mode("dark")  # Modes: "System" (default), "Dark", "Light"
ctk.set_default_color_theme("blue")  # Themes: "blue" (default), "green", "dark-blue"


class VerticalTabView(BaseFrame):
    def __init__(self, master: Any = None, **kwargs):
        super().__init__(master, **kwargs)

        self.tabs_buttons = list[TabButton]()
        self.tabs_contents = list[TabContent]()

        # Scrollable frame for tabs buttons
        self.tabs_buttons_frame = ctk.CTkScrollableFrame(self, width=350, height=350)
        self.tabs_buttons_frame.pack(side="left", fill="y", padx=10, pady=10)

        # Create a frame to display the activated tab's content next to the tab buttons
        self.content_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.content_frame.pack(side="left", fill="both", expand=True, padx=10, pady=10)
        self.current_tab_index = -1
        self.tabs_visible = True
        self._tab_counter = 0
        # Create the first tab by default
        self.add_tab()

    def update_indices(self):
        for i, button in enumerate(self.tabs_buttons, start=0):
            button.index = i

    def delete_tab(self, index: int):
        is_the_current_tab = self.current_tab_index == index
        button, content = self.tabs_buttons.pop(index), self.tabs_contents.pop(index)
        button.destroy()
        content.destroy()
        self.update_indices()
        tabs_length = len(self.tabs_buttons)
        if self.current_tab_index > index:
            self.current_tab_index -= 1
        elif tabs_length > 0 and is_the_current_tab:
            self.current_tab_index = -1
            if index == 0:
                self.show_tab(0)
            elif index == tabs_length:
                self.show_tab(tabs_length - 1)
            else:
                self.show_tab(index)
        elif tabs_length == 0:
            self.current_tab_index = -1

    def add_tab(self, title: str = None) -> TabContent:
        """Create a tab, switch to it and return its content."""
        if title is None:
            self._tab_counter += 1
            title = f"Query {self._tab_counter}"
        new_tab_button = TabButton(
            self.tabs_buttons_frame,
            height=50,
            corner_radius=8,
            title=title,
            index=len(self.tabs_buttons),
            content_frame=None,  # Will be set after creating content frame
        )
        new_tab_button.on_rename_closed = self.focus_editor
        new_tab_button.tab_button.configure(
            command=lambda: self.show_tab(new_tab_button.index)
        )
        new_tab_button.delete_button.configure(
            command=lambda: self.close_tab(new_tab_button.index)
        )
        new_tab_button.up_button.configure(
            command=lambda: self.move_tab(new_tab_button.index, -1)
        )
        new_tab_button.down_button.configure(
            command=lambda: self.move_tab(new_tab_button.index, 1)
        )
        new_content_frame = TabContent(self.content_frame, fg_color="transparent")
        new_content_frame.on_state_change = lambda: new_tab_button.set_dirty(
            new_content_frame.is_dirty()
        )
        self.bind_shortcuts(new_content_frame.sql_textbox)
        # Set the content frame reference in the tab button
        new_tab_button.content_frame = new_content_frame
        new_tab_button.pack(fill="x", pady=5, padx=5)
        new_tab_button.pack_propagate(False)  # Prevent resizing
        self.tabs_buttons.append(new_tab_button)
        self.tabs_contents.append(new_content_frame)
        self.show_tab(new_tab_button.index)
        return new_content_frame

    @property
    def current_tab(self):
        if self.current_tab_index < 0:
            return None
        return self.tabs_contents[self.current_tab_index]

    def show_tab(self, index: int):
        if index == self.current_tab_index:
            return
        # Hide the current tab contents and show the selected one
        if self.current_tab_index > -1:
            self.tabs_contents[self.current_tab_index].pack_forget()
        self.tabs_contents[index].pack(fill="both", expand=True)
        # Update current tab index
        self.current_tab_index = index
        for position, button in enumerate(self.tabs_buttons):
            button.set_active(position == index)
        self.focus_editor()

        current_tab_content = self.tabs_contents[self.current_tab_index]
        mode = ctk.get_appearance_mode().lower()
        if current_tab_content.sql_textbox_theme != mode:
            current_tab_content.change_sql_textbox_theme(mode)
        if current_tab_content.results_section.table_section.table_theme != mode:
            current_tab_content.results_section.table_section.change_table_theme(mode)

    def focus_editor(self) -> None:
        """Put the keyboard back in the visible editor. Without this, typing
        after a file dialog or a tab switch went nowhere until a click."""

        def focus():
            if self.current_tab is not None:
                self.current_tab.sql_textbox.focus_set()

        self.after_idle(focus)

    def toggle_tabs(self):
        # Collapse or expand the list of tabs
        if self.tabs_visible:
            self.tabs_buttons_frame.pack_forget()
        else:
            self.tabs_buttons_frame.pack(
                side="left", fill="y", padx=10, pady=10, before=self.content_frame
            )
        self.tabs_visible = not self.tabs_visible

    def move_tab(self, index, direction):
        tabs_length = len(self.tabs_buttons)
        if tabs_length == 1:
            return
        # to handle movements as circular list
        new_index = (index + direction) % tabs_length
        shown = self.current_tab

        # Move each button together with its content, then re-stack the
        # buttons, so a button can never end up driving another tab's query.
        for items in (self.tabs_buttons, self.tabs_contents):
            items[index], items[new_index] = items[new_index], items[index]
        self.update_indices()
        self.current_tab_index = self.tabs_contents.index(shown)
        for button in self.tabs_buttons:
            button.pack_forget()
        for button in self.tabs_buttons:
            button.pack(fill="x", pady=5, padx=5)

    # ----- saving, opening and closing ---------------------------------

    def bind_shortcuts(self, widget) -> None:
        """Ctrl+O open, Ctrl+S save, Ctrl+Shift+S save as, Ctrl+T new tab,
        Ctrl+W close tab. Bound on each editor as well as on the window:
        "break" stops the editor also treating Ctrl+O as "insert a line"."""

        def on(action):
            def handler(event):
                action(event)
                return "break"

            return handler

        actions = {
            "o": lambda _e: self.open_query_dialog(),
            # Shift decides, not the letter's case (Caps Lock).
            "s": lambda e: self.save_current(save_as=bool(e.state & 0x0001)),
            "t": lambda _e: self.add_tab(),
            "w": lambda _e: self.close_current(),
        }
        for letter, action in actions.items():
            widget.bind(f"<Control-{letter}>", on(action))
            widget.bind(f"<Control-{letter.upper()}>", on(action))

    def save_tab(self, index: int, save_as: bool = False) -> bool:
        """Save one tab's query, asking for a file name when it has none.
        Returns False if the user cancelled or the file could not be written."""
        button, content = self.tabs_buttons[index], self.tabs_contents[index]
        path = content.file_path
        if save_as or path is None:
            path = filedialog.asksaveasfilename(
                parent=self,
                title="Save Query",
                initialdir=os.path.dirname(path) if path else save_directory(),
                initialfile=os.path.basename(path)
                if path
                else default_filename(content.query_text(), button.title),
                defaultextension=EXTENSION,
                filetypes=FILE_TYPES,
            )
            self.focus_editor()
            if not path:
                return False
            path = os.path.abspath(path)
        try:
            content.save_query(path)
        except OSError as error:
            messagebox.showerror("Save Query", f"Could not save the file:\n{error}")
            return False
        # Another tab that had this file open no longer matches it.
        for other in self.tabs_contents:
            if other is not content and other.file_path == path:
                other.file_path = None
                other._notify_state_change()
        button.update_title_and_text(os.path.splitext(os.path.basename(path))[0])
        return True

    def save_current(self, save_as: bool = False) -> bool:
        if self.current_tab_index < 0:
            return False
        return self.save_tab(self.current_tab_index, save_as)

    def open_query_dialog(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="Open Query",
            initialdir=save_directory(),
            filetypes=FILE_TYPES,
        )
        self.focus_editor()
        if path:
            self.open_file(path)

    def open_file(self, path: str) -> bool:
        """Open a query file: switch to it if already open, else load it into
        the current tab if that is empty, else into a new tab."""
        path = os.path.abspath(path)
        for position, content in enumerate(self.tabs_contents):
            if content.file_path == path:
                self.show_tab(position)
                return True
        try:
            text = read_query_file(path)
        except OSError as error:
            messagebox.showerror("Open Query", f"Could not open the file:\n{error}")
            return False
        content = self.current_tab
        if content is None or not content.is_pristine():
            content = self.add_tab()
        content.load_query(path, text)
        title = os.path.splitext(os.path.basename(path))[0]
        self.tabs_buttons[self.current_tab_index].update_title_and_text(title)
        return True

    def close_tab(self, index: int) -> bool:
        """Close a tab, offering to save unsaved work first."""
        if self.tabs_contents[index].is_dirty():
            answer = messagebox.askyesnocancel(
                "Unsaved query",
                f"Save the changes to '{self.tabs_buttons[index].title}' "
                "before closing it?",
            )
            self.focus_editor()
            if answer is None or (answer and not self.save_tab(index)):
                return False
        self.delete_tab(index)
        if not self.tabs_buttons:
            self.add_tab()  # never leave the window without an editor
        return True

    def close_current(self) -> None:
        if self.current_tab_index >= 0:
            self.close_tab(self.current_tab_index)

    def confirm_exit(self) -> bool:
        """Offer to save before the window closes. False means stay open."""
        unsaved = [i for i, c in enumerate(self.tabs_contents) if c.is_dirty()]
        if not unsaved:
            return True
        answer = messagebox.askyesnocancel(
            "Unsaved queries",
            f"{len(unsaved)} tab(s) have unsaved changes. Save them before closing?",
        )
        if answer is None:
            return False
        if answer:
            for index in unsaved:
                self.show_tab(index)
                if not self.save_tab(index):
                    return False
        return True
