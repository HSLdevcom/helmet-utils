from pathlib import Path

import geopandas as gpd
import pytest
from shapely.geometry import Point, Polygon

import helmet_utils.network.emme_network as emme_network_module
from helmet_utils.network.emme_network import EmmeNetwork, Node
from helmet_utils.network.scenario_reader import ScenarioReader


TEST_NETWORK = Path(__file__).parent / "test_data" / "Network"


def _load_test_network():
    return ScenarioReader(str(TEST_NETWORK)).scenario().network


def _make_centroid_network():
    centroid = Node(1, Point(1, 1), 0, 0, 0, "zone-1", is_centroid=1)
    return EmmeNetwork({centroid.id: centroid}, {})


def test_create_new_centroids_in_zone_adds_new_centroid_nodes():
    network = _make_centroid_network()
    new_points = [Point(10, 10), Point(20, 20)]

    network.create_new_centroids_in_zone(1, new_points, replace_existing=True, use_wild_numbers=False)

    assert network.node(1).geometry.equals(new_points[0])
    assert network.node(2).geometry.equals(new_points[1])
    assert network.node(2).is_centroid == 1


def test_normalize_centroid_method_accepts_aliases():
    assert EmmeNetwork._normalize_centroid_method("corine") == "corine"
    assert EmmeNetwork._normalize_centroid_method("ryhti_weighted") == "ryhti-weighted"
    assert EmmeNetwork._normalize_centroid_method("ryhti-median") == "ryhti-median"


def test_reposition_centroids_recomputes_centroid_geometry(monkeypatch):
    network = _make_centroid_network()
    zones = gpd.GeoDataFrame(
        {"SIJ2023": [1]},
        geometry=[Polygon([(0, 0), (10, 0), (10, 10), (0, 10)])],
        crs="EPSG:3067",
    )

    class DummyTransformer:
        @staticmethod
        def from_crs(*args, **kwargs):
            return DummyTransformer()

        def transform(self, x, y, *args, **kwargs):
            return x, y

    class DummyExecutor:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return False

        def map(self, func, items):
            return [func(item) for item in items]

    monkeypatch.setattr(emme_network_module.concurrent.futures, "ProcessPoolExecutor", DummyExecutor)
    monkeypatch.setattr(emme_network_module.pyproj, "Transformer", DummyTransformer)
    monkeypatch.setattr(
        emme_network_module.EmmeNetwork,
        "_centroid_reposition_worker",
        staticmethod(lambda args: (1, Point(4.0, 4.0))),
    )

    network.reposition_centroids(
        zones=zones,
        method="corine",
        corine_raster_file="dummy.tif",
        only_new=False,
        sij_id="SIJ2023",
        recalculate_lengths=False,
    )

    assert network.node(1).geometry is not None
    assert network.node(1).geometry.geom_type == "Point"
    assert network.node(1).geometry.x == pytest.approx(4.0)
    assert network.node(1).geometry.y == pytest.approx(4.0)


def test_reposition_centroids_rejects_unknown_method():
    network = _make_centroid_network()
    zones = gpd.GeoDataFrame(
        {"SIJ2023": [1]},
        geometry=[Polygon([(0, 0), (10, 0), (10, 10), (0, 10)])],
        crs="EPSG:3067",
    )

    with pytest.raises(ValueError, match="Unsupported centroid method"):
        network.reposition_centroids(zones=zones, method="unknown", only_new=False, sij_id="SIJ2023", recalculate_lengths=False)


def test_scenario_loads_when_extra_links_file_is_absent(monkeypatch):
    reader = ScenarioReader(str(TEST_NETWORK))
    reader.extra_links_file = None
    monkeypatch.setattr(reader, "transit", lambda: None)
    monkeypatch.setattr(reader, "import_link_shape", lambda: None)
    monkeypatch.setattr(reader, "import_modes", lambda: None)
    monkeypatch.setattr(reader, "import_turns", lambda: None)
    monkeypatch.setattr(reader, "import_vehicles", lambda: None)

    scenario = reader.scenario()

    assert scenario.network.links
