import logging
import os
import sys
import threading

logger = logging.getLogger(__name__)


# Add AI Assistant to path. This is optional: the ai_assistant package pulls
# in heavy deps (langchain, chroma, playwright) that aren't required to run
# the core DSL engine, so a missing/broken install there must not crash the
# whole GUI at import time.
try:
    from ai_assistant.GEEQueryAssistant import GEEQueryAssistant
except ImportError:
    GEEQueryAssistant = None

from typing import Any
import customtkinter as ctk

from app.gui.base_frame import BaseFrame


from app.core.result_monad import Success
from app.etl.controllers import compile_to_python, execute_python_code
from app.gui.error_frame.error_frame import ErrorFrame

from app.gui.results_frame.results_frame import ResultsFrame
from app.gui.vertical_tab_view.sql_textbox_colorizer import Colorizer
from app.gui.vertical_tab_view.editor_keys import (
    UNDO_OPTIONS,
    install_editor_shortcuts,
    replace_text,
)
from app.gui.vertical_tab_view.query_format import format_query
from app.gui.vertical_tab_view.query_files import read_text_file, write_query_file
from app.gui.vertical_tab_view.gee_metadata import extract_gee_metadata
from app.core.error_hints import explain_empty_gee
from app.gui.vertical_tab_view import query_edits
from app.gui.vertical_tab_view.completion_popup import EditorCompletion
from app.core.gee_path import Circle, Polygon
from tkinter import filedialog, messagebox
import csv


_AREA_NAME_KEYS = {"name", "area", "area name", "areaname", "site", "place", "location", "title", "id"}
_AREA_LON_KEYS = {"longitude", "lon", "lng", "long", "x"}
_AREA_LAT_KEYS = {"latitude", "lat", "y"}


def _to_float(text):
    value = str(text).strip().replace(" ", "")
    if "," in value and "." not in value:
        value = value.replace(",", ".")  # decimal comma, e.g. 30,40
    return float(value)


def parse_areas_csv(file_path):
    """
    Read an areas CSV. Returns (areas, skipped_messages).
    areas = {name: {"longitude": float, "latitude": float}}
    Three or more rows sharing a name are the corners of one polygon; that
    area then also has "points": [(lon, lat), ...] and its coordinates are
    their average.
    Accepts , ; tab or | separators, any capitalisation, and the column names
    name / longitude / latitude (also lon, lng, lat, ...). The name column is optional.
    Raises ValueError with a plain-English message if the file cannot be used.
    """
    text = read_text_file(file_path)
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        raise ValueError("The file is empty.")
    delimiter = max(",;\t|", key=lambda d: lines[0].count(d))
    if lines[0].count(delimiter) == 0:
        delimiter = ","
    rows = list(csv.reader(lines, delimiter=delimiter))
    header = [h.strip().strip("\ufeff").lower() for h in rows[0]]

    def find(keys):
        for i, h in enumerate(header):
            if h in keys:
                return i
        return None

    i_lon, i_lat, i_name = find(_AREA_LON_KEYS), find(_AREA_LAT_KEYS), find(_AREA_NAME_KEYS)
    if i_lon is None or i_lat is None:
        raise ValueError(
            "Could not find the longitude and latitude columns.\n\n"
            "The first row of the file must contain column names such as:\n"
            "name,longitude,latitude\n\n"
            "Columns found: " + ", ".join(h or "(blank)" for h in header)
        )

    rows_read, skipped = [], []  # rows_read: (name or "", lon, lat)
    for line_no, row in enumerate(rows[1:], start=2):
        try:
            lon = _to_float(row[i_lon])
            lat = _to_float(row[i_lat])
        except (ValueError, IndexError):
            skipped.append(f"Row {line_no}: longitude or latitude is missing or is not a number")
            continue
        if not (-180 <= lon <= 180 and -90 <= lat <= 90):
            skipped.append(f"Row {line_no}: coordinates out of range (are longitude and latitude swapped?)")
            continue
        name = row[i_name].strip() if i_name is not None and i_name < len(row) else ""
        rows_read.append((name, lon, lat))

    by_name = {}
    for name, lon, lat in rows_read:
        by_name.setdefault(name, []).append((lon, lat))

    areas = {}

    def add(name, info):
        name = name or f"Area {len(areas) + 1}"
        base, n = name, 2
        while name in areas:
            name, n = f"{base} ({n})", n + 1
        areas[name] = info

    for name, lon, lat in rows_read:
        points = by_name[name]
        if name and len(set(points)) >= 3:
            if name not in areas:
                add(name, {
                    "longitude": sum(p[0] for p in points) / len(points),
                    "latitude": sum(p[1] for p in points) / len(points),
                    "points": points,
                })
        else:
            add(name, {"longitude": lon, "latitude": lat})
    if not areas:
        raise ValueError("No usable rows were found.\n\n" + "\n".join(skipped[:8]))
    return areas, skipped


