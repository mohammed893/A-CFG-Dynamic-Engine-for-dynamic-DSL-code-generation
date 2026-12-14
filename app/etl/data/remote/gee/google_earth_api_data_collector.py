import ee
import pandas as pd


class GoogleEarthAPIDataCollector:
    def __init__(self, projectname):
        ee.Authenticate()
        ee.Initialize(project=projectname)

    def collect(self, dataset, start_date, end_date, longitude, latitude, scale):
        """Collect data from Earth Engine for a single point, for whatever
        dataset was requested.

        Known-issue fix (point-coordinate query form always errored,
        hardcoded to the wrong dataset): this method used to take no
        `dataset` argument at all and unconditionally query
        "ECMWF/ERA5_LAND/DAILY_AGGR" via __load_data_from_dataset, then
        run its result through __process_data - which only knows how to
        derive ERA5-specific weather columns (temperature_2m,
        soil_temperature_level_1, ...) and raises a KeyError against any
        other dataset's bands. Worse, GEEDataExtractor.extract() (the only
        caller, in remote_data.py) always calls this with a
        `dataset=<requested dataset>` keyword argument - which this
        method's old signature didn't accept at all, so every call raised
        a TypeError before ever reaching Earth Engine, regardless of what
        dataset was asked for.

        Now routes through __load_generic_dataset, the same
        band-homogenizing, arbitrary-dataset loader collect_area() already
        uses (successfully) for the AREA(...) polygon form - so a point
        query behaves the same way as an area query for any dataset, not
        just ERA5.

        Quality-scan cleanup: the old ERA5-specific path this method used
        to call (__load_data_from_dataset -> __process_data -> the
        DataProcessor class in data_processor.py) became unreachable the
        moment this fix landed, and nothing else in the codebase called
        it either - so, rather than leave ~90 lines of dead weather-column
        derivation sitting next to the live code, it's been deleted along
        with data_processor.py. Recoverable from git history if that
        derivation is ever wanted again.
        """
        return self.__load_generic_dataset(
            dataset, start_date, end_date, longitude, latitude, scale
        )

    def collect_area(self, dataset, start_date, end_date, coordinates, scale=1000):
        """Collect data from Earth Engine for a polygon area."""
        
        # Auto-close the ring if needed
        if coordinates[0] != coordinates[-1]:
            coordinates.append(coordinates[0])
        
        polygon = ee.Geometry.Polygon([coordinates])
        
        return self.__load_area_from_dataset(
            dataset, start_date, end_date, polygon, scale
        )

    def collect_circle(
        self, dataset, start_date, end_date, longitude, latitude, radius, scale
    ):
        """Collect data from Earth Engine for a circle of `radius` metres."""
        circle = ee.Geometry.Point([longitude, latitude]).buffer(radius)
        return self.__load_area_from_dataset(
            dataset, start_date, end_date, circle, scale
        )
    
    def __load_area_from_dataset(self, dataset, start_date, end_date, region, scale):
        """Load any Earth Engine dataset for an area."""
        try:
            collection = ee.ImageCollection(dataset).filterDate(start_date, end_date)
            if collection.limit(1).size().getInfo() == 0:
                return pd.DataFrame()
        except ee.EEException as e:
            if "found 'Image'" in str(e):
                collection = ee.ImageCollection([ee.Image(dataset)])
            else:
                raise e

        first_image_bands = ee.Image(collection.first()).bandNames()
        collection = collection.select(first_image_bands)

        data = collection.getRegion(region, scale).getInfo()
        if not data or len(data) < 2:
            return pd.DataFrame()

        df = pd.DataFrame(data[1:], columns=data[0])
        if "time" in df.columns:
            df["date"] = df["time"].apply(
                lambda x: pd.to_datetime(x / 1000, unit="s").date()
            )

        cols = [c for c in df.columns if c not in ["time", "longitude", "latitude"]]
        cols = cols + [c for c in ["time", "longitude", "latitude"] if c in df.columns]
        df = df[cols]

        return df

    def __load_generic_dataset(
        self, dataset, start_date, end_date, longitude, latitude, scale
    ):
        """Load any Earth Engine dataset for a point, returning all bands."""
        point = ee.Geometry.Point([longitude, latitude])

        try:
            collection = ee.ImageCollection(dataset).filterDate(start_date, end_date)
            # Check if collection is empty. This triggers the API call which might fail if dataset is an Image.
            if collection.limit(1).size().getInfo() == 0:
                return pd.DataFrame()
        except ee.EEException as e:
            # Handle case where dataset is a single Image (e.g. OSU/GIMP/2000_IMAGERY_MOSAIC)
            if "found 'Image'" in str(e):
                collection = ee.ImageCollection([ee.Image(dataset)])
            else:
                raise e

        # Handle heterogeneous collections like Sentinel-1 GRD (different polarization modes: HH/HV vs VV/VH)
        if "COPERNICUS/S1" in dataset:
            # For Sentinel-1, use mosaic to merge all images and handle heterogeneous bands
            # This creates a composite of all images, which works even with different polarization modes
            image = collection.mosaic()
            # Convert single image back to collection for getRegion()
            collection = ee.ImageCollection([image])
        else:
            # For other datasets, try standard band homogenization
            try:
                first_image_bands = ee.Image(collection.first()).bandNames()
                collection = collection.select(first_image_bands)
            except ee.EEException:
                # If band selection fails, use the collection as-is
                pass

        data = collection.getRegion(point, scale).getInfo()
        if not data or len(data) < 2:
            return pd.DataFrame()

        df = pd.DataFrame(data[1:], columns=data[0])
        if "time" in df.columns:
            df["date"] = df["time"].apply(lambda x: pd.to_datetime(x / 1000, unit="s").date())

        # Reorder columns to put location and time at the end
        cols = [c for c in df.columns if c not in ["time", "longitude", "latitude"]]
        cols = cols + [c for c in ["time", "longitude", "latitude"] if c in df.columns]
        df = df[cols]

        return df
