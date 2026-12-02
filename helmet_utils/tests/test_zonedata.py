from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Point, Polygon

import helmet_utils.zonedata.zonedata as zonedata_module
import helmet_utils.utility_functions.ryhti as ryhti_module
from helmet_utils.network.emme_network import EmmeNetwork, Node
from helmet_utils.zonedata.zonedata import ZoneData
from helmet_utils.zonedata.zonedata_reader import ZoneDataReader
from helmet_utils.utility_functions.ryhti import get_ryhti_clusters_within_zone


def _make_zonedata():
    zones = gpd.GeoDataFrame(
        {"SIJ2019": [1], "SIJ2023": [1]},
        geometry=[Polygon([(0, 0), (10, 0), (10, 10), (0, 10)])],
        crs="EPSG:3067",
    )
    landuse = pd.DataFrame({"zone": [1], "area": [100.0]})
    population = pd.DataFrame({"total": [12]}, index=pd.Index([1], name="zone"))
    workplace = pd.DataFrame({"total": [8]}, index=pd.Index([1], name="zone"))
    education = pd.DataFrame(
        {"compreh": [1], "secndry": [2], "tertiary": [3]},
        index=pd.Index([1], name="zone"),
    )
    return ZoneData(
        landuse=landuse,
        population=population,
        workplace=workplace,
        education=education,
        bikes=None,
        parking=None,
        car=None,
        car_cost=None,
        external=None,
        park_and_ride=None,
        transit_cost=None,
        trucks=None,
        zones=zones,
        landcover_file=None,
        file_dict={"pop": "population.pop", "wrk": "work.wrk"},
    )


def test_splitter_creates_split_centroids_from_ryhti_clusters(monkeypatch):
    zonedata = _make_zonedata()
    network = EmmeNetwork({1: Node(1, Point(0, 0), 0, 0, 0, "zone-1", is_centroid=1)}, {})
    captured = {}

    def fake_get_clusters(*args, **kwargs):
        captured["n_clusters"] = args[2]
        return np.array([[0.0, 0.0], [10.0, 10.0]])

    def fake_create_new_centroids_in_zone(zone_id, centroid_geoms, replace_existing=True, use_wild_numbers=True):
        captured["zone_id"] = zone_id
        captured["centroids"] = [(point.x, point.y) for point in centroid_geoms]
        captured["replace_existing"] = replace_existing
        captured["use_wild_numbers"] = use_wild_numbers

    def fake_recalculate_zonedata(*args, **kwargs):
        captured["recalc_kwargs"] = kwargs

    network.create_new_centroids_in_zone = fake_create_new_centroids_in_zone
    monkeypatch.setattr(zonedata, "recalculate_zonedata", fake_recalculate_zonedata)
    monkeypatch.setattr(zonedata_module, "get_ryhti_clusters_within_zone", fake_get_clusters)

    zonedata.split_zones_and_recalculate(
        network,
        zones_to_split=[1],
        wrk_pop_target=10,
        num_splits=None,
        use_wild_numbers=False,
        output_path="split-output",
    )

    assert captured["zone_id"] == 1
    assert captured["n_clusters"] == 2
    assert len(captured["centroids"]) == 2
    assert captured["replace_existing"] is True
    assert captured["use_wild_numbers"] is False
    assert captured["recalc_kwargs"]["split_areas"] is True
    assert captured["recalc_kwargs"]["network"] is network
    assert captured["recalc_kwargs"]["output_path"] == "split-output"


@pytest.mark.parametrize(
    ("wrk_pop", "target", "expected"),
    [(20, 20, None), (21, 20, 2), (40, 20, 2), (41, 20, 3)],
)
def test_resolve_split_target_uses_combined_count_and_rounds_up(wrk_pop, target, expected):
    assert ZoneData._resolve_split_target(target, None, wrk_pop) == expected


@pytest.mark.parametrize(
    ("wrk_pop_target", "num_splits"),
    [(None, None), (10, 2)],
)
def test_resolve_split_target_requires_exactly_one_option(wrk_pop_target, num_splits):
    with pytest.raises(ValueError, match="exactly one"):
        ZoneData._resolve_split_target(wrk_pop_target, num_splits, wrk_pop=20)


def test_recalculate_zonedata_requires_network_for_split_areas():
    zonedata = _make_zonedata()

    try:
        zonedata.recalculate_zonedata(output_path="out", split_areas=True)
        assert False, "Expected ValueError when split_areas=True without a network"
    except ValueError as exc:
        assert "network" in str(exc).lower()


