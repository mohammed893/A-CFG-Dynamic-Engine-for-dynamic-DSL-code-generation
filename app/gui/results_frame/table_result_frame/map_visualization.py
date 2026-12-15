"""
Google Earth Engine Map Visualization - Embedded Version
Uses existing table data for consistency, embedded map viewer, OpenStreetMap default.
"""

import logging

import customtkinter as ctk
import tkinter as tk
from tkinter import messagebox
import tempfile
import os
import re
from typing import Optional
import pandas as pd
import webbrowser

from app.gui.results_frame.table_result_frame import map_data

logger = logging.getLogger(__name__)


class EmbeddedMapFrame(ctk.CTkFrame):
    """
    Map preview frame with browser launch button.
    Avoids tkinterweb compatibility issues.
    """
    
    def __init__(self, master, **kwargs):
        super().__init__(master, **kwargs)
        
        self.html_file = None
        self.setup_view()
    
    def setup_view(self):
        """Setup the map preview view."""
        # Map preview container
        preview_container = ctk.CTkFrame(self, fg_color=("#E8E8E8", "#2B2B2B"))
        preview_container.pack(fill="both", expand=True, padx=10, pady=10)
        
        # Icon/Title
        title_label = ctk.CTkLabel(
            preview_container,
            text="🗺️",
            font=("Arial", 80)
        )
        title_label.pack(pady=(50, 20))
        
        # Map status label
        self.status_label = ctk.CTkLabel(
            preview_container,
            text="Map Preview",
            font=("Arial", 18, "bold")
        )
        self.status_label.pack(pady=10)
        
        # Info label
        self.info_label = ctk.CTkLabel(
            preview_container,
            text="Click the button below to open the interactive map\nin your web browser",
            font=("Arial", 13),
            justify="center"
        )
        self.info_label.pack(pady=10)
        
        # Open in browser button
        self.open_btn = ctk.CTkButton(
            preview_container,
            text="🌍 Open Interactive Map in Browser",
            command=self.open_in_browser,
            height=50,
            width=300,
            font=("Arial", 14, "bold"),
            fg_color="#2B7A0B",
            hover_color="#1f5a08",
            state="disabled"
        )
        self.open_btn.pack(pady=30)
        
        # Map details
        self.details_label = ctk.CTkLabel(
            preview_container,
            text="",
            font=("Arial", 11),
            text_color=("gray40", "gray60"),
            justify="center"
        )
        self.details_label.pack(pady=10)
    
    def load_html(self, html_file: str):
        """Load HTML file (prepares for browser launch)."""
        self.html_file = html_file
        
        # Enable button
        self.open_btn.configure(state="normal")
        
        # Update status
        self.status_label.configure(text="Map Ready! ✅")
        self.info_label.configure(
            text="Your interactive map is ready!\nClick below to view it in your browser"
        )
        
        # Show file info
        file_size = os.path.getsize(html_file) / 1024  # KB
        self.details_label.configure(
            text=f"Map file: {file_size:.1f} KB\nLocation: {os.path.basename(html_file)}"
        )
        
        # Auto-open on first load
        self.open_in_browser()
    
    def open_in_browser(self):
        """Open current HTML file in browser."""
        if self.html_file and os.path.exists(self.html_file):
            webbrowser.open('file://' + self.html_file)
            self.status_label.configure(text="Map Opened in Browser! 🌐")
        else:
            messagebox.showwarning(
                "No Map",
                "Please generate a map first by clicking 'Update Map'"
            )


