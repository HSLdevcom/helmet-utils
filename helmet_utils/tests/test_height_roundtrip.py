from pathlib import Path

import geopandas as gpd
import httpx
import pytest
from shapely.geometry import Point, box

import helmet_utils.network.height_data as height_data_module
from helmet_utils.network.height_data import HeightData
from helmet_utils.network.scenario_reader import ScenarioReader


TEST_NETWORK = Path(__file__).parent / "test_data" / "Network"


def _load_test_network():
    return ScenarioReader(str(TEST_NETWORK)).scenario().network


def test_gradient_and_export_roundtrip(tmp_path):
    network = _load_test_network()

    node_values = list(network.nodes.values())
    first_node = node_values[0]
    second_node = node_values[1]

    new_first_geom = Point(first_node.geometry.x + 10.0, first_node.geometry.y + 20.0, 15.0)
    new_second_geom = Point(second_node.geometry.x - 10.0, second_node.geometry.y - 20.0, 25.0)

    first_node.geometry = new_first_geom
    second_node.geometry = new_second_geom
    first_node.extra_attrs["@korkeus"] = 15.0
    second_node.extra_attrs["@korkeus"] = 25.0

    # The geometry cache on the Node object must stay in sync with the actual shapely geometry.
    nodes_gdf = network.nodes_to_geodataframe()
    assert nodes_gdf.loc[nodes_gdf["Node"] == first_node.id, "X-coord"].iat[0] == pytest.approx(new_first_geom.x)
    assert nodes_gdf.loc[nodes_gdf["Node"] == first_node.id, "Y-coord"].iat[0] == pytest.approx(new_first_geom.y)
    assert nodes_gdf.loc[nodes_gdf["Node"] == first_node.id, "@korkeus"].iat[0] == pytest.approx(15.0)

    # Export should retain the node attributes with the updated geometry values.
    output_dir = tmp_path / "export"
    network.export_extra_nodes(output_dir, scen_number=1)

    export_file = output_dir / "extra_nodes_1.txt"
    assert export_file.exists()
    text = export_file.read_text(encoding="utf-8")
    assert "@korkeus" in text


def test_process_squares_handles_non_default_node_index(monkeypatch):
    nodes = gpd.GeoDataFrame(
        {"node_id": [7]},
        geometry=[Point(5, 5)],
        index=[42],
        crs="EPSG:3067",
    )
    squares = gpd.GeoDataFrame(geometry=[box(0, 0, 10, 10)], crs="EPSG:3067")
    seen_node_ids = []

    def fake_fetch_elevation(bounds, subset, api_key):
        seen_node_ids.extend(subset["node_id"].tolist())
        return {int(node_id): Point(5, 5, 12) for node_id in subset["node_id"]}

    monkeypatch.setattr(HeightData, "fetch_elevation", staticmethod(fake_fetch_elevation))

    result = HeightData.process_squares(squares, nodes, "test-key")

    assert seen_node_ids == [7]
    assert list(result) == [7]


def test_fetch_elevation_surfaces_request_failure(monkeypatch):
    subset = gpd.GeoDataFrame(
        {"node_id": [7]},
        geometry=[Point(5, 5)],
        crs="EPSG:3067",
    )

    def fail_request(*args, **kwargs):
        raise httpx.ConnectError("connection failed")

    monkeypatch.setattr(height_data_module.httpx, "get", fail_request)
    monkeypatch.setattr(height_data_module.time, "sleep", lambda _: None)

    with pytest.raises(RuntimeError, match="Failed to fetch elevation data"):
        HeightData.fetch_elevation((0, 0, 10, 10), subset, "test-key")
