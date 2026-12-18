# Machine learning in QueryFlow: TRAIN, TEST and PREDICT

Three statements that train a model on a data source, score it, and use it to
predict. Like every QueryFlow statement they compile to a short Python script
that the **Python view** shows before you run it. The scripts use only
`pandas`, `scikit-learn` and `joblib`, so you can copy one out of the app and
run it on any machine with those packages ([see below](#running-a-script-outside-queryflow)).

```sql
TRAIN   MODEL <name> ON <datasource> TARGET <column> [options] [WHERE ...];
TEST    MODEL <name> ON <datasource> [WHERE ...];
PREDICT MODEL <name> ON <datasource> [INTO <datasource>] [WHERE ...];
```

- [Quick reference](#quick-reference)
- [Example 1: satellite data from Google Earth Engine](#example-1-satellite-data-from-google-earth-engine)
- [Example 2: the same workflow offline](#example-2-the-same-workflow-offline)
- [Example 3: comparing algorithms](#example-3-comparing-algorithms)
- [Example 4: saving predictions](#example-4-saving-predictions)
- [Running a script outside QueryFlow](#running-a-script-outside-queryflow)
- [Error messages you may meet](#error-messages-you-may-meet)
- [Limits and tips](#limits-and-tips)

## Before you start

- Install the dependencies: `pip install -r requirements.txt` (this adds
  `scikit-learn` and `joblib`).
- **One statement per query.** Put each statement in its own tab, or run them
  one at a time.
- **Paths:** write them with forward slashes (`F:/data/file.csv`). The examples
  below use paths relative to the folder you start the app from, and the demo
  files in [`testing_datasets/ml_demo/`](../testing_datasets/ml_demo/).
- **Models** are saved in a `models/` folder inside the folder the app was
  started from (`models/<name>.joblib`). Training again under the same name
  replaces the model.

## Quick reference

| Statement | What it does | Result table |
|---|---|---|
| `TRAIN MODEL` | Fits a model on the rows `WHERE` keeps and saves it. | Settings and scores on rows held back for scoring. |
| `TEST MODEL` | Loads a saved model and scores it on labelled data. | Scores. |
| `PREDICT MODEL` | Loads a saved model and predicts for new rows. | The input rows plus `predicted_<target>`. |

**`TRAIN` options** (any order, all before `WHERE`):

| Option | Meaning | Default |
|---|---|---|
| `TARGET col` | The column to predict. Required. Rows where it is empty are ignored. | |
| `FEATURES a, b, c` | Columns the model learns from. May not contain `TARGET`. | every other column |
| `USING algo` | `random_forest`, `decision_tree`, `knn`, `linear` (regression only), `logistic` (classification only) | `random_forest` |
| `TYPE kind` | `classification` or `regression`. | guessed from the target: text, true/false, or whole numbers with at most 10 distinct values mean classification, anything else regression |
| `TEST_SIZE n` | Fraction of rows held back for scoring, from 0 up to but not including 1. `0` trains and scores on all rows. | `0.2` |

**`PREDICT` option:** `INTO <datasource>` also writes the result table.

**`WHERE` always goes last**, after the other options. It uses the same
conditions as `SELECT`.

**Scores**

- Classification: `accuracy`, `precision`, `recall`, `f1` (precision, recall and f1 are weighted by class size).
- Regression: `r2` (1.0 is perfect), `mae` (average miss), `rmse` (average miss, punishing big misses more).

**Data sources:** `csv`, `excel`, `json`, `xml`, `html`, `sqlite`. Earth Engine,
MSSQL and the image/video sources are not read directly; save them to a file
first with `SELECT ... INTO` (Example 1).

**Algorithms**

| `USING` | Task | Notes |
|---|---|---|
| `random_forest` | both | Good default. No scaling needed. |
| `decision_tree` | both | Fast and easy to reason about; can overfit. |
| `knn` | both | Predicts from the most similar rows. Numbers are scaled first. |
| `linear` | regression | Straight-line fit. Often hard to beat when the relationship is simple. |
| `logistic` | classification | The classification counterpart of `linear`. |

Missing numbers are filled with the column median and missing text with the most
common value. Text columns are turned into one 0/1 column per category. A
category the model never saw in training is ignored at prediction time.

---

## Example 1: satellite data from Google Earth Engine

Goal: learn to estimate a day's mean air temperature at a point near Suez from
other satellite-derived variables, then check it on a different year.

**Setup (once).** You need a Google Cloud project with the Earth Engine API
enabled, and to sign in. If the app fails with `WinError 193` on Windows, sign
in once from a terminal, then use the app normally:

```powershell
python -c "import ee; ee.Authenticate(auth_mode='localhost')"
```

Replace `YOUR_PROJECT` below with your project ID.

**Step 0: look at what the dataset returns** (a short range):

```sql
SELECT * FROM {gee:YOUR_PROJECT|ECMWF/ERA5/DAILY|2018-01-01|2018-01-08|32.55|29.97|10000};
```

**Step 1: save a year for training, a year for testing, and a week to predict.**
`SELECT ... INTO` overwrites its file, so use one query and one file per period.
Run each one by itself:

```sql
SELECT * INTO {csv:gee_train.csv}
FROM {gee:YOUR_PROJECT|ECMWF/ERA5/DAILY|2018-01-01|2018-12-31|32.55|29.97|10000};
```
```sql
SELECT * INTO {csv:gee_test.csv}
FROM {gee:YOUR_PROJECT|ECMWF/ERA5/DAILY|2019-01-01|2019-12-31|32.55|29.97|10000};
```
```sql
SELECT * INTO {csv:gee_new.csv}
FROM {gee:YOUR_PROJECT|ECMWF/ERA5/DAILY|2020-06-01|2020-06-07|32.55|29.97|10000};
```

**Step 2: train.** The `FEATURES` list matters here. Without it the model would
also use the `id` column (a date string such as `20190101`), which has nothing
to teach it.

```sql
TRAIN MODEL gee_temp ON {csv:gee_train.csv}
  TARGET mean_2m_air_temperature
  FEATURES dewpoint_2m_temperature, surface_pressure, mean_sea_level_pressure,
           u_component_of_wind_10m, v_component_of_wind_10m;
```

In a test run this gave `r2` 0.88 and `mae` 1.45 on the held-back days
(291 days trained on, 73 scored).

**Step 3: test on the unseen year.**

```sql
TEST MODEL gee_temp ON {csv:gee_test.csv};
```

Test run: `r2` 0.83, `mae` 1.89 over 364 days. A slightly lower score than in
training is normal: these are days the model has never seen.

**Step 4: predict the week.** The file already contains the real temperature, so
you can compare it with the new `predicted_mean_2m_air_temperature` column:

```sql
PREDICT MODEL gee_temp ON {csv:gee_new.csv};
```

Test run: predictions of 296.6 to 300.7 K against actual values of 297.8 to
300.0 K. Earth Engine temperatures are in **Kelvin**; subtract 273.15 for °C.

> **Why `ECMWF/ERA5/DAILY` and not `ECMWF/ERA5_LAND/DAILY_AGGR`?** ERA5-Land
> returns 150 bands per day, and Earth Engine's memory limit allows only about a
> month of it in one request (a 31-day request works, 59 days fails with "User
> memory limit exceeded"). `ECMWF/ERA5/DAILY` has 9 bands, so a full year takes
> a few seconds. It ends in 2020, so keep the dates before that. With ERA5-Land,
> use ranges of about a month.

---

## Example 2: the same workflow offline

No Earth Engine account needed. `testing_datasets/ml_demo/era5_suez_*.csv`
holds **simulated** daily data shaped like ERA5-Land output for the same point
(2021 to 2023 for training, 2024 for testing, one week of 2025 without the
temperature column).

Look at it:

```sql
SELECT * FROM {csv:testing_datasets/ml_demo/era5_suez_train.csv} LIMIT 5;
```

Train, using three variables:

```sql
TRAIN MODEL suez_temp ON {csv:testing_datasets/ml_demo/era5_suez_train.csv}
  TARGET temperature_2m
  FEATURES dewpoint_temperature_2m, skin_temperature, surface_pressure;
```
Result: `r2` 0.992, `mae` 0.59 (876 rows trained on, 219 scored).

Test it on the next year:

```sql
TEST MODEL suez_temp ON {csv:testing_datasets/ml_demo/era5_suez_test.csv};
```
Result: `r2` 0.992, `mae` 0.59 over 366 days.

Predict a week with no temperature column:

```sql
PREDICT MODEL suez_temp ON {csv:testing_datasets/ml_demo/era5_suez_new.csv};
```
The table gains `predicted_temperature_2m`, about 281 to 282.6 K for early January.

**Train on part of the data with `WHERE`** (only days with high pressure; note
`WHERE` is last):

```sql
TRAIN MODEL suez_high_pressure ON {csv:testing_datasets/ml_demo/era5_suez_train.csv}
  TARGET temperature_2m
  FEATURES dewpoint_temperature_2m, skin_temperature
  WHERE surface_pressure > 101000;
```
`WHERE` kept 878 of the 1095 rows: 702 trained on, 176 scored (`r2` 0.99).

**Use every row for training** with `TEST_SIZE 0`. The scores are then measured on
the same rows the model learned from, so they look better than they should
(`r2` 0.999 here). Use this when you only want the final model, and score it
with `TEST MODEL` on other data:

```sql
TRAIN MODEL suez_all ON {csv:testing_datasets/ml_demo/era5_suez_train.csv}
  TARGET temperature_2m
  FEATURES dewpoint_temperature_2m, skin_temperature, surface_pressure
  TEST_SIZE 0;
```

---

## Example 3: comparing algorithms

Train the same data with each algorithm and compare the `r2` rows. On the
offline data above (same three features, same 20% held back):

```sql
TRAIN MODEL suez_rf  ON {csv:testing_datasets/ml_demo/era5_suez_train.csv}
  TARGET temperature_2m FEATURES dewpoint_temperature_2m, skin_temperature, surface_pressure
  USING random_forest;
```

Replace `random_forest` with each of the others to get:

| `USING` | `r2` | `mae` |
|---|---|---|
| `random_forest` | 0.992 | 0.590 |
| `decision_tree` | 0.986 | 0.780 |
| `knn` | 0.991 | 0.626 |
| `linear` | 0.993 | 0.559 |

Here the simple `linear` model wins, because the simulated temperature really
does depend on the other variables in a straight-line way. Real data is not
always that kind, which is why comparing is cheap and worth doing. To compare
on a fair footing, use `TEST MODEL` on the same unseen file for each model.

---

## Example 4: saving predictions

`INTO` writes the prediction table to any supported destination. Files are
overwritten; a SQLite table is appended to. These use the `suez_temp` model from
Example 2:

```sql
PREDICT MODEL suez_temp ON {csv:testing_datasets/ml_demo/era5_suez_new.csv}
  INTO {csv:suez_predicted.csv};
```
```sql
PREDICT MODEL suez_temp ON {csv:testing_datasets/ml_demo/era5_suez_new.csv}
  INTO {json:suez_predicted.json};
```
```sql
PREDICT MODEL suez_temp ON {csv:testing_datasets/ml_demo/era5_suez_new.csv}
  INTO {sqlite:results.db|suez_predicted};
```

Combine it with `WHERE` to predict only part of a file, for example the days
with high pressure (4 of the 7 days). `INTO` comes before `WHERE`:

```sql
PREDICT MODEL suez_temp ON {csv:testing_datasets/ml_demo/era5_suez_new.csv}
  INTO {csv:suez_high_pressure.csv}
  WHERE surface_pressure > 101300;
```

SQLite works as a source too, written `{sqlite:<file>|<table>}`. For example, if
`satellite.db` has a `readings` table with the same columns as the demo file:

```sql
TRAIN MODEL from_db ON {sqlite:satellite.db|readings}
  TARGET temperature_2m
  FEATURES dewpoint_temperature_2m, skin_temperature, surface_pressure;
```

---
## Running a script outside QueryFlow

The Python view shows exactly what runs. Copy it, save it as `train.py`, and run

```sh
pip install pandas scikit-learn joblib
python train.py
```

on any machine, with no QueryFlow installed. The script writes the model to
`models/<name>.joblib` next to where you run it. A `TEST` or `PREDICT` script
needs that file, so copy the `models/` folder along with it. The script leaves
its table in a variable called `transformed_data`; add `print(transformed_data)`
at the end to see it in a terminal.

The saved file is a normal scikit-learn pipeline with a few settings next to it,
so you can also use it in your own code:

```python
import joblib

bundle = joblib.load("models/gee_temp.joblib")
bundle["pipeline"].predict(new_rows[bundle["features"]])
```

`bundle` also holds `"target"`, `"task"` and `"algorithm"`.

> Only load `.joblib` files you trained yourself. Loading one can run code.

## Error messages you may meet

| You see | What it means |
|---|---|
| `TRAIN MODEL needs a TARGET column` | Add `TARGET <column>`. |
| `Unknown algorithm 'x'` | Use one of the five names above. |
| `The 'linear' algorithm cannot do classification` | You gave `TYPE classification` with `linear` (or `regression` with `logistic`). |
| `linear only does regression, but the TARGET column looks like categories` | The target is text or has few whole-number values; pick another algorithm or add `TYPE`. |
| `TARGET 'y' is also listed in FEATURES` | A model cannot learn from the answer it has to predict. |
| `TEST_SIZE must be at least 0 and less than 1` | Use a fraction such as `0.2`. |
| `TARGET is not an option of TEST MODEL` | `TEST` takes only `ON` and `WHERE`; `PREDICT` also takes `INTO`; `TRAIN` takes the options in the table above. |
| `A 'gee' data source cannot be read by model statements` | Save it to a file with `SELECT ... INTO` first. |
| `No trained model at models/x.joblib. Run TRAIN MODEL x first.` | The name is wrong, or the app was started from a different folder than the one you trained in. |
| `The data is missing column(s): [...]` | The file for `TEST` or `PREDICT` lacks a column the model was trained on. |
| `Syntax error at token 'USING'` after a `WHERE` | `WHERE` must be the last part of the statement. |

## Limits and tips

- **One statement per query.** Several statements in one query give a syntax error.
- **`WHERE` goes last**, after `TARGET`, `FEATURES`, `USING` and the other options.
- **Column names** that match an aggregation function (`size`, `count`, `first`)
  work as they are in `TARGET` and `FEATURES`, but need brackets inside `WHERE`
  (`WHERE [size] > 30`). Names with spaces need brackets everywhere: `[unit price]`.
- **Words that are safe as column names:** `test`, `train`, `predict`, `model`,
  `target`, `features`, `using`, `type`. They are special only in their place in
  a model statement (and the first three only as the first word of a query).
- **Classification.** All the demo data here predicts a number (regression). To
  predict a category instead, point `TARGET` at a column of text, true/false, or a
  few whole numbers, such as a land-cover class. The task is then classification
  and the scores are `accuracy`, `precision`, `recall` and `f1`. A whole-number
  column that is really a quantity can be forced with `TYPE regression`; `TYPE
  classification` does the opposite. For example (illustrative file name):
  `TRAIN MODEL crop ON {csv:fields.csv} TARGET crop_type FEATURES ndvi, evi;`
- **Row order.** The 80/20 split is random but uses a fixed seed, so the same data
  and options give the same scores every time.
- **Time columns.** A date or time column is treated like text, one category per
  distinct value, which rarely helps. Leave it out of `FEATURES`.
- **Small data.** With only a handful of rows the held-back part is tiny and the
  scores jump around. Use more rows, or `TEST_SIZE 0` and score with `TEST MODEL`
  on separate data.
- **Not for private data.** `.joblib` files are not encrypted and not safe to load
  from untrusted sources.
