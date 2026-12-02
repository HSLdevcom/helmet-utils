from types import SimpleNamespace

from helmet_utils import cli


class FakeZoneData:
    def __init__(self):
        self.call = None

    def recalculate_zonedata(self, **kwargs):
        self.call = kwargs


def test_recalculate_zone_data_separates_source_and_target_zones(monkeypatch):
    zonedata = FakeZoneData()
    reader_args = {}

    def get_zonedata(folder, zones_filepath=None, landcover_filepath=None):
        reader_args.update(
            folder=folder,
            zones_filepath=zones_filepath,
            landcover_filepath=landcover_filepath,
        )
        return zonedata

    monkeypatch.setattr(cli.zonedata_reader, "get_helmet_zonedata", get_zonedata)

    cli.recalculate_zone_data(
        zonedata_folder="input",
        split_areas=False,
        area_changes={"old-A": ["new-A"]},
        output_folder="output",
        zones="target.gpkg",
        source_zones="source.gpkg",
        landcover="custom.tif",
        original_zone_id="source_code",
        new_zone_id="target_code",
        zone_id_column="local_id",
    )

    assert reader_args == {
        "folder": "input",
        "zones_filepath": "source.gpkg",
        "landcover_filepath": "custom.tif",
    }
    assert zonedata.call == {
        "output_path": "output",
        "new_zones_filename": "target.gpkg",
        "original_zone_id": "source_code",
        "new_zone_id": "target_code",
        "split_areas": False,
        "network": None,
        "area_changes": {"old-A": ["new-A"]},
        "zone_id_column": "local_id",
    }


def test_recalculate_zone_data_loads_network_for_automatic_splitting(monkeypatch):
    zonedata = FakeZoneData()
    network = object()
    monkeypatch.setattr(
        cli.zonedata_reader,
        "get_helmet_zonedata",
        lambda *args, **kwargs: zonedata,
    )
    monkeypatch.setattr(
        cli.scenario_reader,
        "get_emme_scenario",
        lambda folder: SimpleNamespace(network=network),
    )

    cli.recalculate_zone_data(
        zonedata_folder="input",
        split_areas=True,
        network_folder="scenario",
        zones=None,
    )

    assert zonedata.call["network"] is network
    assert zonedata.call["split_areas"] is True
