"""
Plain-language explanations of errors raised while a query runs.

explain(error, code) -> (what went wrong, what to do) or None when the error
is not one we recognise (the technical message is then shown on its own).
explain_empty_gee(sources) does the same for an Earth Engine query that ran
fine but returned no rows.
"""

import difflib
import re
from datetime import date

#: dataset id -> (first date with data, last date with data or None, note)
GEE_COVERAGE = {
    "ECMWF/ERA5_LAND/DAILY_AGGR": ("1950-01-02", None, ""),
    "ECMWF/ERA5/DAILY": ("1979-01-02", "2020-07-09", "ended in July 2020"),
    "COPERNICUS/S2_SR_HARMONIZED": ("2017-03-28", None, "a pixel is seen about every 5 days, and early data is not global"),
    "LANDSAT/LC08/C02/T1_L2": ("2013-03-18", None, "a pixel is seen every 16 days"),
    "LANDSAT/LC08/C01/T1_SR": ("2013-03-18", "2021-12-31", "retired; use LANDSAT/LC08/C02/T1_L2"),
    "NASA/SMAP/SPL3SMP_E/005": ("2015-03-31", "2023-12-03", "newer data is in NASA/SMAP/SPL3SMP_E/006"),
    "NASA/SMAP/SPL3SMP_E/006": ("2023-12-04", None, "older data is in NASA/SMAP/SPL3SMP_E/005"),
    "UCSB-CHG/CHIRPS/DAILY": ("1981-01-01", None, "covers only latitudes 50°S to 50°N"),
}


def _column_from(error: BaseException):
    """The column name a KeyError / "None of [...] are in the columns" is about."""
    text = str(error)
    named = re.search(r"None of \[Index\(\[(.+?)\]", text)
    if named:
        return named.group(1).replace("'", "").replace('"', "").split(",")[0].strip()
    if isinstance(error, KeyError) and error.args and isinstance(error.args[0], str):
        return error.args[0]
    return None


def _known_columns(error: BaseException) -> list:
    """Columns of the DataFrame the failing line was working on."""
    columns = []
    tb = error.__traceback__
    while tb is not None:
        for value in tb.tb_frame.f_locals.values():
            names = getattr(value, "columns", None)
            if names is not None and hasattr(names, "__iter__"):
                columns = [str(name) for name in names]
        tb = tb.tb_next
    return columns


