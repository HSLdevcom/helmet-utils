# helmet-utils

Repository for the processing and adjusting of data used by Helmet. Can be used as a Python library, or through the command line. 

Can be used to add height data to an Emme/Helmet network, which requires a Maanmittauslaitos API key from: https://www.maanmittauslaitos.fi/rajapinnat/api-avaimen-ohje

Zone data and lam data functions are still a work in progress, and issues may emerge. Also, when exporting a scenario, make sure that all the necessary files have been exported before importing to EMME.

## Installation and updating

You can install the package directly from the GitHub repository using pip. **EMME libraries are not required**, so you do not need to, and probably should not use the Python delivered with EMME:

```sh
python -m pip install git+https://github.com/HSLdevcom/helmet-utils.git
```

Install the optional plotting dependency for LAM workflows with the `lam` extra,
or the machine-learning dependencies for zonedata prediction with the
`prediction` extra:

```sh
python -m pip install "helmet_utils[lam]"
python -m pip install "helmet_utils[prediction]"
```

To update the package, first uninstall it, then reinstall. This is to circumvent version numbering issues

```sh
python -m pip uninstall helmet-utils
python -m pip install git+https://github.com/HSLdevcom/helmet-utils.git
```

## Usage as a Python Library

To use `helmet_utils` as a Python library, you can import the necessary classes and functions in your Python script.

Adding height data to a network:

```python
from helmet_utils.network import scenario_reader

API_KEY = 'your_api_key'

def main():
    # Initialize the ScenarioReader with the path to your scenario directory
    scenario = scenario_reader.get_emme_scenario('path/to/scenario_directory')

    # Perform operations on the scenario, such as adding gradients
    scenario.add_gradients(api_key=API_KEY, processors=4)  # Currently supports 2 or 4 processors
    scenario.export('output_folder')

# When writing gradients to a network, you must protect your code like this
if __name__ == "__main__":
    main()
```

You can access the road or transit networks as GeoDataFrame -like objects. Here is how you can print information about centroids:

```python
from helmet_utils.network import scenario_reader

def main():
    # Initialize the ScenarioReader with the path to your scenario directory
    scenario = scenario_reader.get_emme_scenario('path/to/scenario_directory')

    # Get the network and transit objects
    network = scenario.network
    transit = scenario.transit

    # Print the total number, and the attributes of the first 10 centroids
    print(len(network.centroids))
    print(network.centroids.head(10))

# Doing this is good practice even when not required
if __name__ == "__main__":
    main()

```

You can easily add automatic traffic counts to the network. The aht and iht values are calculated as the mean maximum full hour traffic counts (7:00 to 8:00 or 8:00 to 9:00 for aht, whichever is larger) multiplied by 1.2. This is because FinTraffic's historical data only includes full hours. This could be fixed by processing the raw data.

```python
from helmet_utils.network import scenario_reader

def main():
    # Initialize the ScenarioReader with the path to your scenario directory
    scenario = scenario_reader.get_emme_scenario('path/to/scenario_directory')

    # Get the network and transit objects
    network = scenario.network

    network.add_lam_data()
    network.export_extra_links('output_folder')
    network.export_netfield_links('output_folder')

if __name__ == "__main__":
    main()

```

It is also possible to recalculate zone input data based on predrawn zone geometries and landcover raster data. The zonedata operations require an installation of rasterio and rasterstats. The installation of these libraries can be tricky, but you can contact the maintainer of this helmet-utils for help if needed.

A user can split existing zones into new ones using a GIS program, assigning the target zone-ID column to match the centroid IDs. The modified zones can then be used to recalculate landuse data. Population data is also adjusted according to landuse information, but should be manually adjusted afterwards.


```python
from helmet_utils.zonedata import zonedata_reader

def main():
    zonedata = zonedata_reader.get_helmet_zonedata(
        "2023",
        zones_filepath="source_zones.gpkg",
        landcover_filepath="landcover.tif",
    )
    zonedata.recalculate_zonedata(
        output_path="2023_new",
        new_zones_filename="redrawn_zones.gpkg",
        area_changes={292: [292, 295]},
        original_zone_id="sijoittelualue_id",
        new_zone_id="zone_id",
    )

if __name__ == "__main__":
    main()

```

Optionally, you can let the program redraw zone geometries automatically from added centroids

```python
from helmet_utils.network import scenario_reader
from helmet_utils.zonedata import zonedata_reader

def main():
    zonedata = zonedata_reader.get_helmet_zonedata("2023")
    scenario = scenario_reader.get_emme_scenario("scenario/folder/with/added/centroids")
    zonedata.recalculate_zonedata(
        output_path="2023_new",
        split_areas=True,
        network=scenario.network,
        original_zone_id="SIJ2019",
        new_zone_id="SIJ2023",
    )

if __name__ == "__main__":
    main()

```

You can set ```recalculate_zonedata(distribute_using_building_data=False)``` if you do not want to use the Ryhti API to distribute data to the split zones, and instead distribute based on CORINE Landcover data. This may be useful when dealing with predicted population data in areas where buildings have not yet been built.

### Automatically splitting zones with a population/workplace target

`ZoneData.split_zones_and_recalculate` can place new centroids in selected zones based on RYHTI
building locations, then create Voronoi zone geometries and recalculate
zonedata. It uses floor-area-weighted K-means to locate building clusters, so
the `prediction` extra (which installs scikit-learn) is required:

