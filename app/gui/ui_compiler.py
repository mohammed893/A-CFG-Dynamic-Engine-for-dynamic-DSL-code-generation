import logging

import customtkinter as ctk

from app.gui.vertical_tab_view.vertical_tab_view import VerticalTabView
from app.core.logging_config import configure_logging

logger = logging.getLogger(__name__)

# Initialize customtkinter
ctk.set_appearance_mode("Dark")  # the app starts in dark mode; the switch turns it off
ctk.set_default_color_theme("blue")  # Themes: "blue" (default), "green", "dark-blue"


class UICompiler(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("QueryFlow")
        self.geometry("800x500")
        self.set_window_properties()
        self.add_children_widgets()
        self.vertical_tab_view.load_saved_queries()
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    def update_widgets_manual_theme(self):
        if self.vertical_tab_view.current_tab_index == -1:
            return
        mode = "dark" if self.theme_switch.get() == 1 else "light"

        current_tab_content = self.vertical_tab_view.tabs_contents[
            self.vertical_tab_view.current_tab_index
        ]
        current_tab_content.change_sql_textbox_theme(mode)
        current_tab_content.results_section.table_section.change_table_theme(mode)

    def add_children_widgets(self) -> None:
        # Create a top frame for controls (buttons and dropdown)
        self.top_frame = ctk.CTkFrame(self)
        self.toggle_button = ctk.CTkButton(
            self.top_frame, text="Collapse Tabs", command=self.toggle_tabs
        )
        # Add Tab button
        add_tab_button = ctk.CTkButton(
            self.top_frame, text="Add Tab", command=self.add_tab
        )
        # File buttons (Ctrl+O, Ctrl+S, Ctrl+Shift+S)
        file_buttons = [
            ctk.CTkButton(self.top_frame, text=text, width=90, command=command)
            for text, command in (
                ("Open", lambda: self.vertical_tab_view.open_query_dialog()),
                ("Save", lambda: self.vertical_tab_view.save_current()),
                ("Save As", lambda: self.vertical_tab_view.save_current(save_as=True)),
            )
        ]
        # Theme toggle switch
        self.theme_switch = ctk.CTkSwitch(
            self.top_frame, text="Dark Mode", command=self.toggle_theme
        )
        # Show the switch in the position matching the mode already active.
        if ctk.get_appearance_mode() == "Dark":
            self.theme_switch.select()
        self.top_frame.pack(
            side="top", fill="x", padx=20, pady=5
        )  # Full width of the window
        self.toggle_button.pack(side="left", padx=10, pady=5)
        add_tab_button.pack(side="left", padx=5, pady=5)
        for button in file_buttons:
            button.pack(side="left", padx=5, pady=5)
        self.theme_switch.pack(side="left", padx=10, pady=5)

        # Create a vertical tab view for queries
        self.vertical_tab_view = VerticalTabView(self)
        self.vertical_tab_view.pack(fill="both", expand=True, padx=20, pady=10)
        self.vertical_tab_view.bind_shortcuts(self)

    def set_window_properties(self) -> None:
        """
        Set window properties including app icon for different operating systems.

        Handles icon setting for Windows and Linux with improved error handling.
        """
        import platform

        try:
            icon_path = "./app/gui/Assets/icon.ico"

            # Windows-specific icon setting
            if platform.system() == "Windows":
                try:
                    from ctypes import windll
                    windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                        "QueryFlow Desktop App.1.0"
                    )
                    self.iconbitmap(icon_path)
                except Exception as e:
                    logger.warning(f"Windows icon setting failed: {e}")

            # Linux-specific icon setting
            elif platform.system() == "Linux":
                try:
                    # Use PIL for better image handling
                    from PIL import Image, ImageTk

                    # Open image with PIL to handle potential file format issues
                    icon_image = Image.open(icon_path)

                    # Convert to PhotoImage
                    photo_icon = ImageTk.PhotoImage(icon_image)

                    # Set window icon
                    self.wm_iconphoto(True, photo_icon)
                except ImportError:
                    logger.warning("PIL (Pillow) library is required for Linux icon setting. Install with 'pip install pillow'")
                except FileNotFoundError:
                    logger.warning(f"Icon file not found: {icon_path}")
                except Exception as e:
                    logger.warning(f"Linux icon setting failed: {e}")

            # macOS support
            elif platform.system() == "Darwin":
                logger.info("macOS icon setting not implemented")

        except Exception:
            logger.exception("Unexpected error in set_window_properties")

    def add_tab(self):
        self.vertical_tab_view.add_tab()

    def toggle_tabs(self):
        self.vertical_tab_view.toggle_tabs()
        self.toggle_button.configure(
            text="Collapse Tabs" if self.vertical_tab_view.tabs_visible else "Show Tabs"
        )

    def on_close(self):
        if self.vertical_tab_view.confirm_exit():
            self.destroy()

    def toggle_theme(self):
        current_mode = ctk.get_appearance_mode()
        new_mode = "Dark" if current_mode == "Light" else "Light"
        ctk.set_appearance_mode(new_mode)
        self.update_widgets_manual_theme()


if __name__ == "__main__":
    configure_logging()
    app = UICompiler()
    app.mainloop()
