"""
The app opens every saved query when it starts. Skipped where the GUI
packages or a display are missing.
"""

import pytest

tkinter = pytest.importorskip("tkinter")
ctk = pytest.importorskip("customtkinter")
pytest.importorskip("tksheet")


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    saved = tmp_path / "saved_queries"
    saved.mkdir()
    return saved


@pytest.fixture
def start(folder):
    windows = []

    def _start():
        from app.gui.ui_compiler import UICompiler

        try:
            window = UICompiler()
        except tkinter.TclError as exc:
            pytest.skip(f"no display available: {exc}")
        windows.append(window)
        window.update()
        return window.vertical_tab_view

    yield _start
    for window in windows:
        window.destroy()


def titles(view):
    return [button.title for button in view.tabs_buttons]


def write(folder, **files):
    for name, text in files.items():
        (folder / name.replace("__", ".")).write_text(text, encoding="utf-8")


def test_nothing_saved_starts_with_one_empty_tab(start):
    view = start()
    assert titles(view) == ["Query 1"]
    assert view.current_tab.is_pristine()


def test_every_saved_query_opens_in_name_order(folder, start):
    write(folder, b10__sql="ten", b2__sql="two", a__txt="old style", notes__md="no")
    (folder / "sub.sql").mkdir()
    view = start()
    assert titles(view) == ["a", "b2", "b10"]
    assert view.current_tab_index == 0
    assert view.current_tab.query_text() == "old style"
    assert not view.current_tab.is_dirty()


def test_editors_are_built_when_first_opened_and_keep_their_file(folder, start):
    write(folder, a__sql="first", b__sql="second\r\nline")
    view = start()
    view.show_tab(1)
    assert view.current_tab.query_text() == "second\nline"
    view.current_tab.sql_textbox.insert("1.0", "new ")
    assert view.save_current()  # no dialog: the tab knows its file
    assert (folder / "b.sql").read_text(encoding="utf-8").startswith("new second")


def test_opening_a_loaded_file_again_switches_to_its_tab(folder, start):
    write(folder, a__sql="first", b__sql="second")
    view = start()
    view.open_file(str(folder / "b.sql"))
    assert titles(view) == ["a", "b"]
    assert view.current_tab.query_text() == "second"


def test_moving_and_closing_tabs_that_were_never_opened(folder, start):
    write(folder, a__sql="first", b__sql="second", c__sql="third")
    view = start()
    view.move_tab(2, -1)
    assert titles(view) == ["a", "c", "b"]
    assert view.close_tab(2)  # no question: nothing unsaved
    view.show_tab(1)
    assert view.current_tab.query_text() == "third"
    assert view.confirm_exit()
    assert (folder / "b.sql").exists()  # closing a tab keeps the file


def test_saving_over_a_pending_file_keeps_that_tabs_text(folder, start, monkeypatch):
    from tkinter import filedialog

    write(folder, a__sql="first", b__sql="second")
    view = start()
    monkeypatch.setattr(
        filedialog, "asksaveasfilename", lambda **_: str(folder / "b.sql")
    )
    assert view.save_current(save_as=True)
    view.show_tab(1)
    assert view.current_tab.query_text() == "second"
    assert view.current_tab.is_dirty()


def test_new_tab_numbering_and_duplicate_names(folder, start):
    write(folder, Query_4__sql="x", same__sql="x", same__txt="y")
    view = start()
    assert titles(view) == ["Query_4", "same.sql", "same.txt"]
    view.add_tab()
    assert titles(view)[-1] == "Query 5"


def test_empty_earth_engine_result_is_explained_and_errors_are_in_plain_words(start):
    import pandas as pd
    from app.core.errors import PythonExecutionError
    from app.core.result_monad import Failure, Success

    view = start()
    frame = view.current_tab
    code = "etl.extract('gee', 'p|ECMWF/ERA5/DAILY|2024-01-01|2024-01-08|31.2|30.0|1000')"
    frame._on_execute_finished(Success(pd.DataFrame()), code)
    assert "no data" in frame.error_section.error
    assert "no data after 2020-07-09" in frame.error_section.error

    error = PythonExecutionError("'zzz'", code="x")
    error.explanation = ("There is no column 'zzz' in the data.", "Did you mean 'a'?")
    frame._on_execute_finished(Failure(error, None), "x")
    shown = frame.error_section.label.cget("text")
    assert shown.startswith("There is no column 'zzz'")
    assert "Technical details" in frame.error_section.error