def test_recalculate_zonedata_writes_splitter_output_to_output_folder(monkeypatch, tmp_path):
    zonedata = _make_zonedata()
    zones = gpd.GeoDataFrame(
        {"SIJ2023": [1]},
        geometry=[Polygon([(0, 0), (10, 0), (10, 10), (0, 10)])],
        crs="EPSG:3067",
    )
    monkeypatch.setattr(zonedata, "compare_zones", lambda *args, **kwargs: {1: [1]})
    monkeypatch.setattr(zonedata, "recalculate_landuse", lambda *args, **kwargs: (
        pd.DataFrame({"builtar": [50.0], "landar": [100.0]}, index=pd.Index([1], name="SIJ2023")),
        {1: (1, 1.0)},
    ))
    monkeypatch.setattr(zonedata, "calculate_floorarea_shares", lambda *args, **kwargs: None)
    monkeypatch.setattr(zonedata, "recalculate_population", lambda *args, **kwargs: pd.DataFrame({"total": [12]}, index=pd.Index([1], name="SIJ2023")))
    monkeypatch.setattr(zonedata, "recalculate_workplace", lambda *args, **kwargs: pd.DataFrame({"total": [8]}, index=pd.Index([1], name="SIJ2023")))
    monkeypatch.setattr(zonedata, "recalculate_education", lambda *args, **kwargs: pd.DataFrame({"compreh": [1], "secndry": [2], "tertiary": [3]}, index=pd.Index([1], name="SIJ2023")))
    monkeypatch.setattr(zonedata, "recalculate_parking", lambda *args, **kwargs: pd.DataFrame({"parcosw": [0], "parcose": [0]}, index=pd.Index([1], name="SIJ2023")))
    monkeypatch.setattr(zonedata, "fill_folder", lambda *args, **kwargs: None)
    monkeypatch.setattr(gpd, "read_file", lambda *args, **kwargs: zones)

    zonedata.recalculate_zonedata(output_path=str(tmp_path), new_zones_filename="dummy.gpkg")

    assert (tmp_path / "splitter_test.gpkg").exists()


def test_recalculate_landuse_accepts_custom_zone_columns(monkeypatch):
    zonedata = _make_zonedata()
    zonedata.landuse = pd.DataFrame(
        {"builtar": [20.0], "detach": [0.2]},
        index=pd.Index(["old-A"], name="source_code"),
    )
    zonedata.zones = gpd.GeoDataFrame(
        {"source_code": ["old-A"]},
        geometry=[Polygon([(0, 0), (10, 0), (10, 10), (0, 10)])],
        crs="EPSG:3067",
    )
    new_zones = gpd.GeoDataFrame(
        {"source_code": ["old-A"], "target_code": ["new-A"]},
        geometry=[Polygon([(0, 0), (5, 0), (5, 10), (0, 10)])],
        crs="EPSG:3067",
    )
    requested_columns = []

    def fake_read_landcover(zones, landcover_file, year, zone_id):
        requested_columns.append(zone_id)
        if zone_id == "source_code":
            return pd.DataFrame(
                {"landar": [10.0]},
                index=pd.Index(["old-A"], name=zone_id),
            )
        return pd.DataFrame(
            {"builtar": [5.0], "landar": [5.0], "sportsar": [0.0]},
            index=pd.Index(["new-A"], name=zone_id),
        )

    monkeypatch.setattr(zonedata, "_read_landcover", fake_read_landcover)

    result, changes = zonedata.recalculate_landuse(
        new_zones,
        "unused.tif",
        area_changes={"old-A": ["new-A"]},
        use_raster=False,
        original_zone_id="source_code",
        new_zone_id="target_code",
        external_zone_id_threshold=None,
    )

    assert requested_columns == ["source_code", "target_code"]
    assert result.index.name == "target_code"
    assert result.loc["new-A", "builtar"] == pytest.approx(5.0)
    assert changes == {"new-A": ("old-A", 1.0)}


def test_floorarea_lookup_uses_custom_source_zone_column(monkeypatch):
    zonedata = _make_zonedata()
    captured = {}

    def fake_get_ryhti(**kwargs):
        captured.update(kwargs)
        return None

    monkeypatch.setattr(zonedata_module, "get_ryhti", fake_get_ryhti)

    result = zonedata.calculate_floorarea_shares(
        {"old-A": ["new-A"]},
        gpd.GeoDataFrame({"target_code": ["new-A"]}),
        original_zone_id="source_code",
        new_zone_id="target_code",
    )

    assert result is None
    assert captured["zone_id"] == "old-A"
    assert captured["zone_id_column"] == "source_code"


def test_ryhti_cluster_lookup_accepts_custom_zone_column(monkeypatch):
    zones = gpd.GeoDataFrame({"local_zone": ["zone-A"]})
    captured = {}

    def fake_get_ryhti(**kwargs):
        captured.update(kwargs)
        return None

    monkeypatch.setattr(ryhti_module, "get_ryhti", fake_get_ryhti)

    result = get_ryhti_clusters_within_zone(
        zones,
        zone_id="zone-A",
        n_clusters=2,
        zone_id_column="local_zone",
    )

    assert result is None
    assert captured["zone_id_column"] == "local_zone"


