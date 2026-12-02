import argparse
import warnings
import json
from pathlib import Path
from helmet_utils.network import scenario_reader
from helmet_utils.zonedata import zonedata_reader

# Suppress warnings caused by GeoPandas
warnings.filterwarnings("ignore", category=FutureWarning, module='numpy')


def add_height_data(scenario_folder: str, api_key: str, processors: int, output_folder: str = None, full: bool = True):
    # Read the network
    scenario = scenario_reader.get_emme_scenario(scenario_folder)
    network = scenario.network
    network.add_gradients(api_key, processors=processors, full=full)
    output_folder = output_folder or f"updated_{Path(scenario.input_folder).name}"
    network.export_extra_links(output_folder=output_folder)
    network.export_extra_nodes(output_folder=output_folder)

    print(f"Height data added to network. Updated network saved to {output_folder}")

def recalculate_zone_data(
    zonedata_folder: str,
    split_areas: bool,
    area_changes=None,
    output_folder: str = None,
    network_folder: str = None,
    zones: str = None,
    landcover: str = None,
    source_zones: str = None,
    original_zone_id: str = "SIJ2019",
    new_zone_id: str = "SIJ2023",
    zone_id_column: str = "SIJ_ID",
):
    zonedata = zonedata_reader.get_helmet_zonedata(
        zonedata_folder,
        zones_filepath=source_zones,
        landcover_filepath=landcover,
    )
    network = None
    if network_folder is not None:
        network = scenario_reader.get_emme_scenario(network_folder).network
    zonedata.recalculate_zonedata(
        output_path=output_folder or "recalculated_zonedata",
        new_zones_filename=zones,
        original_zone_id=original_zone_id,
        new_zone_id=new_zone_id,
        split_areas=split_areas,
        network=network,
        area_changes=area_changes,
        zone_id_column=zone_id_column,
    )


def main():
    parser = argparse.ArgumentParser(description="Helmet Utils CLI")
    subparsers = parser.add_subparsers(dest="operation")

    # Subparser for network operations
    parser_network = subparsers.add_parser("network", help="Network operations")
    parser_network.add_argument("action", choices=["add-height"], help="Action to perform on the network")
    parser_network.add_argument("-s", "--scenario_folder", type=str, required=True, help="Path to the exported EMME scenario/network folder")
    parser_network.add_argument("-a", "--api-key", type=str, required=True, help="Maanmittauslaitos API key for reading height data (https://www.maanmittauslaitos.fi/rajapinnat/api-avaimen-ohje)")
    parser_network.add_argument("-p", "--processors", type=int, default=2, help="Number of processors to use, 2 or 4")
    parser_network.add_argument("-o", "--output-folder", type=str, help="Folder to save the updated network")

    # Subparser for zone input data operations
    parser_zonedata = subparsers.add_parser("zonedata", help="Zone input data operations")
    parser_zonedata.add_argument("action", choices=['recalculate-zonedata'])
    parser_zonedata.add_argument("-z", "--zonedata-folder", "--zonedata_folder", type=str, required=True, help="Path to the original zonedata folder for a specific year")
    parser_zonedata.add_argument("-o", "--output-folder", "--output_folder", type=str, help="Folder to save the recalculated zonedata")
    parser_zonedata.add_argument("--zones", type=str, help="Target .gpkg file with new/split zone geometries.")
    parser_zonedata.add_argument("--source-zones", type=str, help="Source zone .gpkg file. Defaults to the bundled zone file.")
    parser_zonedata.add_argument("--landcover", type=str, help="Landcover raster. Defaults to the bundled raster.")
    parser_zonedata.add_argument("--area-changes", "--area_changes", type=str, help="JSON mapping source zone IDs to lists of target zone IDs.")
    parser_zonedata.add_argument("--original-zone-id", default="SIJ2019", help="Source zone ID column (default: SIJ2019).")
    parser_zonedata.add_argument("--new-zone-id", default="SIJ2023", help="Target zone ID column (default: SIJ2023).")
    parser_zonedata.add_argument("--zone-id-column", default="SIJ_ID", help="Additional zone ID column to update during automatic splitting.")
    parser_zonedata.add_argument("--network-folder", "--network_folder", type=str, help="Exported EMME scenario with centroids for automatic splitting.")
    parser_zonedata.add_argument("--split-zones", "--split_zones", action="store_true", help="Split zones based on the locations of the added centroids.")

    args = parser.parse_args()

    if args.operation == "network":
        if args.action == "add-height":
            add_height_data(args.scenario_folder, args.api_key, args.processors, args.output_folder)
    elif args.operation == "zonedata":
        if args.action == "recalculate-zonedata":
            if args.split_zones:
                if args.network_folder is None:
                    parser_zonedata.error("--network-folder is required with --split-zones.")
                if args.zones is not None or args.area_changes is not None:
                    parser_zonedata.error("--zones/--area-changes cannot be combined with --split-zones.")
            elif args.zones is None:
                parser_zonedata.error("--zones is required unless --split-zones is selected.")
            elif args.network_folder is not None:
                parser_zonedata.error("--network-folder can only be used with --split-zones.")

            area_changes = json.loads(args.area_changes) if args.area_changes else None
            if area_changes is not None:
                area_changes = {
                    int(source_id) if str(source_id).lstrip("-").isdigit() else source_id: [
                        int(zone_id) if str(zone_id).lstrip("-").isdigit() else zone_id
                        for zone_id in target_ids
                    ]
                    for source_id, target_ids in area_changes.items()
                }
            recalculate_zone_data(
                zonedata_folder=args.zonedata_folder,
                split_areas=args.split_zones,
                area_changes=area_changes,
                output_folder=args.output_folder,
                network_folder=args.network_folder,
                zones=args.zones,
                landcover=args.landcover,
                source_zones=args.source_zones,
                original_zone_id=args.original_zone_id,
                new_zone_id=args.new_zone_id,
                zone_id_column=args.zone_id_column,
            )
    else:
        parser.print_help()

if __name__ == "__main__":
    main()