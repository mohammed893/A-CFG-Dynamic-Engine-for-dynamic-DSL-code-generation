# QueryFlow DSL — Language Guide

QueryFlow is a SQL-like query language for pulling data out of (and pushing
data into) a wide range of sources — local files and databases, remote
Google Earth Engine collections, even folders of images or video — using one
consistent `SELECT` / `INSERT` / `UPDATE` / `DELETE` syntax. A query is
compiled into a small Python script (built on `pandas`) and executed; the
result is a `pandas.DataFrame`.

This guide documents the full DSL as implemented: every keyword, operator,
and data source form it currently understands. It does not cover the
engine's internals (how the compiler or GUI are built) — see the main
[`README.md`](../README.md) for that.

> **Case sensitivity.** All keywords (`SELECT`, `FROM`, `WHERE`, `JOIN`,
> `GROUP BY`, aggregation function names, etc.) are matched as whole words,
> but the lexer does not force a particular case; write them however you
> like (the examples below use upper case for keywords by convention).
> Every statement other than `DELETE` must end with a semicolon (`;`);
> `DELETE` accepts one but does not require it.
>
> **String literals use double quotes** (`"like this"`) — not single
> quotes. A single-quoted literal (`'like this'`) is not valid syntax and
> fails to compile (`Illegal character "'"`).

---

## Table of contents