class MapVisualizationWindow(ctk.CTkToplevel):
    """
    Map visualization window using existing table data for consistency.
    Embedded map view with OpenStreetMap default.
    """
    
    def __init__(self, parent, gee_metadata=None, data: Optional[pd.DataFrame] = None):
        super().__init__(parent)
        
        self.title("Google Earth Engine - Map")
        self.geometry("1400x900")
        
        # Store metadata and data. A query with several Earth Engine sources
        # has one entry per source; the map is drawn around the first.
        if isinstance(gee_metadata, list):
            gee_metadata = gee_metadata[0] if gee_metadata else None
        self.gee_metadata = gee_metadata
        self.data = data
        
        # Current state
        self.current_date = None
        self.current_variable = None
        self.available_dates = []
        self.available_variables = []
        
        # Map file path
        self.map_file_path = None
        
        # Set window properties
        self.transient(parent)
        self.after(50, self._grab)
        
        # Create UI
        self.create_widgets()
        
        # Initialize
        if self.gee_metadata and self.data is not None and not self.data.empty:
            self.initialize_from_data()
            self.generate_initial_map()
        else:
            self.show_no_data_message()
    
    def _grab(self):
        # On Linux a window cannot grab input before it is on screen.
        if not self.winfo_exists():
            return
        try:
            self.grab_set()
        except tk.TclError:
            self.after(50, self._grab)

    def initialize_from_data(self):
        """Initialize from existing table data."""
        self.available_variables = map_data.variables(self.data)
        self.available_dates = map_data.dates(self.data)
        if self.available_variables:
            self.current_variable = self.available_variables[0]
        if self.available_dates:
            self.current_date = self.available_dates[len(self.available_dates) // 2]

    def create_widgets(self):
        """Create UI widgets."""
        # Main container with two sections: controls (left) and map (right)
        main_container = ctk.CTkFrame(self, fg_color="transparent")
        main_container.pack(fill="both", expand=True, padx=10, pady=10)
        
        # Left panel - Controls (30% width)
        left_panel = ctk.CTkFrame(main_container)
        left_panel.pack(side="left", fill="both", padx=(0, 5), pady=0)
        left_panel.configure(width=400)
        
        # Title
        title_label = ctk.CTkLabel(
            left_panel,
            text="🌍 GEE Map",
            font=("Arial", 18, "bold")
        )
        title_label.pack(pady=10)
        
        # Variable selector
        var_frame = ctk.CTkFrame(left_panel, fg_color="transparent")
        var_frame.pack(fill="x", padx=10, pady=5)
        
        ctk.CTkLabel(
            var_frame,
            text="Variable:",
            font=("Arial", 12, "bold")
        ).pack(anchor="w", pady=2)
        
        self.variable_dropdown = ctk.CTkComboBox(
            var_frame,
            values=["Select variable..."],
            command=self.on_variable_changed,
            width=350
        )
        self.variable_dropdown.pack(fill="x", pady=2)
        
        # Date slider
        date_frame = ctk.CTkFrame(left_panel, fg_color="transparent")
        date_frame.pack(fill="x", padx=10, pady=10)
        
        ctk.CTkLabel(
            date_frame,
            text="Date:",
            font=("Arial", 12, "bold")
        ).pack(anchor="w", pady=2)
        
        self.date_label = ctk.CTkLabel(
            date_frame,
            text="",
            font=("Arial", 11)
        )
        self.date_label.pack(anchor="w", pady=2)
        
        self.date_slider = ctk.CTkSlider(
            date_frame,
            from_=0,
            to=100,
            command=self.on_date_changed,
            width=350
        )
        self.date_slider.pack(fill="x", pady=5)
        
        # Update button
        self.update_btn = ctk.CTkButton(
            left_panel,
            text="🔄 Update Map",
            command=self.update_map,
            font=("Arial", 13, "bold"),
            fg_color="#2B7A0B",
            hover_color="#1f5a08",
            height=40
        )
        self.update_btn.pack(padx=10, pady=10, fill="x")
        
        # Info display
        info_label = ctk.CTkLabel(
            left_panel,
            text="📊 Current Data:",
            font=("Arial", 12, "bold")
        )
        info_label.pack(anchor="w", padx=10, pady=(10, 5))
        
        self.info_text = ctk.CTkTextbox(
            left_panel,
            height=300,
            font=("Consolas", 10),
            wrap="word"
        )
        self.info_text.pack(fill="both", expand=True, padx=10, pady=5)
        
        # Close button
        ctk.CTkButton(
            left_panel,
            text="Close",
            command=self.destroy,
            height=35,
            fg_color="#B22222",
            hover_color="#8B0000"
        ).pack(padx=10, pady=10, fill="x")
        
        # Right panel - Embedded map (70% width)
        right_panel = ctk.CTkFrame(main_container)
        right_panel.pack(side="right", fill="both", expand=True, padx=(5, 0), pady=0)
        
        # Map viewer
        self.map_viewer = EmbeddedMapFrame(right_panel)
        self.map_viewer.pack(fill="both", expand=True, padx=5, pady=5)
    
    def show_no_data_message(self):
        """Show message when no data is available."""
        self.info_text.insert("1.0", 
            "⚠️ No data available.\n\n"
            "Please execute a GEE query first."
        )
        self.info_text.configure(state="disabled")
        self.update_btn.configure(state="disabled")
    
    def generate_initial_map(self):
        """Generate the initial map."""
        if not self.available_variables or not self.available_dates:
            self.show_no_data_message()
            return

        # Populate dropdowns
        self.variable_dropdown.configure(values=self.available_variables)
        self.variable_dropdown.set(self.available_variables[0])

        # Setup slider. With a single date there is nothing to slide over (and
        # CTkSlider divides by zero when from_ equals to).
        count = len(self.available_dates)
        if count > 1:
            self.date_slider.configure(from_=0, to=count - 1, number_of_steps=count - 1)
            self.date_slider.set(count // 2)
        else:
            self.date_slider.pack_forget()
        self.current_date = self.available_dates[count // 2]
        self.date_label.configure(text=self.current_date)

        # Display info
        self.display_info()

        # Generate map
        self.update_map()

    def update_date_label(self):
        """Update date label from slider."""
        if self.available_dates:
            idx = round(self.date_slider.get())
            idx = max(0, min(idx, len(self.available_dates) - 1))
            self.current_date = self.available_dates[idx]
            self.date_label.configure(text=self.current_date)

    def display_info(self):
        """Display current state information."""
        if not self.gee_metadata:
            return
        meta = self.gee_metadata
        if meta.get("radius"):
            shape = f"Circle, radius {meta['radius']:g} m"
        elif meta.get("is_area"):
            shape = "Polygon area"
        else:
            shape = f"Point, sampled at {meta.get('scale') or 0:g} m"
        rows = map_data.rows_for(self.data, self.current_date)

        info = f"""Query Information:
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

🌍 Centre:
   Lat: {meta['latitude']:.5f}°
   Lon: {meta['longitude']:.5f}°

📏 {shape}

📅 Date Range:
   {meta.get('start_date')} to
   {meta.get('end_date')}

🎯 Current Selection:
   Date: {self.current_date}
   Variable: {self.current_variable}

📊 Mean of {len(rows)} pixel(s) on this date:
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
"""
        for var in self.available_variables:
            value = rows[var].mean()
            if pd.notna(value):
                info += f"   {var}: {value:.4f}\n"

        info += "\n💡 Tip: Use slider to change date,\n"
        info += "        then press Update Map"

        self.info_text.delete("1.0", "end")
        self.info_text.insert("1.0", info)

    def on_variable_changed(self, selected_var):
        """Handle variable change."""
        self.current_variable = selected_var
        self.display_info()
    
    def on_date_changed(self, value):
        """Handle date slider change."""
        self.update_date_label()
        self.display_info()
    
    def update_map(self):
        """Update the map with current settings."""
        if not self.current_variable or self.current_date is None:
            return
        
        try:
            self.update_btn.configure(state="disabled", text="Generating...")
            self.update()
            
            # Generate map
            self.generate_folium_map()
            
            self.update_btn.configure(state="normal", text="🔄 Update Map")
            
        except Exception as e:
            messagebox.showerror("Map Error", f"Failed to update map:\n{str(e)}")
            self.update_btn.configure(state="normal", text="🔄 Update Map")
            import traceback
            traceback.print_exc()
    
    def generate_folium_map(self):
        """Generate Folium map using table data."""
        try:
            result = map_data.build_map(
                self.data, self.gee_metadata, self.current_date, self.current_variable
            )
            name = re.sub(r"[^\w.-]+", "_", f"{self.current_date}_{self.current_variable}")
            self.map_file_path = os.path.join(tempfile.gettempdir(), f"gee_map_{name}.html")
            result.save(self.map_file_path)

            # Load in embedded viewer
            self.map_viewer.load_html(self.map_file_path)

        except Exception:
            logger.exception("Error generating map")
            raise

    def destroy(self):
        """Clean up and close."""
        if self.map_file_path and os.path.exists(self.map_file_path):
            try:
                os.remove(self.map_file_path)
            except Exception:
                # Best-effort cleanup only (code-quality scan, item 9/12:
                # was a bare `except:`, which would also have swallowed
                # SystemExit/KeyboardInterrupt/GeneratorExit - narrowed to
                # Exception so only genuine failures to remove the temp
                # file, e.g. it's already gone or still open, are ignored).
                pass
        super().destroy()