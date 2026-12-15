import tkinter

import customtkinter as ctk


from typing import Any

from app.gui.base_frame import BaseFrame


class TabButton(BaseFrame):
    def __init__(
        self,
        master: Any = None,
        title: str = "",
        index: int = 0,
        content_frame: Any = None,
        **kwargs,
    ):
        super().__init__(master, **kwargs)
        self.title = title
        self.dirty = False
        self.index = index
        self.content_frame = content_frame
        self.on_rename_closed = None  # called when the rename popup closes
        self.tab_button: ctk.CTkButton = ...
        self.pack_propagate(False)
        self.add_children_widgets()
        self._idle_color = self.cget("fg_color")

    def add_children_widgets(self):
        # Main tab button with left-aligned text
        self.tab_button = ctk.CTkButton(
            self,
            text=self.__label(),
            font=("Arial", 15),
            fg_color="transparent",
            text_color=("black", "white"),
            hover_color=("#cdcdcd", "#444444"),
            corner_radius=8,
            anchor="w",  # Align text to the left (west)
        )
        self.delete_button = ctk.CTkButton(
            self,
            text="x",
            width=30,
            fg_color=("#ff2b1c", "#cc1616"),
            hover_color="#991010",
        )
        # "..." button
        self.menu_button = ctk.CTkButton(
            self, text="✎", width=30, command=self.open_rename_popup
        )
        self.up_button = ctk.CTkButton(
            self,
            text="↑",
            width=30,
        )

        # Down button
        self.down_button = ctk.CTkButton(
            self,
            text="↓",
            width=30,
        )

        self.tab_button.pack(side="left", fill="both", expand=True, padx=5)
        self.delete_button.pack(side="right", padx=5)
        self.menu_button.pack(side="right", padx=5)
        self.up_button.pack(side="right", padx=5)
        self.down_button.pack(side="right", padx=5)

    def open_rename_popup(self):
        popup = ctk.CTkToplevel(self)
        popup.title("Rename Tab")
        popup.geometry("300x150")

        entry_label = ctk.CTkLabel(popup, text="Enter new tab name:")
        entry_label.pack(pady=(20, 5))

        title_entry = ctk.CTkEntry(popup, width=220)
        title_entry.pack(pady=5)
        title_entry.insert(0, self.title)

        def confirm(_event=None):
            self.rename_tab(title_entry.get(), popup)

        save_button = ctk.CTkButton(popup, text="Rename", command=confirm)
        save_button.pack(pady=10)
        title_entry.bind("<Return>", confirm)
        title_entry.bind("<Escape>", lambda _event: self.close_rename_popup(popup))
        popup.protocol("WM_DELETE_WINDOW", lambda: self.close_rename_popup(popup))

        def take_focus():
            # On Linux a window cannot grab input before it is on screen.
            if not popup.winfo_exists():
                return
            try:
                popup.grab_set()
            except tkinter.TclError:
                popup.after(50, take_focus)
                return
            title_entry.focus_set()
            title_entry.select_range(0, "end")

        popup.after(50, take_focus)

    def __label(self) -> str:
        max_characters = 18
        title = self.title
        if len(title) > max_characters:
            title = title[: max_characters - 3] + "..."
        return f"● {title}" if self.dirty else title

    def rename_tab(self, new_title: str, popup: ctk.CTkToplevel):
        """Rename the tab only; the query is saved with Save / Ctrl+S."""
        if new_title.strip():
            self.update_title_and_text(new_title.strip())
        self.close_rename_popup(popup)

    def close_rename_popup(self, popup: ctk.CTkToplevel):
        popup.destroy()
        if self.on_rename_closed:
            self.on_rename_closed()

    def update_title_and_text(self, new_title: str) -> None:
        self.title = new_title
        self.tab_button.configure(text=self.__label())

    def set_dirty(self, dirty: bool) -> None:
        """Show or hide the unsaved-changes dot."""
        if dirty != self.dirty:
            self.dirty = dirty
            self.tab_button.configure(text=self.__label())

    def set_active(self, active: bool) -> None:
        """Highlight the tab whose query is on screen."""
        self.configure(fg_color=("#b9d4f1", "#1f4e79") if active else self._idle_color)