def explain(error: BaseException, code: str = ""):
    text = str(error)
    low = text.lower()

    # ----- Earth Engine
    if "earth engine client library not initialized" in low or "please authorize access" in low \
            or "credentials" in low and "earth engine" in low or "not signed in" in low:
        return ("You are not signed in to Earth Engine.",
                "Run the query again and finish the Google sign-in that opens in your browser.")
    if "not signed up" in low or "not registered" in low or "has not been used in project" in low \
            or "earth engine api has not been" in low:
        return ("Your Google Cloud project is not set up for Earth Engine.",
                "Register the project for Earth Engine and enable the Earth Engine API, then try again.")
    if "permission" in low and ("denied" in low or "does not have" in low) and "file" not in low:
        return ("Earth Engine refused access with this project.",
                "Check that the project ID in the query is yours and that your account has access to it.")
    if re.search(r"(asset|collection)[^\n]*(not found|does not exist)", low) or "not found" in low and "'" in low and "/" in low and "earth" in low:
        return ("Earth Engine does not know this dataset.",
                "Check the dataset ID for typos. The Satellite list has working IDs.")
    if "band pattern" in low and "did not match" in low:
        band = re.search(r"band pattern '([^']*)'", low)
        return (f"The dataset has no band called '{band.group(1) if band else '?'}'.",
                "Check the band name in the dataset's page in the Earth Engine catalogue (names are case-sensitive).")
    if any(s in low for s in ("memory limit", "timed out", "too many pixels", "payload size", "too large",
                              "accumulating over", "too many concurrent")):
        return ("Earth Engine says this request is too big.",
                "Use a bigger scale (pixel size), a shorter date range or a smaller area.")
    if "quota" in low or "too many requests" in low or "429" in low:
        return ("Earth Engine is limiting your requests.", "Wait a minute and run the query again.")
    if "invalid geojson" in low or "invalid polygon" in low or "edge" in low and "cross" in low:
        return ("Earth Engine cannot use this area shape.",
                "Check the corners are (longitude, latitude), in order around the area, and that the outline does not cross itself.")

    # ----- network
    if any(s in low for s in ("max retries", "failed to resolve", "name resolution", "connection aborted",
                              "connection refused", "network is unreachable", "getaddrinfo")) \
            or type(error).__name__ in ("ConnectionError", "ConnectTimeout", "ReadTimeout"):
        return ("Could not reach the internet.", "Check your connection (and proxy/VPN) and try again.")

    # ----- files
    if isinstance(error, FileNotFoundError):
        name = getattr(error, "filename", None) or "the file"
        return (f"The file '{name}' was not found.",
                "A relative path starts from the folder the app was started in. Check the spelling, or use the full path.")
    if isinstance(error, PermissionError):
        name = getattr(error, "filename", None) or "The file"
        return (f"'{name}' cannot be opened for reading or writing.",
                "It is probably open in Excel or another program. Close it and run the query again.")
    if "no such table" in low:
        table = re.search(r"no such table: (\S+)", text)
        return (f"The database has no table '{table.group(1) if table else '?'}'.",
                "Check the table name after the | in the source. If the file name is wrong, an empty database was just created there.")
    if "unable to open database" in low:
        return ("The database file could not be opened.", "Check the path in the {sqlite:...} source.")

    # ----- columns
    column = _column_from(error)
    if column is not None:
        have = _known_columns(error)
        close = difflib.get_close_matches(column, have, n=1, cutoff=0.5)
        if close:
            advice = f"Did you mean '{close[0]}'?"
        elif have:
            advice = "Columns here: " + ", ".join(have[:12]) + (" ..." if len(have) > 12 else "")
        else:
            advice = "Check the spelling; names are case-sensitive. Autocomplete lists the real column names."
        return (f"There is no column '{column}' in the data.", advice)
    if "not found in" in low and "dataframe" in low and "available" in low:
        wrong = re.search(r"Column '([^']*)'", text)
        return (f"A column used in the JOIN ({wrong.group(1) if wrong else '?'}) does not exist.",
                text[text.index("Available"):].replace("Available:", "Columns here:"))

    # ----- values
    if isinstance(error, TypeError) and "not supported between instances of" in text:
        return ("The query compares text with a number.",
                "A column holding text cannot be compared with > or <. Compare it with a quoted \"value\", or check you picked the right column.")
    if isinstance(error, TypeError) and "unsupported operand" in text:
        return ("The query does arithmetic on a column that holds text.",
                "Check the column contains only numbers (empty or text cells make it text).")
    if "could not convert string to float" in low or "unable to parse string" in low:
        return ("A column that should hold numbers has text in it.", "Clean the file or pick another column.")
    if "there are is a column isn't in groupby" in low:
        return ("A selected column is neither grouped nor aggregated.",
                "Add it to GROUP BY, or wrap it in an aggregation such as sum() or mean().")
    return None


def _day(text):
    try:
        return date.fromisoformat(str(text)[:10])
    except ValueError:
        return None


def explain_empty_gee(sources: list):
    """(what happened, what to check) for Earth Engine returning no rows.
    `sources` are the dicts from gee_metadata.extract_gee_metadata."""
    problems = []
    for source in sources:
        start, end = _day(source.get("start_date")), _day(source.get("end_date"))
        for dataset in str(source.get("dataset", "")).split(", "):
            first, last, note = GEE_COVERAGE.get(dataset, (None, None, ""))
            if start and end and start >= end:
                problems.append("the end date is not after the start date")
            elif first and end and end < _day(first):
                problems.append(f"{dataset} starts on {first}")
            elif last and start and start > _day(last):
                problems.append(f"{dataset} has no data after {last}" + (f" ({note})" if note else ""))
            elif note.startswith("covers only"):
                problems.append(f"{dataset} {note}")
            elif note:
                problems.append(f"{dataset}: {note}")
    head = "Earth Engine returned no data for this query."
    if problems:
        return head, "Check: " + "; ".join(dict.fromkeys(problems)) + "."
    return head, ("Check the dataset ID, that the dates fall inside its coverage, and that the place is "
                  "on land/inside the dataset's area. A short window can also be empty for satellites that pass every few days.")
