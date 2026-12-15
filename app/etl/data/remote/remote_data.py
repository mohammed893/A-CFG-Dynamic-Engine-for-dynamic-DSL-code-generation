from concurrent.futures import ThreadPoolExecutor
from pandas import DataFrame
from app.core.gee_path import Circle, area_reference, parse_gee_path
from app.etl.data.base_data_types import IExtractor, FieldPathBase
from app.etl.data.remote.gee.google_earth_api_data_collector import (
    GoogleEarthAPIDataCollector,
)


#: Sampling resolution, in metres, of an area query that does not give one.
DEFAULT_AREA_SCALE = 1000


def _fetch_all(fetch_one, items):
    """Run fetch_one(item) for every item in items (quality scan, item
    12/12: parallelize sequential I/O).

    Each call is an independent, I/O-bound Earth Engine network request
    (collector.collect()/collect_area()'s getRegion(...).getInfo()) with
    no data dependency on any other dataset's fetch - the results are
    only combined afterwards, by the auto-join loops just below each
    call site in extract(). They used to run one at a time in a plain
    for loop, so fetching N datasets took N times as long as fetching
    one, even though nothing required that. A thread pool is appropriate
    here specifically because each call spends almost all of its time
    blocked waiting on the network, not on the GIL - the same reasoning
    ai_assistant/ThreadScrapper.py already applies to its own per-dataset
    Playwright scraping via the same concurrent.futures.ThreadPoolExecutor.

    Returns results in `items` order - not completion order - via
    ThreadPoolExecutor.map()'s own ordering guarantee, so the auto-join
    loops see the exact same per-dataset ordering (and therefore the
    exact same joined output) they always have. A single item skips the
    pool entirely, since there's nothing to overlap.
    """
    if len(items) == 1:
        return [fetch_one(items[0])]
    with ThreadPoolExecutor(max_workers=min(len(items), 8)) as executor:
        return list(executor.map(fetch_one, items))


class GEEDataExtractor(FieldPathBase, IExtractor):
    def __init__(self, path: str):
        FieldPathBase.__init__(self, path)

    def extract(self) -> DataFrame:
        source = parse_gee_path(self.path)
        shape = source.shape
        datasets = list(source.datasets)

        if shape is None:
            # A single point
            collector = GoogleEarthAPIDataCollector(projectname=source.project)
            longitude, latitude = float(source.lon), float(source.lat)
            if source.scale is None:
                raise ValueError(
                    "A point query needs a positive scale (resolution in metres)."
                )

            def fetch(dataset):
                return collector.collect(
                    dataset=dataset,
                    start_date=source.start,
                    end_date=source.end,
                    longitude=longitude,
                    latitude=latitude,
                    scale=source.scale,
                )

        elif isinstance(shape, Circle):
            collector = GoogleEarthAPIDataCollector(projectname=source.project)
            # Sample small circles finely enough to get some pixels inside.
            scale = source.scale or min(DEFAULT_AREA_SCALE, shape.radius / 2)

            def fetch(dataset):
                return collector.collect_circle(
                    dataset=dataset,
                    start_date=source.start,
                    end_date=source.end,
                    longitude=shape.lon,
                    latitude=shape.lat,
                    radius=shape.radius,
                    scale=scale,
                )

        else:
            if area_reference(self.path):
                raise ValueError("AREA(name) only works inside a compiled query.")
            collector = GoogleEarthAPIDataCollector(projectname=source.project)

            def fetch(dataset):
                return collector.collect_area(
                    dataset=dataset,
                    start_date=source.start,
                    end_date=source.end,
                    coordinates=[list(point) for point in shape.points],
                    scale=source.scale or DEFAULT_AREA_SCALE,
                )

        dfs = _fetch_all(fetch, datasets)

        # Single dataset
        if len(dfs) == 1:
            return dfs[0]

        # Auto join multiple datasets
        from app.etl.core import join

        result = dfs[0]

        for df in dfs[1:]:
            result = join(
                result,
                df,
                "time",
                "time",
                how="outer",
            )

        return result