#: label in the dropdown -> (dataset id, start and end date of a sample query)
SATELLITES = {
    "ERA5 Daily (to Jul 2020)": ("ECMWF/ERA5/DAILY", "2020-01-01", "2020-01-31"),
    "ERA5 Land Daily": ("ECMWF/ERA5_LAND/DAILY_AGGR", "2024-01-01", "2024-01-31"),
    "Sentinel-2": ("COPERNICUS/S2_SR_HARMONIZED", "2024-01-01", "2024-01-31"),
    "Landsat 8": ("LANDSAT/LC08/C02/T1_L2", "2024-01-01", "2024-01-31"),
    "SMAP (Dec 2023 on)": ("NASA/SMAP/SPL3SMP_E/006", "2024-01-01", "2024-01-31"),
    "SMAP (to Dec 2023)": ("NASA/SMAP/SPL3SMP_E/005", "2023-01-01", "2023-01-31"),
    "CHIRPS": ("UCSB-CHG/CHIRPS/DAILY", "2024-01-01", "2024-01-31"),
}

DEFAULT_RADIUS_M = "5000"


class TabContent(BaseFrame):
    def __init__(self, master: Any = None, **kwargs):
        super().__init__(master, **kwargs)
        # The file this tab's query is saved in (None until saved or opened),
        # its content at that moment, and who to tell when that changes.
        self.file_path = None
        self.saved_text = ""
        self.on_state_change = None
        self.add_children_widget()

        self.sql_textbox_theme = ctk.get_appearance_mode().lower()
        if self.sql_textbox_theme == "dark":
            self.change_sql_textbox_theme("dark")
        else:
            self.sql_textbox_theme = "light"
        
        # Store the last executed SQL query
        self.last_sql_query = ""

    def add_children_widget(self):
        self.sql_textbox = ctk.CTkTextbox(
            self,
            fg_color=("#ffffff", "#1e1e1e"),
            font=("Consolas", 24),
            **UNDO_OPTIONS,
        )
        self._syntax_highlight_after_id = None
        self.sql_textbox.bind("<KeyRelease>", self._on_sql_textbox_key_release)
        install_editor_shortcuts(
            self.sql_textbox, on_change=self._apply_syntax_highlight
        )
        self.completion = EditorCompletion(
            self.sql_textbox, on_change=self._apply_syntax_highlight
        )
        self.sql_textbox.bind("<<Modified>>", self._on_text_modified)

        # Satellite selector frame
        self.satellite_frame = ctk.CTkFrame(self, fg_color="transparent")

        self.satellite_label = ctk.CTkLabel(
            self.satellite_frame,
            text="Satellite:",
            font=("Consolas", 14, "bold")
        )

        self.satellite_dropdown = ctk.CTkComboBox(
            self.satellite_frame,
            values=list(SATELLITES),
            command=self.on_satellite_selected,
            width=220,
            state="readonly",
        )
        self.satellite_dropdown.set("Select Satellite...")

        self.satellite_id_label = ctk.CTkLabel(
            self.satellite_frame,
            text="",
            font=("Consolas", 12),
            text_color=("gray40", "gray60")
        )

        self.insert_satellite_btn = ctk.CTkButton(
            self.satellite_frame,
            text="Insert into Query",
            command=self.insert_satellite_into_query,
            width=140,
            height=28,
            font=("Consolas", 12),
        )

        # Area selector frame
        self.area_frame = ctk.CTkFrame(self, fg_color="transparent")

        self.area_label = ctk.CTkLabel(
            self.area_frame,
            text="Area:",
            font=("Consolas", 14, "bold")
        )

        self.load_areas_btn = ctk.CTkButton(
            self.area_frame,
            text="Load Areas CSV",
            command=self.load_areas_csv,
            width=130,
            height=28,
            font=("Consolas", 12),
        )

        self.area_dropdown = ctk.CTkComboBox(
            self.area_frame,
            values=["No areas loaded..."],
            width=200,
            state="readonly",
        )
        self.area_dropdown.set("No areas loaded...")

        self.area_mode = ctk.CTkSegmentedButton(
            self.area_frame,
            values=["Circle", "Polygon"],
            width=150,
        )
        self.area_mode.set("Polygon")

        # Circle radius; for Polygon mode on a single-point area, half the
        # side of the square drawn around it.
        self.radius_label = ctk.CTkLabel(
            self.area_frame, text="Radius (m):", font=("Consolas", 12)
        )
        self.radius_entry = ctk.CTkEntry(self.area_frame, width=70, height=28)
        self.radius_entry.insert(0, DEFAULT_RADIUS_M)

        self.insert_area_btn = ctk.CTkButton(
            self.area_frame,
            text="Insert Area",
            command=self.insert_area_into_query,
            width=110,
            height=28,
            font=("Consolas", 12),
        )

        # Store loaded areas data
        self.areas_data = {}

        # Button Frame
        self.btn_frame = ctk.CTkFrame(self, height=40, fg_color="transparent")

        # Execute Button
        self.execute_btn = ctk.CTkButton(
            self.btn_frame,
            text="Execute",
            command=self.execute_python,
            width=80,
            fg_color="#51ab46",
            hover_color="#387731",
        )

        # Compile Button
        self.run_btn = ctk.CTkButton(
            self.btn_frame,
            text="Compile",
            command=self.compile_sql,
            width=80,
        )

        self.results_section = ResultsFrame(self)
        self.error_section = ErrorFrame(
            self,
            border_width=4,
            fg_color=("#f9f9fa", "#1d1e1e"),
            border_color=("#cfcfcf", "#333333"),
            height=50,
        )

        # Pack satellite frame
        self.satellite_frame.pack(fill="x", padx=10, pady=(5, 0))
        self.satellite_label.pack(side="left", padx=5)
        self.satellite_dropdown.pack(side="left", padx=5)
        self.insert_satellite_btn.pack(side="left", padx=5)
        # after the button, so the button does not move when the id appears
        self.satellite_id_label.pack(side="left", padx=5)

        # Pack area frame
        self.area_frame.pack(fill="x", padx=10, pady=(2, 0))
        self.area_label.pack(side="left", padx=5)
        self.load_areas_btn.pack(side="left", padx=5)
        self.area_dropdown.pack(side="left", padx=5)
        self.area_mode.pack(side="left", padx=5)
        self.radius_label.pack(side="left", padx=(5, 2))
        self.radius_entry.pack(side="left", padx=(0, 5))
        self.insert_area_btn.pack(side="left", padx=5)

        # Pack rest
        self.sql_textbox.pack(fill="both", expand=True, padx=10, pady=5)
        self.btn_frame.pack(fill="x", pady=5, padx=10)
        self.execute_btn.pack(side="left", padx=5)
        self.run_btn.pack(side="left", padx=5)
        self.results_section.pack(fill="both", expand=True, pady=5, padx=10)
        self.results_section.pack_propagate(False)
        self.error_section.pack(fill="x", pady=5, padx=10)
        self.error_section.pack_propagate(False)

    def execute_python(self):
        # Fetch Python code from the text box
        python_code = self.results_section.python_section.code_textbox.get(
            "1.0", "end-1c"
        ).strip()
        if not python_code:
            self.results_section.python_section.clear_code()
            self.results_section.table_section.clear_table()
            self.error_section.clear_error()
            return

        # execute_python_code() runs the generated pandas/GEE code, which can
        # take anywhere from milliseconds to many seconds (large CSVs, remote
        # GEE calls, CV folder scans). Running it directly here would block
        # Tkinter's single-threaded event loop for that whole time, freezing
        # the entire GUI (no repaint, no window-close, nothing). So the work
        # itself happens on a background thread, and only the final UI
        # update is marshaled back onto the main thread via self.after(0, ...),
        # which is the only thread-safe way to touch Tkinter widgets.
        self.execute_btn.configure(state="disabled", text="Running...")

        def run_in_background():
            execution_result = execute_python_code(python_code)
            self.after(
                0, lambda: self._on_execute_finished(execution_result, python_code)
            )

        threading.Thread(target=run_in_background, daemon=True).start()

    def _on_execute_finished(self, execution_result, python_code=""):
        # This runs back on the main thread (via self.after above). The frame
        # may have been destroyed (e.g. the user switched/closed tabs) while
        # the background execution was still running, so guard against
        # updating widgets that no longer exist.
        if not self.winfo_exists():
            return
        self.execute_btn.configure(state="normal", text="Execute")

        if isinstance(execution_result, Success):
            # Execution succeeded; display Python code and DataFrame results
            data_frame = execution_result.unwrap()
            self.error_section.clear_error()
            if data_frame is None:  # INSERT writes and returns no table
                self.results_section.table_section.clear_table()
                return
            self.results_section.table_section.set_table(data_frame)

            # Extract and store GEE metadata if this was a GEE query
            gee_metadata = extract_gee_metadata(python_code)
            self.results_section.table_section.set_gee_metadata(gee_metadata)
            if gee_metadata and data_frame.empty:
                what, check = explain_empty_gee(gee_metadata)
                self.error_section.set_error(f"{what}\n{check}")
        else:
            # Execution failed; display Python code and error in DataFrame section
            execution_error = execution_result.unwrap_error()
            technical = (
                f"Python Execution Error:\n{execution_error.message}\n"
                f"Traceback:\n{execution_error.code}"
            )
            explanation = getattr(execution_error, "explanation", None)
            if explanation:
                error_message = f"{explanation[0]}\n{explanation[1]}\n\nTechnical details:\n{technical}"
            else:
                error_message = technical
            self.results_section.table_section.clear_table()
            self.error_section.set_error(error_message)

    def compile_sql(self):
        # Fetch SQL code from the text box
        sql_query = self.sql_textbox.get("1.0", "end-1c").strip()
        sql_query = format_query(sql_query)
        # Store the SQL query for later use
        self.last_sql_query = sql_query
        
        # Show the tidied query, as a single step Ctrl+Z can undo
        replace_text(self.sql_textbox, sql_query)
        Colorizer.highlight_syntax(self.sql_textbox, self.sql_textbox_theme)
        if not sql_query:
            self.results_section.python_section.clear_code()
            self.results_section.table_section.clear_table()
            self.error_section.clear_error()
            return

        # Step 1: Compile SQL code to Python
        compilation_result = compile_to_python(sql_query)

        if isinstance(compilation_result, Success):
            python_code = compilation_result.unwrap()
            self.results_section.python_section.set_code(python_code)
            self.error_section.clear_error()
        else:
            # Compilation failed; display error in the Python Code section
            compilation_error = compilation_result.unwrap_error()
            error_message = f"SQL Compilation Error:\n{compilation_error}"
            self.results_section.python_section.clear_code()
            self.error_section.set_error(error_message)
        self.results_section.table_section.clear_table()

    def copy_to_clipboard(self, text: str):
        # Copy the provided text to the clipboard
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update()

    def query_text(self) -> str:
        return self.sql_textbox.get("1.0", "end-1c")

    def is_dirty(self) -> bool:
        """True when closing this tab would lose something."""
        if self.file_path is None:
            return bool(self.query_text().strip())
        return self.query_text() != self.saved_text

    def is_pristine(self) -> bool:
        """An empty tab that was never saved: safe to load a file into."""
        return self.file_path is None and not self.query_text().strip()

    def load_query(self, file_path: str, text: str) -> None:
        """Show the content of an opened file, discarding old results."""
        self.sql_textbox.delete("1.0", "end")
        self.sql_textbox.insert("1.0", text)
        self.sql_textbox.edit_reset()  # Ctrl+Z must not empty an opened file
        self.file_path = file_path
        self.saved_text = self.query_text()
        self.last_sql_query = ""
        self.results_section.python_section.clear_code()
        self.results_section.table_section.clear_table()
        self.error_section.clear_error()
        self._apply_syntax_highlight()
        self._notify_state_change()

    def save_query(self, file_path: str) -> None:
        text = self.query_text()
        write_query_file(file_path, text)
        self.file_path = file_path
        self.saved_text = text
        self._notify_state_change()

    def _notify_state_change(self) -> None:
        if self.on_state_change:
            self.on_state_change()

    def _on_text_modified(self, _event=None) -> None:
        # Tk raises <<Modified>> once, until the flag is reset (which raises
        # it again, with the flag off).
        if self.sql_textbox.edit_modified():
            self.sql_textbox.edit_modified(False)
            self._notify_state_change()

    def _on_sql_textbox_key_release(self, _event) -> None:
        """Debounce syntax highlighting to keep the editor responsive while
        typing, instead of re-running the full regex-based highlight pass on
        every keystroke (same 75ms pattern as AutocompleteTextbox in
        autocomplete_widget.py; code-quality scan, item 3/12)."""
        if self._syntax_highlight_after_id:
            self.sql_textbox.after_cancel(self._syntax_highlight_after_id)
        self._syntax_highlight_after_id = self.sql_textbox.after(
            75, self._apply_syntax_highlight
        )

    def _apply_syntax_highlight(self) -> None:
        self._syntax_highlight_after_id = None
        Colorizer.highlight_syntax(self.sql_textbox, self.sql_textbox_theme)

    def change_sql_textbox_theme(self, theme: str) -> None:
        self.sql_textbox_theme = theme
        Colorizer.highlight_syntax(self.sql_textbox, theme)

    def on_satellite_selected(self, selected_name):
        dataset_id = SATELLITES.get(selected_name, ("",))[0]
        self.satellite_id_label.configure(text=dataset_id)

    def _cursor_offset(self) -> int:
        return len(self.sql_textbox.get("1.0", "insert"))

    def _apply_query_edit(self, new_query: str, cursor: int) -> None:
        """Show a button's change to the query as one undoable step."""
        replace_text(self.sql_textbox, new_query)
        self.sql_textbox.mark_set("insert", f"1.0 + {cursor} chars")
        self.sql_textbox.see("insert")
        self._apply_syntax_highlight()
        self.sql_textbox.focus_set()

    def insert_satellite_into_query(self):
        selected = SATELLITES.get(self.satellite_dropdown.get())
        if not selected:
            messagebox.showinfo("Insert into Query", "Choose a satellite from the list first.")
            return
        dataset_id, start, end = selected
        query, cursor = self.query_text(), self._cursor_offset()
        try:
            edited = query_edits.set_dataset(query, cursor, dataset_id)
        except query_edits.AmbiguousSource as error:
            messagebox.showinfo("Insert into Query", str(error))
            return
        if edited is None and not query.strip():
            edited = query_edits.with_template(query, cursor, dataset_id, start, end)
        if edited is None:  # no Earth Engine source yet: paste the id itself
            edited = (
                query[:cursor] + dataset_id + query[cursor:],
                cursor + len(dataset_id),
            )
        self._apply_query_edit(*edited)

    def load_areas_csv(self):
        file_path = filedialog.askopenfilename(
            title="Select Areas CSV File",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")]
        )
        if not file_path:
            return
        try:
            areas, skipped = parse_areas_csv(file_path)
        except Exception as e:
            messagebox.showerror("Load Areas CSV", str(e))
            return
        self.areas_data = areas
        names = list(areas.keys())
        self.area_dropdown.configure(values=names)
        self.area_dropdown.set(names[0])
        message = f"Loaded {len(names)} area(s)."
        polygons = sum("points" in area for area in areas.values())
        if polygons:
            message += f"\nPolygons built from rows that share a name: {polygons}."
        if skipped:
            message += "\n\nSkipped rows:\n" + "\n".join(skipped[:8])
        messagebox.showinfo("Load Areas CSV", message)

    def _shape_for(self, area):
        """The Circle or Polygon the current settings describe for an area."""
        if self.area_mode.get() == "Polygon" and "points" in area:
            return Polygon(tuple(area["points"]))
        try:
            radius = _to_float(self.radius_entry.get())
        except ValueError:
            radius = 0
        if not radius > 0:
            raise ValueError("Radius (m) must be a positive number of metres.")
        if self.area_mode.get() == "Circle":
            return Circle(area["longitude"], area["latitude"], radius)
        return query_edits.square_around(area["longitude"], area["latitude"], radius)

    def insert_area_into_query(self):
        selected = self.area_dropdown.get()
        area = self.areas_data.get(selected)
        if not area:
            messagebox.showinfo(
                "Insert Area",
                "Click 'Load Areas CSV' first, then choose an area from the list."
            )
            return
        try:
            shape = self._shape_for(area)
        except ValueError as error:
            messagebox.showerror("Insert Area", str(error))
            return
        number = list(self.areas_data).index(selected) + 1
        name = query_edits.area_identifier(selected, number)
        new_query, cursor, changed = query_edits.set_area(
            self.query_text(), self._cursor_offset(), name, shape
        )
        self._apply_query_edit(new_query, cursor)
        if not changed:
            messagebox.showinfo(
                "Insert Area",
                f"Added the definition of '{name}'. Write AREA({name}) inside a "
                "{gee:...} source to use it.",
            )