```sh
python -m pip install "helmet_utils[prediction]"
```

For each selected zone, the splitter adds its population and workplace totals.
With `wrk_pop_target`, zones at or below the target do not get new cluster
centroids; larger zones
`ceil((population + workplaces) / wrk_pop_target)` will be split into new ones. For example,
with a target of 5,000, a zone with 12,000 residents and workplaces requests
three clusters. This is a heuristic for choosing the cluster count, not a
guarantee that every resulting zone meets the target. The splitter fetches
RYHTI building data for the selected zones, so that data must be available to
the process.

```python
from helmet_utils.network import scenario_reader
from helmet_utils.zonedata import zonedata_reader

zonedata = zonedata_reader.get_helmet_zonedata("2023")
scenario = scenario_reader.get_emme_scenario("path/to/scenario_directory")

zonedata.split_zones_and_recalculate(
    network=scenario.network,
    zones_to_split=[101, 102, 103],
    wrk_pop_target=5000,
    num_splits=None,
    output_path="split_zonedata",
)
```

`zones_to_split` contains the current zone IDs used by the zonedata and the
`new_zone_id` column (default `SIJ2023`). Set `original_zone_id` and
`new_zone_id` when using custom zone identifier columns. The network is
modified in place: the first new centroid replaces the existing zone
centroid, and additional centroids receive new IDs. The method writes split
zone geometries and recalculated zonedata under `output_path`.

To request the same number of clusters for every selected zone instead of
using the population/workplace target, set `wrk_pop_target=None` and provide
`num_splits`:

```python
zonedata.split_zones_and_recalculate(
    network=scenario.network,
    zones_to_split=[101, 102, 103],
    wrk_pop_target=None,
    num_splits=4,
    output_path="split_zonedata",
)
```

Exactly one of `wrk_pop_target` and `num_splits` must be set. `use_wild_numbers`
defaults to `True` and it will use centroid numbers specified as wild in [helmet-docs](https://hsldevcom.github.io/helmet-docs/emme_verkko.html#solmunumerot); set it to `False` to
allocate new centroid numbers based on zone's ID instead, using free centroid numbers. Review the generated geometries and
recalculated values before using them.


A common issue that may emerge is that a GeoPandas function turns the EmmeNetwork object into a GeoDataFrame object. Please notify of these issues or create a pull request fixing the issue. In the mean time, you can reassign the variable like this:

```python
fixed_network = emme_network.EmmeNetwork(network_that_has_become_geodataframe)
```




## Usage through the Command Line

You can also use `helmet_utils` through the command line, although some features are currently not available. The command line interface is a work in progress and is not thoroughly tested. Contributions are very welcome!

The following command adds height data to the network:

```sh
python -m helmet_utils network add-height --scenario_folder path/to/scenario_folder --api-key your_api_key --processors 4 --output-folder output_folder
```

The following command recalculates zonedata based on provided inputs:

```sh
python -m helmet_utils zonedata recalculate-zonedata --zonedata-folder path/to/zonedata_folder --output-folder output_folder --zones path/to/new_zones.gpkg --area-changes "{\"1\":[1,4,5],\"2\":[2,3]}"
```

Or, to split zones automatically based on the locations of added centroids:

```sh
python -m helmet_utils zonedata recalculate-zonedata --zonedata-folder path/to/zonedata_folder --output-folder output_folder --network-folder path/to/scenario_folder --split-zones
```

The source zone GeoPackage and landcover raster default to the files bundled with the package. Override them with `--source-zones` and `--landcover`. `--zones` is the target GeoPackage for manual recalculation. For non-HELMET schemas, set `--original-zone-id` and `--new-zone-id` to the corresponding columns; automatic splitting can also update a separate ID column with `--zone-id-column`.

### Command Line Arguments

#### `add_height` Command

- `--scenario_folder`: Path to the exported EMME scenario/network folder.
- `--api_key`: Maanmittauslaitos API key for reading height data.
- `--processors`: Number of processors to use (default is 2).
- `--output_folder`: Folder to save the updated network (optional).

#### `recalculate_zonedata` Command

- `--zonedata-folder`: Path to the original zonedata folder for a specific year.
- `--output-folder`: Folder to save recalculated zonedata (defaults to `recalculated_zonedata`).
- `--zones`: Target `.gpkg` file with new/split geometries (required for manual recalculation).
- `--source-zones`: Optional source zone `.gpkg`; defaults to the bundled zone file.
- `--landcover`: Optional landcover raster; defaults to the bundled raster.
- `--area-changes`: Optional JSON mapping of source zone IDs to lists of target zone IDs.
- `--original-zone-id` / `--new-zone-id`: Source and target ID columns (defaults: `SIJ2019` / `SIJ2023`).
- `--zone-id-column`: Additional target ID column to update during automatic splitting (default: `SIJ_ID`).
- `--network-folder`: Exported EMME scenario with added centroids (required with automatic splitting).
- `--split-zones`: Split zones based on the locations of the added centroids.

For more information on the available commands and options, run:

```sh
python -m helmet_utils --help
```
## Feature Requests and Support

We welcome feature requests and suggestions! Please submit your requests by opening an issue on our GitHub repository:

[https://github.com/HSLdevcom/helmet-utils/issues](https://github.com/HSLdevcom/helmet-utils/issues)

Alternatively, you can contact us via email.


