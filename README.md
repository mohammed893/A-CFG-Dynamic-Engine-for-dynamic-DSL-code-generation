<p align="center">
    <img src=".assets/Logo.png" align="center" width="50%">
</p>
<p align="center">
  <a href="https://github.com/hussiensharaf/A-CFG-Dynamic-Engine-for-dynamic-DSL-code-generation/blob/main/LICENSE"><img src="https://img.shields.io/github/license/FCI-Suez-2021-2025/QueryFlow?style=default&logo=opensourceinitiative&logoColor=white&color=0080ff" alt="license"></a>
	<img src="https://img.shields.io/github/last-commit/FCI-Suez-2021-2025/QueryFlow?style=default&logo=git&logoColor=white&color=0080ff" alt="last-commit">
	<img src="https://img.shields.io/github/languages/top/FCI-Suez-2021-2025/QueryFlow?style=default&color=0080ff" alt="repo-top-language">
	<img src="https://img.shields.io/github/languages/count/FCI-Suez-2021-2025/QueryFlow?style=default&color=0080ff" alt="repo-language-count">
</p>
<p align="center"><!-- default option, no dependency badges. -->
</p>
<p align="center">
	<!-- default option, no dependency badges. -->
</p>
<br>

##  Table of Contents

- [ Overview](#overview)
- [ Features](#features)
- [ Built With](#built-with)
- [ Gallery](#gallery)
- [ Project Structure](#project-structure)
- [ Testing](#testing)
- [ Getting Started](#getting-started)
  - [ Prerequisites](#prerequisites)
  - [ Installation](#installation)
  - [ Usage](#usage)
- [ License](#license)

---

##  Overview

**_A CFG Dynamic Engine for DSL code generation_** — also known by its product name, **QueryFlow** — is a lightweight, user-friendly transpiler for working with data. It lets you manage, query, join, and visualize data from a wide range of sources using one consistent, SQL-like syntax, without writing any `pandas` code by hand.

A query such as `SELECT sum(amount) FROM {csv:/data/sales.csv} GROUP BY region;` is parsed by a hand-written lexer/parser (built with PLY — Python Lex-Yacc) into an AST, then compiled into a small, readable Python/`pandas` script that is executed to produce the result. The same syntax works whether the data comes from a local CSV, a SQLite/MSSQL database, a remote Google Earth Engine collection, or a folder of images.

**For the full language reference** — every keyword, operator, and data source the engine understands, with worked examples — see **[`docs/LANGUAGE_GUIDE.md`](docs/LANGUAGE_GUIDE.md)**.

> Abstract (research framing). This engine was originally introduced as a novel ETL approach to streamline and unify data integration: a declarative, SQL-like language that lets users express complex data transformations without procedural code, dynamically generating domain-specific logic (DSL) in Python from each query. Its interface borrows the simplicity of SQL and Language-Integrated Query (LINQ), offering a declarative abstraction over in-memory data collections. Using a context-free grammar (CFG) as the engine's core — the same tool compilers use, via the classic LEX/YACC approach — makes the engine easy to extend with new syntax and new data sources without touching its existing logic. *(Abejide Ade-Ibijola and George Obaido, 2017, on LLMs and DSL generation.)*

---

##  Features

### Query language

A single SQL-like syntax covers:

- **`SELECT`** — with `DISTINCT`, column aliasing, qualified/bracketed/positional column references, and writing results straight to a new destination with `INTO`.
- **Joins** — `INNER`/`LEFT [OUTER]`/`RIGHT [OUTER]`/`FULL [OUTER]` `JOIN`, with `AND`/`OR`-combined `ON` conditions, and an **automatic coordinate-tolerance join**: a join column named `lat`/`latitude`/`lon`/`longitude`/`x`/`y` matches within ±0.0001° instead of requiring exact equality, so GPS data from different sources lines up without manual rounding.
- **`WHERE`** — the usual comparison operators plus `AND`/`OR`/`NOT` with conventional precedence, and a regex-powered `LIKE`.
- **Aggregation** — 15 functions (`sum`, `mean`, `median`, `min`, `max`, `count`, `nunique`, `std`, `var`, `first`, `last`, `prod`, `sem`, `size`, `quantile`), usable with or without `GROUP BY`.
- **Arithmetic & computed columns** — `+ - * / %` anywhere a column can go, with optional `AS alias`.
- **`GROUP BY` / `ORDER BY` / `LIMIT` / `TAIL`**.
- **`INSERT INTO ... VALUES`**, **`UPDATE ... SET ... WHERE`**, **`DELETE FROM ... WHERE`** — writing back to any supported destination.
- **`TRAIN MODEL` / `TEST MODEL` / `PREDICT MODEL`** - train a scikit-learn model on a data source, score it on labelled data, and predict on new rows. The generated Python is standalone (pandas + scikit-learn + joblib, no QueryFlow import), so you can copy it out of the Python view and run it anywhere; executing in the app runs it locally. See the [guide](docs/LANGUAGE_GUIDE.md#train--test--predict-model) and the worked examples (satellite data included) in [`docs/ML_COMMANDS.md`](docs/ML_COMMANDS.md).

See **[`docs/LANGUAGE_GUIDE.md`](docs/LANGUAGE_GUIDE.md)** for the complete grammar, every data source's exact syntax, and the non-obvious details (e.g. string literals are double-quoted, `LIKE` is a regex, aggregation results are auto-named).

### Data sources

- **Local databases**: SQLite, MSSQL.
- **Local flat files**: CSV, JSON, XML, Excel, HTML.
- **Media / computer vision**: a folder of images (bird-pose detection from filenames, via OpenCV), or a video file (bird detection via a cascade classifier) — read-only sources.
- **Remote**: Google Earth Engine — single-point, polygon (`AREA`) or `CIRCLE` extraction, with areas definable once and reused by name, and with **multiple datasets fetched concurrently** and auto-joined on their shared timestamp.

Every writable source (everything except the media/CV and GEE sources) can also be the target of `INSERT`, `UPDATE`, `DELETE`, or a `SELECT ... INTO`.

### GUI

- **Themes**: dark mode and light mode.
- **Tabs**: write and run several queries side by side; rename and reorder them.
- **Query files**: open, save and save-as (`.sql`), with a marker on unsaved tabs and a prompt before anything unsaved is closed. Every `.sql`/`.txt` query in `saved_queries/` (under the folder you start the app from) opens in its own tab at startup; closing a tab does not delete its file.
- **Keyboard shortcuts**: `Ctrl+O` open, `Ctrl+S` save, `Ctrl+Shift+S` save as, `Ctrl+T` new tab, `Ctrl+W` close tab; in the editor `Ctrl+A`, `Home`/`End`, `Ctrl+Z` undo, `Ctrl+Shift+Z` or `Ctrl+Y` redo.
- **SQL editor**: syntax highlighting and **autocomplete** as you type — keywords for the clause you are in, data source types, file paths, Earth Engine datasets, your defined areas, and the column names read from the files in the query. `Tab`/`Enter` accepts, `Esc` closes, `Ctrl+Space` opens it anywhere.
- **Earth Engine helpers**: pick a satellite and put it into the query's `{gee:...}` source; load areas from a CSV (`name,longitude,latitude` — three or more rows with one name make a polygon) and insert one as a named circle or polygon.
- **Generated Python view**: see (and edit) the exact `pandas` code your query compiles to before running it.
- **Results table**: tabular view of the result, with sort, delete-column, and computed-column actions.
- **Chart & map views**: switch between a results table, charts, or a map (for geospatial/GEE results) — both implemented as small registries, so adding a new chart or view type doesn't require editing existing dispatch code.

### Visualization

Charts via Pandas, Matplotlib, and Seaborn (line, scatter, bar, count plots, histograms); maps via Folium for geospatial results.

### AI-assisted dataset discovery (optional)

`ai_assistant/` holds an optional, separate utility that uses an LLM (via `langchain`) over a vector store of Google Earth Engine's dataset catalog to help find the right GEE dataset for a natural-language description, and to scrape/augment dataset metadata. This is independent of the core engine, is not required to use QueryFlow, and needs its own API keys in a `.env` file to run.

---

##  Built With

- **[CustomTkinter](https://github.com/TomSchimansky/CustomTkinter)** — the desktop GUI.
- **[Ply](https://github.com/dabeaz/ply)** — the lexer/parser (LALR) behind the query language.
- **[TkSheet](https://github.com/ragardner/tksheet)** — the interactive results table.
- **[Pandas](https://pandas.pydata.org/)** / **NumPy** — all data manipulation and analysis.
- **[SQLAlchemy](https://www.sqlalchemy.org/)** — database connectivity (SQLite, MSSQL).
- **sqlparse** — SQL formatting/highlighting support.
- **openpyxl**, **lxml** — Excel and XML/HTML file support.
- **Matplotlib**, **Seaborn**, **mplcursors** — charting.
- **Folium** — map visualization.
- **OpenCV (`opencv-python`)** — the image/video (bird-detection) data sources.
- **[Google Earth Engine API](https://earthengine.google.com/)** — remote geospatial data extraction.
- **pytest** — the automated test suite (see [Testing](#testing)).
- *Optional, for the AI assistant utility only*: `langchain`, `langchain-openai`/`langchain-ollama`/`langchain-nvidia-ai-endpoints`, `langchain-chroma`, `playwright`, `python-dotenv`.

---

##  Gallery

### CSV Example 1
![CSV Example 1](.assets/CSV1.png)

### CSV Example 2
![CSV Example 2](.assets/CSV2.png)

### DB Example 1
![DB Example 1](.assets/DB1.png)

### DB Example 2
![DB Example 2](.assets/DB2.png)

### GEE Example 3
![GEE Example 1](.assets/GEE1.png)

### GEE Example 4
![GEE Example 2](.assets/GEE2.png)

### Line Plot Visualization Example
![Line Plot Example](.assets/LINE1.png)

### Scatter Plot Visualization Example
![Scatter Plot Example](.assets/SCATTER1.png)

### Bar Plot Visualization Example
![Bar Plot Example](.assets/BAR1.png)

### Map Visualization Example
![Map Example](.assets/MAP1.png)

---

##  Project Structure

```sh
└── A-CFG-Dynamic-Engine-for-dynamic-DSL-code-generation/
    ├── LICENSE
    ├── main.py                     # Entry point: launches the GUI
    ├── requirements.txt
    ├── run_tests.py                # Thin wrapper around `pytest tests/`
    ├── docs/
    │   └── LANGUAGE_GUIDE.md       # Full DSL/query-language reference
    ├── app/
    │   ├── compiler/               # Lexer (lex.py), parser/codegen (yacc.py), AST nodes, ml_codegen.py (TRAIN/TEST/PREDICT scripts)
    │   ├── core/                   # Cross-cutting: typed errors, Result monad, logging config,
    │   │                           # shared query utilities (e.g. coordinate-column detection)
    │   ├── etl/                    # Query execution engine
    │   │   ├── core.py             # extract/transform_select/join/join_multi/join_with_or/load
    │   │   ├── helpers.py          # Filtering, aggregation, GROUP/ORDER BY application
    │   │   ├── controllers.py      # compile_to_python(): the lex → parse → codegen pipeline
    │   │   ├── autoComplete/       # Editor autocomplete (completion.py) and older, unused engines
    │   │   └── data/               # Per-source extractors/loaders
    │   │       ├── data_factories.py   # Registry mapping datasource type -> extractor/loader
    │   │       ├── local/               # database.py (SQLite/MSSQL), flat_data.py (CSV/JSON/XML/
    │   │       │                        # Excel/HTML), media.py (images/video via app/cv)
    │   │       └── remote/
    │   │           ├── remote_data.py           # GEE extraction, multi-dataset parallel fetch
    │   │           └── gee/google_earth_api_data_collector.py
    │   ├── cv/                     # Computer-vision pipeline backing the image/video data sources
    │   └── gui/                    # CustomTkinter desktop UI
    │       ├── ui_compiler.py      # Main application window
    │       ├── base_frame.py
    │       ├── error_frame/        # Error display popup
    │       ├── vertical_tab_view/  # Per-query tabs, SQL text box + syntax highlighting
    │       └── results_frame/      # Generated-Python view + results table/chart/map views
    │           └── table_result_frame/
    │               ├── chart_types.py      # Registry of chart tab types
    │               ├── result_views.py     # Registry of result-view buttons (chart/map/...)
    │               └── map_visualization.py
    ├── ai_assistant/                # Optional LLM-assisted GEE dataset discovery (needs API keys)
    ├── tests/                      # pytest suite - see tests/README.md
    └── testing_datasets/
        └── hotel_bookings.csv
```

For the exact, browsable file tree, see the repository on GitHub:
[hussiensharaf/A-CFG-Dynamic-Engine-for-dynamic-DSL-code-generation](https://github.com/hussiensharaf/A-CFG-Dynamic-Engine-for-dynamic-DSL-code-generation).

---

## Testing

The project has an extensive, GUI-free `pytest` suite covering the compiler (lexer/parser/codegen), the ETL/join engine, the autocomplete engine, GUI registry logic (via dependency-free extracted modules, since the real GUI can't be constructed headlessly), and more — all pure Python/pandas logic with no display, network, or cloud credentials required.

```sh
pip install -r requirements.txt
python3 run_tests.py        # or: pytest tests/
```

See [`tests/README.md`](tests/README.md) for the full layout and for the handful of `xfail`-marked tests that document known, reproducible edge cases rather than silently skipping them.

---

##  Getting Started

###  Prerequisites

Before getting started with QueryFlow, ensure your runtime environment meets the following requirements:

- **Programming Language:** Python 3.12
- Optional, only if you need them: an ODBC driver + `pyodbc` for MSSQL sources, a Google Earth Engine account/project for `gee:` sources, and (for the optional AI assistant utility) API keys in a `.env` file.

###  Installation

**From source:**

1. Clone the repository:
```sh
❯ git clone https://github.com/hussiensharaf/A-CFG-Dynamic-Engine-for-dynamic-DSL-code-generation
```

2. Navigate to the project directory:
```sh
❯ cd A-CFG-Dynamic-Engine-for-dynamic-DSL-code-generation
```

3. Install the project dependencies:

**Using `pip`** &nbsp; [<img align="center" src="https://img.shields.io/badge/Pip-3776AB.svg?style={badge_style}&logo=pypi&logoColor=white" />](https://pypi.org/project/pip/)

```sh
❯ pip install -r requirements.txt
```

###  Usage
Run QueryFlow using the following command:

```sh
❯ python main.py
```

Then write a query in the SQL text box of any tab — see **[`docs/LANGUAGE_GUIDE.md`](docs/LANGUAGE_GUIDE.md)** for the full syntax — and run it to see the generated Python code and the result table, chart, or map.

---

##  License

This project is protected under the **_MIT_** License. For more details, refer to the [LICENSE](LICENSE) file.

---