1. [Data sources](#data-sources)
2. [SELECT](#select)
   - [Columns](#select-columns)
   - [DISTINCT](#distinct)
   - [INTO](#into)
   - [Table aliases](#table-aliases)
   - [JOIN](#join)
   - [WHERE](#where)
   - [GROUP BY](#group-by)
   - [ORDER BY](#order-by)
   - [LIMIT / TAIL](#limit--tail)
3. [Aggregation functions](#aggregation-functions)
4. [Arithmetic expressions & computed columns](#arithmetic-expressions--computed-columns)
5. [INSERT](#insert)
6. [UPDATE](#update)
7. [DELETE](#delete)
8. [TRAIN / TEST / PREDICT MODEL](#train--test--predict-model)
9. [Gotchas & non-obvious behavior](#gotchas--non-obvious-behavior)
10. [Worked examples](#worked-examples)

---

## Data sources

Every table a query reads from or writes to is written as a **datasource
literal**: curly braces containing a `type:path` pair.

```
{csv:/data/sales.csv}
{sqlite:/data/app.db|customers}
```

The type and the path are split on the **first** colon only, so a Windows
path (`C:\...`) or a URL after the colon is safe. The supported types are:

| Type | Path format | Notes |
|---|---|---|
| `csv` | `<file_path>` | |
| `excel` | `<file_path>` | |
| `json` | `<file_path>` | |
| `xml` | `<file_path>` | |
| `html` | `<file_path>` or `<file_path>\|<table_number>` | `table_number` is 1-indexed; defaults to the first `<table>` on the page if omitted. |
| `sqlite` | `<db_file_path>\|<table>` | |
| `mssql` | `<server>\|<database>\|<table>` | Requires `pyodbc`/SQL Server drivers to be installed. |
| `images`, `folder`, `image` | `<folder_path>` | Three aliases for the same bird-pose datasource (see below). **Extraction only** — cannot be used as an `INTO`/`INSERT`/`UPDATE` destination. |
| `video` | `<file_path>` | Bird-detection over a video file. **Extraction only.** |
| `gee` | see [Google Earth Engine](#google-earth-engine-gee) below | **Extraction only.** |

### Images / folder (bird-pose datasource)

`{images:<folder_path>}` (or `folder:`/`image:`, identical behavior) reads a
folder of image files through a computer-vision pipeline that expects each
filename to encode the bird's pose as
`head_pose.X_leg_pose.Y_wing_pose.Z_tail_pose.W` somewhere in its name. The
result has one row per image with four columns: `HEAD`, `LEG`, `WING`,
`TAIL`.

### Video (bird-count datasource)

`{video:<file_path>}` runs an OpenCV cascade classifier over the video and
returns a single-row result with one column, `MaxBirds` — the largest number
of birds detected in any single frame.

### Google Earth Engine (`gee`)

```
{gee:<project>|<dataset>|<start_date>|<end_date>|<lon>|<lat>|<scale>}
```

Extracts a time series for one point. Multiple datasets can be pulled and
auto-joined on a shared `time` column by giving a bracketed list instead of
a single dataset:

```
{gee:<project>|[dataset1,dataset2]|<start_date>|<end_date>|<lon>|<lat>|<scale>}
```

`scale` is the **resolution** data is sampled at, in metres per pixel. It is
not a radius: to collect over an area, use one of the forms below.

#### Areas: polygons and circles

Replace `lon|lat|scale` with an area. Two shapes are supported:

```
{gee:<project>|<dataset>|<start>|<end>|AREA((lon1,lat1),(lon2,lat2),(lon3,lat3))}
{gee:<project>|<dataset>|<start>|<end>|CIRCLE((lon,lat), radius_in_metres)}
```

A polygon has three or more points, always written `(longitude, latitude)`;
the ring is closed for you.

#### Named areas

Define an area once, before `SELECT`, and use it by name with `AREA(name)`,
for instance to compare two datasets over the same ground:

```
AREA farm = ((31.20,30.00), (31.30,30.00), (31.30,30.10), (31.20,30.10));
AREA station = CIRCLE((31.25,30.05), 5000);

SELECT *
FROM {gee:my-project|ECMWF/ERA5_LAND/DAILY_AGGR|2024-01-01|2024-01-31|AREA(farm)} AS weather
JOIN {gee:my-project|UCSB-CHG/CHIRPS/DAILY|2024-01-01|2024-01-31|AREA(farm)} AS rain
ON weather.time == rain.time;
```

- `AREA(name)` works for circles too (`AREA(station)`).
- Definitions belong to the query they are written in; each one ends with `;`.
- A name is letters, digits and `_`, is case-sensitive, and cannot be a
  keyword or an aggregation name such as `size` or `first`.
- `area` and `circle` are not reserved words: columns may still use them.

An area is sampled at 1000 m per pixel (half the radius for circles smaller
than 2 km). To choose the resolution, keep the point fields and put it in the
`scale` position: `...|<start>|<end>|_|_|30|AREA(farm)}`. A fine resolution
over a large area or a long period can exceed Earth Engine's request limit.

When more than one dataset is requested, each dataset's data is fetched
concurrently (not one after another) and the results are combined
afterward, so pulling several datasets costs roughly as much time as
pulling the slowest one, not the sum of all of them.

---

## SELECT

```
SELECT [DISTINCT] <columns> [INTO <datasource>]
FROM <datasource> [AS alias]
[<join clause> ...]
[WHERE <condition>]
[GROUP BY <columns>]
[ORDER BY <column> [ASC|DESC], ...]
[LIMIT <n> | TAIL <n>];
```

### Select columns

A column in the select list can be any of:

- `*` — every column (only valid on its own, not mixed with other items).
- A plain name: `price`
- A qualified name (when the query joins more than one table):
  `orders.price`
- A bracketed name, for columns whose names contain spaces or other
  characters the plain form can't express: `[order total]`
- A **positional** reference by zero-based index into the source table's
  columns: `[0]`, `[3]`
- An aggregation call: `mean(price)`, `count(id)`, `size(*)` (see
  [Aggregation functions](#aggregation-functions)). **Unlike arithmetic
  expressions, an aggregation call cannot be given an `AS` alias** — its
  result column is always auto-named `<func>_<column>` (e.g. `sum(amount)`
  becomes a column named `sum_amount`; `size(*)` becomes `size_rows`).
- An arithmetic expression, optionally named with `AS`:
  `price * 1.2 AS price_with_tax` (see
  [Arithmetic expressions](#arithmetic-expressions--computed-columns))

Multiple columns are comma-separated:

```sql
SELECT id, name, price * quantity AS line_total
FROM {csv:/data/orders.csv};
```

### DISTINCT

`SELECT DISTINCT ...` drops duplicate rows from the final result (applied
after column selection/aggregation, before `LIMIT`/`TAIL`).

### INTO

`SELECT ... INTO <datasource> FROM ...` runs the query exactly as written
and, in addition to returning the result, writes it to the given
destination — any writable datasource type (not `images`/`folder`/`image`,
`video`, or `gee`, which are extraction-only):

```sql
SELECT customer_id, sum(amount)
INTO {csv:/data/totals.csv}
FROM {csv:/data/orders.csv}
GROUP BY customer_id;
```

### Table aliases

Give the main table (or any joined table) a short alias with `AS` or just by
following it with a bare name:

```sql
FROM {csv:/data/orders.csv} AS o
FROM {csv:/data/orders.csv} o        -- same thing, "AS" is optional
```

Aliases let you write qualified column references (`o.price`) once more
than one table is in play (the main table and/or any joined tables).

### JOIN

```
[INNER|LEFT [OUTER]|RIGHT [OUTER]|FULL [OUTER]] JOIN <datasource> [AS alias]
  ON <condition>
```

- Plain `JOIN` behaves as `INNER JOIN`.
- `OUTER` is optional and has no effect beyond readability — `LEFT JOIN` and
  `LEFT OUTER JOIN` are identical, same for `RIGHT`/`FULL`.
- A query can chain any number of `JOIN` clauses; each is resolved against
  the accumulated result of everything joined so far.
- The `ON` condition is one or more column-equality tests
  (`left.col = right.col`), optionally combined with `AND`/`OR`.

**`AND`-combined ON conditions.** The first equality pair in an `AND` chain
is used as the actual join key; every additional `AND`-ed pair is applied
afterward as a row filter comparing the two columns (matching on their
*actual* post-merge names, resolved at run time, so this is correct whether
or not the two columns happen to collide in name). The practical effect is
the same as a genuine multi-column join — rows must satisfy every ANDed
pair — but it is worth knowing it is implemented as "join on the first
pair, then filter by the rest" if you are reasoning about performance on
very large tables.

**`OR`-combined ON conditions.** If an `ON` clause genuinely uses `OR`
anywhere, each OR-branch is run as its own join and the results are unioned
and de-duplicated, with correct left/right/full "unmatched row" handling
per the requested join type.

**Coordinate tolerance (automatic).** If the join column's name is — as a
whole underscore/hyphen-separated token, case-insensitively — one of `lat`,
`latitude`, `lon`, `longitude`, `x`, or `y`, the join does **not** require
exact equality. Instead it matches rows whose values are within `0.0001`
(about 11 meters at the equator) of each other. This is meant for joining
data sources whose GPS coordinates don't line up to the last decimal place.
It triggers purely from the column name — a column literally named `lat` or
`longitude` — not from its data type or values, so a non-geographic column
that happens to be named `x` or `y` gets the same tolerant treatment.
After all joins, columns recognized this way that came from a joined
(non-main) table are dropped from the result, since they'd otherwise
duplicate the main table's own coordinate columns.

```sql
SELECT a.station, a.temperature, b.humidity
FROM {csv:/data/weatherA.csv} AS a
LEFT JOIN {csv:/data/weatherB.csv} AS b
  ON a.lat = b.lat AND a.lon = b.lon;
```

### WHERE

```
WHERE <condition>
```

A condition is built from comparisons, combined with `AND`, `OR`, `NOT`, and
parentheses, with the conventional precedence `NOT` > `AND` > `OR` (so
`a = 1 AND b = 1 OR c = 1` means `(a = 1 AND b = 1) OR c = 1`, and
`NOT a = 1 AND b = 1` means `(NOT a = 1) AND b = 1`). Use parentheses
whenever you want anything else.

Comparison operators:

| Operator | Meaning |
|---|---|
| `=` or `==` | equal |
| `!=` or `<>` | not equal |
| `>` , `>=` | greater than / or equal |
| `<` , `<=` | less than / or equal |
| `LIKE` | pattern match — **see below, this is not SQL's `%`/`_` wildcard syntax** |

The left-hand side of a comparison can be a column, a qualified/bracketed
column, a literal number or string, or an arithmetic expression — so
`price * 1.1 > 100` is valid.

**`LIKE` is a regular expression, anchored only at the start.** `col LIKE
"<pattern>"` matches when Python's `re.match(pattern, value)` matches — i.e.
standard regex syntax (`.`, `*`, `+`, `[...]`, `^`, `$`, etc.), **not** SQL's
`%`/`_` wildcards, and the match only has to succeed at the *beginning* of
the string, not the whole string. `name LIKE "Jo"` matches `"John"` and
`"Joanne"`, not just an exact `"Jo"`; to require the pattern to match the
whole value, anchor it yourself with `$` (e.g. `"Jo$"`). To match a literal
substring that might contain regex special characters, escape them
(`.`→`\.`, etc.).

```sql
SELECT * FROM {csv:/data/people.csv}
WHERE age >= 18 AND (city = "Cairo" OR city = "Giza")
  AND NOT status = "inactive"
  AND email LIKE ".+@gmail\.com$";
```

### GROUP BY

```
GROUP BY <column>[, <column> ...]
```

Group columns can be plain/qualified/bracketed/positional columns or
arithmetic expressions. Every non-aggregated column in the select list must
also appear in `GROUP BY` — selecting a plain column that isn't grouped on
(and isn't wrapped in an aggregation function) is an error.

```sql
-- result columns are auto-named sum_amount and count_id
SELECT category, sum(amount), count(id)
FROM {csv:/data/orders.csv}
GROUP BY category;
```

### ORDER BY

```
ORDER BY <column> [ASC|DESC][, <column> [ASC|DESC] ...]
```

`ASC` is the default when no direction is given. Each item can be a plain
column, a bracketed/positional column, or an aggregation call (when
ordering grouped/aggregated results).

**Ordering by an aggregated column after `GROUP BY` means re-stating the
aggregation call, not its auto-generated result name.** A query grouping on
`sum(amount)` sorts with `ORDER BY sum(amount) DESC`, *not*
`ORDER BY sum_amount DESC` — the latter raises an error (`column sum_amount
is not in group by`) even though `sum_amount` is exactly the column name
that ends up in the result.

### LIMIT / TAIL

- `LIMIT n` — keep only the first `n` rows of the result.
- `TAIL n` — keep only the last `n` rows of the result.
- `LIMIT 0` / `TAIL 0` returns an empty result (same columns, no rows).

Only one of `LIMIT`/`TAIL` may be used per query.

---

## Aggregation functions

Called as `FUNC(column)`, or `FUNC(*)` — the only aggregation that accepts
`*` is `size`; writing `count(*)` (or any other function with `*`) is a
compile-time error.

| Function | Meaning |
|---|---|
| `sum` | Sum of values |
| `mean` | Average |
| `median` | Median |
| `min` | Minimum |
| `max` | Maximum |
| `count` | Count of non-null values |
| `nunique` | Number of distinct values |
| `std` | Standard deviation |
| `var` | Variance |
| `first` | First value in the group |
| `last` | Last value in the group |
| `prod` | Product of values |
| `sem` | Standard error of the mean |
| `size` | Size of the group (accepts `size(*)`) |
| `quantile` | Quantile |

You can use aggregation functions **with or without** `GROUP BY`:

- With `GROUP BY`, each group produces one result row.
- Without `GROUP BY`, every selected column must be an aggregation call;
  the whole table is then treated as a single group and the query returns
  one summary row (e.g. `SELECT mean(price), max(price) FROM ...;`).
- Mixing an aggregated column and a plain (non-aggregated, non-grouped)
  column in the select list without a `GROUP BY` is an error — group by the
  plain column, or drop it.

---

## Arithmetic expressions & computed columns

Standard arithmetic — `+ - * / %` — with conventional precedence
(`*`/`/`/`%` before `+`/`-`) and parentheses, usable anywhere an ordinary
column can appear: in the select list, `WHERE`, `GROUP BY`, and `ORDER BY`.

In the select list, name the result with `AS`:

```sql
SELECT price * quantity AS line_total FROM {csv:/data/orders.csv};
```

or leave it unnamed, in which case it gets an automatic, readable name
derived from the expression itself (e.g. `price * 2` becomes a column named
along the lines of `price_times_2`, and `(a + b) * c` becomes
`open_a_plus_b_close_times_c`):

```sql
SELECT price * 2 FROM {csv:/data/orders.csv};
```

Parentheses may group anywhere, including at the very start of an item:

```sql
SELECT (B8 - B4) / (B8 + B4) AS ndvi FROM {csv:/data/bands.csv};
```

---

## INSERT

```
INSERT INTO <datasource> [(<col1>, <col2>, ...)] VALUES (<v1>, <v2>, ...)[, (...)...];
```

Appends one or more rows to the destination; it never overwrites existing
data. Multiple value tuples insert multiple rows in one statement:

```sql
INSERT INTO {csv:/data/orders.csv} (id, customer, amount)
VALUES (101, "Alice", 49.99), (102, "Bob", 19.5);
```

The column list is optional; when omitted, the values are assigned to the
destination's columns in order.

## UPDATE

```
UPDATE <datasource> SET <col1> = <value1>[, <col2> = <value2> ...] [WHERE <condition>];
```

Reads the destination, assigns the new value(s) to every column named in
`SET`, but only for the rows matching `WHERE` (every row, if `WHERE` is
omitted), then writes the whole table back:

```sql
UPDATE {csv:/data/orders.csv}
SET status = "shipped"
WHERE id = 101;
```

## DELETE

```
DELETE FROM <datasource> [WHERE <condition>][;]
```

Removes the rows matching `WHERE` (every row, if `WHERE` is omitted) and
writes the remaining rows back. `DELETE` is the one statement whose
trailing `;` is optional.

```sql
DELETE FROM {csv:/data/orders.csv} WHERE status = "cancelled"
```

---

## TRAIN / TEST / PREDICT MODEL

Three statements that train a machine-learning model on a data source, score
it, and use it. Each compiles to a **standalone** Python script (pandas,
scikit-learn and joblib only, no QueryFlow import), so the code in the
Python view can be copied and run on any machine with those packages.
Executing the query in the app runs that same script locally.
Worked examples, including satellite data from Earth Engine, are in
[`ML_COMMANDS.md`](ML_COMMANDS.md).

```
TRAIN   MODEL <name> ON <datasource> TARGET <column>
        [FEATURES <column>, ...] [USING <algorithm>] [TYPE <kind>]
        [TEST_SIZE <fraction>] [WHERE <condition>];
TEST    MODEL <name> ON <datasource> [WHERE <condition>];
PREDICT MODEL <name> ON <datasource> [INTO <datasource>] [WHERE <condition>];
```

```sql
TRAIN MODEL churn ON {csv:/data/hotels.csv} TARGET is_canceled
      FEATURES lead_time, adr, hotel USING random_forest WHERE adr > 0;

TEST MODEL churn ON {csv:/data/hotels_2024.csv};

PREDICT MODEL churn ON {csv:/data/new_bookings.csv} INTO {csv:/data/scored.csv};
```

**TRAIN** fits the model on the rows `WHERE` keeps, saves it to
`models/<name>.joblib` (relative to the folder the script runs in; training
again under the same name replaces it), and returns a `metric`/`value` table:
algorithm, task, row counts and the scores on the held-out rows.

| Option | Meaning | Default |
|---|---|---|
| `TARGET` | Column to predict (required). Rows where it is empty are ignored. | |
| `FEATURES` | Columns the model learns from. May not include `TARGET`. | every other column |
| `USING` | `random_forest`, `decision_tree`, `knn`, `linear` (regression only) or `logistic` (classification only) | `random_forest` |
| `TYPE` | `classification` or `regression` | inferred: text, boolean, or integer columns with at most 10 distinct values are classification, anything else regression |
| `TEST_SIZE` | Fraction of rows held back for scoring, from 0 up to (not including) 1. `0` trains and scores on all rows. | `0.2` |

Missing numbers are replaced by the column median and missing text by the
most common value; text columns are one-hot encoded and a category not seen
in training is ignored at prediction time. The random split uses a fixed seed,
so the same data gives the same scores.

**TEST** loads the saved model and scores it on a labelled data source (one
that has the `TARGET` column the model was trained on): `accuracy`,
`precision`, `recall`, `f1` (weighted) for classification, `r2`, `mae`,
`rmse` for regression.

**PREDICT** returns the input rows with a `predicted_<target>` column added.
`INTO` also writes that table to a destination (files are overwritten;
a `sqlite` table is appended to, as for `SELECT ... INTO`). The data does not
need the `TARGET` column, only the `FEATURES` the model was trained on.

Data sources: `csv`, `excel`, `json`, `xml`, `html` and `sqlite`. MSSQL, Earth
Engine and the image/video sources are not supported here.

Notes:

- `TRAIN`, `TEST` and `PREDICT` are keywords only as the first word of a
  query, so `SELECT test FROM ...` still works. `MODEL`, `TARGET`, `FEATURES`,
  `USING`, `TYPE` and `TEST_SIZE` are not reserved at all.
- A column called like an aggregation function (`size`, `count`) can be
  written plainly in `TARGET`/`FEATURES`; in a `WHERE` it needs brackets, as
  everywhere else: `WHERE [size] > 30`.
- Only load `.joblib` files you trained yourself: joblib can run code when it
  loads a file.

---

## Gotchas & non-obvious behavior

A short list of things that look like they should work the way plain SQL
does, but don't quite:

- **String literals are double-quoted (`"text"`), not single-quoted.**
  `'text'` is a syntax error, not an alternate quoting style.
- **`LIKE` is a regex, not a SQL wildcard**, and only anchored at the
  start. See [WHERE](#where) above.
- **An aggregation call can't be given an `AS` alias.** `sum(amount) AS
  total` is a syntax error; only arithmetic expressions support `AS`. An
  aggregation's result column is always auto-named `<func>_<column>`
  (`sum_amount`, `count_id`, …), and `size(*)` becomes `size_rows`.
- **`ORDER BY` after `GROUP BY` sorts by the aggregation call itself, not
  by its auto-generated name** — `ORDER BY sum(amount) DESC`, not
  `ORDER BY sum_amount DESC`, even though `sum_amount` is the column name
  that actually appears in the result.
- **One statement per query.** Each `SELECT`/`INSERT`/`UPDATE`/`DELETE`
  is compiled and run on its own — there's no `;`-separated batch of
  several statements in one go. The exception is
  [`AREA` definitions](#named-areas), which come before a `SELECT`.
- **`COUNT(*)` is not valid** — only `SIZE(*)` accepts `*`; every other
  aggregation function needs an explicit column.
- **Aggregating without `GROUP BY`** only works if *every* selected column
  is an aggregation call; mixing in a plain column is an error rather than
  being silently broadcast across rows.
- **A second `AND`-ed condition inside an `ON` clause is a post-join filter,
  not a second join key** — functionally equivalent to a true multi-column
  join, but worth knowing if you're thinking about how a very large join
  will execute.
- **Coordinate tolerance on joins is name-based, not type-based.** Any join
  column named (as a whole token) `lat`, `latitude`, `lon`, `longitude`,
  `x`, or `y` automatically gets a ±0.0001 tolerance instead of exact
  equality — including a non-geographic column that happens to share one of
  those names.
- **`images`/`folder`/`image`, `video`, and `gee` sources are read-only** —
  they can be queried with `SELECT` but never used as an `INSERT`/`UPDATE`/
  `DELETE`/`INTO` destination.
- **Multiple GEE datasets are fetched concurrently**, not one after
  another — their results are still combined deterministically (joined on
  `time`) regardless of which network call happens to finish first.
- **`DELETE` is the only statement with an optional trailing `;`** — every
  other statement requires one.

---

## Worked examples

```sql
-- Everything from a CSV, newest 10 rows first by date
SELECT * FROM {csv:/data/orders.csv} ORDER BY order_date DESC LIMIT 10;

-- Join a local sales file to a remote GEE weather point, with
-- coordinate tolerance kicking in automatically on "lat"/"lon"
SELECT s.id, s.amount, w.temperature
FROM {csv:/data/sales.csv} AS s
JOIN {gee:my-project|ECMWF/ERA5/DAILY|2024-01-01|2024-12-31|31.2|30.0|1000} AS w
  ON s.lat = w.lat AND s.lon = w.lon;

-- Grouped aggregation with a filter; result columns are auto-named
-- sum_amount and mean_amount, and ORDER BY re-states the aggregation
-- call rather than using that auto-generated name
SELECT region, sum(amount), mean(amount)
FROM {csv:/data/sales.csv}
WHERE amount > 0
GROUP BY region
ORDER BY sum(amount) DESC;

-- Writing a query's result to a new file
SELECT customer_id, count(id)
INTO {csv:/data/customer_order_counts.csv}
FROM {csv:/data/orders.csv}
GROUP BY customer_id;

-- Bird-pose extraction from a folder of images
SELECT * FROM {images:/data/bird_photos};

-- Modifying existing data
UPDATE {sqlite:/data/app.db|orders} SET status = "archived" WHERE id <= 100;
DELETE FROM {sqlite:/data/app.db|orders} WHERE status = "archived";
```
