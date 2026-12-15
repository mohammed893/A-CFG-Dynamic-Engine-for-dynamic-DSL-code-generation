"""
The satellite / area buttons and the map window, in the real GUI (dialogs are
replaced). Skipped where the GUI packages or a display are missing.
"""

import datetime

import pandas as pd
import pytest

tkinter = pytest.importorskip("tkinter")
ctk = pytest.importorskip("customtkinter")
pytest.importorskip("tksheet")
pytest.importorskip("folium")

from app.core.result_monad import Success  # noqa: E402

from app.etl.controllers import compile_to_python  # noqa: E402

POINT_QUERY = "SELECT *\nFROM {gee:p|A/B|2024-01-01|2024-01-02|31|30|100};"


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
    return app.vertical_tab_view.current_tab


@pytest.fixture
def messages(monkeypatch):
    from tkinter import messagebox

    shown = []
    for name in ("showinfo", "showerror"):
        monkeypatch.setattr(messagebox, name, lambda title, text, **_: shown.append(text))
    return shown


def load_csv(content, monkeypatch, tmp_path, text):
    from tkinter import filedialog

    path = tmp_path / "areas.csv"
    path.write_text(text, encoding="utf-8")
    monkeypatch.setattr(filedialog, "askopenfilename", lambda **_: str(path))
    content.load_areas_csv()


def test_insert_area_as_circle_and_undo(app, content, messages, monkeypatch, tmp_path):
    content.load_query(None, POINT_QUERY)
    load_csv(content, monkeypatch, tmp_path, "name,lon,lat\nMy Farm,31.2,30.1\n")
    content.area_mode.set("Circle")
    content.radius_entry.delete(0, "end")
    content.radius_entry.insert(0, "750")
    content.insert_area_into_query()
    query = content.query_text()
    assert query.startswith("AREA My_Farm = CIRCLE((31.2,30.1),750);\n")
    assert "|AREA(My_Farm)}" in query
    assert compile_to_python(query).is_success()

    content.sql_textbox._textbox.edit_undo()  # one step
    assert content.query_text() == POINT_QUERY


def test_rows_with_one_name_become_a_polygon(content, messages, monkeypatch, tmp_path):
    content.load_query(None, POINT_QUERY)
    load_csv(
        content, monkeypatch, tmp_path,
        "name,lon,lat\nfield,31,30\nfield,32,30\nfield,32,31\nwell,31.5,30.5\n",
    )
    assert list(content.areas_data) == ["field", "well"]
    assert "share a name: 1" in messages[-1]
    content.area_dropdown.set("field")
    content.insert_area_into_query()
    assert "AREA field = ((31,30),(32,30),(32,31));" in content.query_text()


def test_bad_radius_and_nothing_loaded_are_reported(content, messages, monkeypatch, tmp_path):
    content.insert_area_into_query()
    assert "Load Areas CSV" in messages[-1]
    load_csv(content, monkeypatch, tmp_path, "lon,lat\n31,30\n")
    content.radius_entry.delete(0, "end")
    content.radius_entry.insert(0, "-5")
    content.insert_area_into_query()
    assert "positive number" in messages[-1]
    assert content.query_text() == ""


def test_insert_satellite(content, messages):
    content.insert_satellite_into_query()
    assert "Choose a satellite" in messages[-1]

    content.satellite_dropdown.set("Sentinel-2")
    content.load_query(None, POINT_QUERY)
    content.insert_satellite_into_query()
    assert content.query_text() == POINT_QUERY.replace("A/B", "COPERNICUS/S2_SR_HARMONIZED")

    content.load_query(None, "")
    content.insert_satellite_into_query()
    assert compile_to_python(content.query_text()).is_success()


def test_result_without_a_table_does_not_crash(content):
    content._on_execute_finished(Success(None), "etl.load(x, 'csv', 'a.csv')")
    assert content.results_section.table_section.gee_metadata is None


@pytest.mark.parametrize("days", [1, 3])
def test_map_window_opens_for_a_gee_result(app, content, days, monkeypatch):
    from app.gui.results_frame.table_result_frame.map_visualization import (
        MapVisualizationWindow,
    )

    code = compile_to_python(
        "AREA c = CIRCLE((31.2,30.1), 500);\n"
        "SELECT * FROM {gee:p|A/B|2024-01-01|2024-01-05|AREA(c)};"
    ).unwrap()
    frame = pd.DataFrame(
        {
            "date": [datetime.date(2024, 1, d + 1) for d in range(days)],
            "temperature": [float(d) for d in range(days)],
            "longitude": [31.2] * days,
            "latitude": [30.1] * days,
        }
    )
    content._on_execute_finished(Success(frame), code)
    opened = []
    monkeypatch.setattr("webbrowser.open", opened.append)  # no real browser
    errors = []
    monkeypatch.setattr(app, "report_callback_exception", lambda *a: errors.append(a))

    table = content.results_section.table_section
    window = MapVisualizationWindow(table, table.gee_metadata, table.get_table())
    app.after(500, app.quit)
    app.mainloop()

    assert not errors
    assert window.available_variables == ["temperature"]
    assert len(window.available_dates) == days
    with open(window.map_file_path, encoding="utf-8") as handle:
        assert "L.circleMarker(" in handle.read()
    assert opened == ["file://" + window.map_file_path]
    window.destroy()