def test_voronoi_accepts_custom_zone_columns_and_optional_metadata(monkeypatch):
    zones = gpd.GeoDataFrame(
        {
            "source_code": ["old-A"],
            "target_code": [200],
            "custom_zone_key": [200],
        },
        geometry=[Polygon([(0, 0), (10, 0), (10, 10), (0, 10)])],
        crs="EPSG:3067",
    )
    centroids = [
        Node(200, Point(2, 5), 0, 0, 0, "zone-200", is_centroid=1),
        Node(201, Point(8, 5), 0, 0, 0, "zone-201", is_centroid=1),
    ]

    split_zones = ZoneData.voronoi(
        zones,
        centroids,
        {200: [200, 201]},
        original_zone_id="source_code",
        new_zone_id="target_code",
        zone_id_column="custom_zone_key",
    )

    assert len(split_zones) == 2
    assert split_zones["source_code"].tolist() == ["old-A", "old-A"]
    assert set(split_zones["target_code"]) == {200, 201}
    assert set(split_zones["custom_zone_key"]) == {200, 201}


def test_recalculate_zonedata_sets_index_using_custom_target_column(monkeypatch, tmp_path):
    zonedata = _make_zonedata()
    zonedata.zones["source_code"] = ["old-A"]
    zones = gpd.GeoDataFrame(
        {"source_code": ["old-A"], "target_code": ["new-A"]},
        geometry=[Polygon([(0, 0), (10, 0), (10, 10), (0, 10)])],
        crs="EPSG:3067",
    )
    monkeypatch.setattr(zonedata, "compare_zones", lambda *args, **kwargs: {"old-A": ["new-A"]})
    monkeypatch.setattr(
        zonedata,
        "recalculate_landuse",
        lambda *args, **kwargs: (
            pd.DataFrame({"builtar": [50.0], "landar": [100.0]}, index=pd.Index(["new-A"])),
            {"new-A": ("old-A", 1.0)},
        ),
    )
    monkeypatch.setattr(zonedata, "recalculate_population", lambda *args, **kwargs: pd.DataFrame({"total": [12]}, index=["new-A"]))
    monkeypatch.setattr(zonedata, "recalculate_workplace", lambda *args, **kwargs: pd.DataFrame({"total": [8]}, index=["new-A"]))
    monkeypatch.setattr(zonedata, "recalculate_education", lambda *args, **kwargs: pd.DataFrame({"compreh": [1], "secndry": [2], "tertiary": [3]}, index=["new-A"]))
    monkeypatch.setattr(zonedata, "recalculate_parking", lambda *args, **kwargs: pd.DataFrame({"parcosw": [0], "parcose": [0]}, index=["new-A"]))
    monkeypatch.setattr(zonedata, "fill_folder", lambda *args, **kwargs: None)
    monkeypatch.setattr(gpd, "read_file", lambda *args, **kwargs: zones)
    exported = {}

    def capture_export(self, path, driver):
        exported["index_name"] = self.index.name
        exported["path"] = path

    monkeypatch.setattr(gpd.GeoDataFrame, "to_file", capture_export)

    zonedata.recalculate_zonedata(
        output_path=str(tmp_path),
        new_zones_filename="custom.gpkg",
        original_zone_id="source_code",
        new_zone_id="target_code",
        distribute_using_building_data=False,
        output_zones_filename="custom_output.gpkg",
    )

    assert exported["index_name"] == "target_code"
    assert exported["path"] == tmp_path / "custom_output.gpkg"


def test_zone_data_reader_uses_custom_zone_and_raster_files(tmp_path):
    source_directory = Path(__file__).parent / "test_data" / "Base_input_data" / "2023_zonedata"
    default_reader = ZoneDataReader(str(source_directory))
    assert "SIJ2023" in default_reader.zones.columns
    assert Path(default_reader.landcover_file).name == "landcover.tif"

    custom_zones = gpd.GeoDataFrame(
        {"local_zone": ["zone-A"]},
        geometry=[Polygon([(0, 0), (1, 0), (1, 1), (0, 1)])],
        crs="EPSG:3067",
    )
    zones_path = tmp_path / "zones.gpkg"
    landcover_path = tmp_path / "landcover.tif"
    custom_zones.to_file(zones_path, driver="GPKG")
    landcover_path.write_bytes(b"test raster placeholder")

    reader = ZoneDataReader(
        str(source_directory),
        zones_filepath=zones_path,
        landcover_filepath=landcover_path,
    )

    assert list(reader.zones["local_zone"]) == ["zone-A"]
    assert reader.landcover_file == landcover_path
