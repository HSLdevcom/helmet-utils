import os
import pandas as pd
import geopandas as gpd
import numpy as np
import requests
import webbrowser
from typing import Optional, Dict

from shapely.geometry import Point, MultiPoint, MultiPolygon, Polygon
from shapely import voronoi_polygons
from pathlib import Path
from tqdm import tqdm

from ..utility_functions.ryhti import get_ryhti, get_ryhti_clusters_within_zone
from ..network import scenario_reader, emme_network

AREA_MULTIPLIER = 400*0.000001

class ZoneData():
    def __init__(self, landuse, population, workplace, education, bikes, parking, car, car_cost, external, park_and_ride, transit_cost, trucks, zones, landcover_file, file_dict):
        self.bikes = bikes
        self.car = car
        self.car_cost = car_cost
        self.education = education
        self.external = external
        self.landuse = landuse
        self.parking = parking
        self.park_and_ride = park_and_ride
        self.population = population
        self.transit_cost = transit_cost
        self.trucks = trucks
        self.workplace = workplace
        # Filenames for each data type
        self.file_dict = file_dict
        # Additional files, landcover and zone geometries
        self.landcover_file = landcover_file
        self.zones = zones
    
    def calculate_floorarea_shares(
        self,
        area_changes: dict,
        new_zones: gpd.GeoDataFrame,
        original_zone_id: str = "SIJ2019",
        new_zone_id: str = "SIJ2023",
    ):
        floorarea_shares = {}
        for zone_id in area_changes:
            buildings = get_ryhti(
                zones=self.zones,
                zone_id=zone_id,
                zone_id_column=original_zone_id,
            )
            if buildings is None:
                return None
            total_floorarea = buildings['gross_floor_area'].sum()
            for id in area_changes[zone_id]:
                # Get buildings within the sub zone
                buildings_within_sub_zone = buildings.clip(new_zones[new_zones[new_zone_id]==id])
                sub_zone_floorarea = buildings_within_sub_zone['gross_floor_area'].sum()

                # Calculate the share of the sub zone's floor area compared to the total floor area
                floorarea_share = sub_zone_floorarea / total_floorarea if total_floorarea > 0 else 0
                floorarea_shares[id] = (zone_id, floorarea_share)
        
        return floorarea_shares
    
    def recalculate_zonedata(
        self,
        output_path: str,
        new_zones_filename: str = None,
        original_zone_id: str = "SIJ2019",
        new_zone_id: str = "SIJ2023",
        split_areas: bool = False,
        network: emme_network.EmmeNetwork = None,
        year: int = 2023,
        split_zones_filename: str = None,
        distribute_using_building_data: bool = True,
        area_changes: Optional[Dict[int, list[int]]] = None,
        output_zones_filename: str = "splitter_test.gpkg",
        external_zone_id_threshold: Optional[int] = 15500,
        zone_id_column: Optional[str] = "SIJ_ID",
    ):
        if split_areas and new_zones_filename:
            raise ValueError("Cannot split areas with a predefined new_zones_filename. Use either split_areas=True or provide new_zones_filename, not both.")
        elif split_areas:
            if network is None:
                raise ValueError("A network is required when split_areas=True. Either provide a network or set split_areas to False.")
            new_zones, split_area_changes = self.split_areas(
                network,
                output_path,
                split_zones_filename=split_zones_filename,
                original_zone_id=original_zone_id,
                new_zone_id=new_zone_id,
                zone_id_column=zone_id_column,
            )
            if area_changes is None:
                area_changes = split_area_changes
        else:
            if new_zones_filename is None:
                raise ValueError("A new_zones_filename must be provided unless split_areas=True.")
            new_zones = gpd.read_file(new_zones_filename)
            if area_changes is None:
                area_changes = self.compare_zones(
                    self.zones,
                    new_zones,
                    original_zone_id=original_zone_id,
                    new_zone_id=new_zone_id,
                )

        area_changes = area_changes or {}
        if original_zone_id not in self.zones.columns:
            raise ValueError(f"Original zone column {original_zone_id!r} is missing from source zones.")
        if new_zone_id not in new_zones.columns:
            raise ValueError(f"New zone column {new_zone_id!r} is missing from target zones.")

        print(f"Target year: {year}")
        if area_changes:
            # print(f"Area changes received: {area_changes}")
            print(f"Area changes detected in {len(area_changes)} zones. These zones will be recalculated based on landuse patterns.")
        else:
            print("No area changes defined, skipping population recalculation")
            print("If changes have been made to existing zone geometry, please adjust populations by hand for now.")
            print("Otherwise, specify area changes or set split_areas to True")

        # Calculate landuse according to area splits
        lnd, landuse_changes = self.recalculate_landuse(
            new_zones,
            self.landcover_file,
            year,
            area_changes,
            use_raster=True,
            original_zone_id=original_zone_id,
            new_zone_id=new_zone_id,
            external_zone_id_threshold=external_zone_id_threshold,
        )
        if distribute_using_building_data and area_changes:
            floorarea_changes = self.calculate_floorarea_shares(
                area_changes,
                new_zones,
                original_zone_id=original_zone_id,
                new_zone_id=new_zone_id,
            )
            if floorarea_changes:
                landuse_changes = floorarea_changes
            else:
                print("The program ran into an issue fetching building data. Using landcover data as a fallback.")
        # Calculate the rest using landuse data
        if area_changes:
            print("\nRedistributing population data based on landuse patterns on modified areas.")
            print("Only total values are changed, shares will stay the same. Please check that the redistributed values make sense")
            print("Especially .edu will need readjustments")
            pop = self.recalculate_population(landuse_changes, new_zones, new_zone_id)
            wrk = self.recalculate_workplace(landuse_changes, new_zones, new_zone_id)
            edu = self.recalculate_education(landuse_changes, new_zones, new_zone_id)
            if self.bikes is not None:
                bks = self.recalculate_bikes(landuse_changes, new_zones, new_zone_id)
            else:
                bks = None
            if self.car is not None:
                car = self.recalculate_cars(landuse_changes, new_zones, new_zone_id)
            else:
                car = None
            prk = self.recalculate_parking(landuse_changes, new_zones, new_zone_id)
        else:
            pop = self.population
            wrk = self.workplace
            edu = self.education
            if self.bikes is not None:
                bks = self.bikes
            else:
                bks = None
            if self.car is not None:
                car = self.car
            else:
                car = None
            prk = self.parking
        output_dir = Path(output_path)
        output_dir.mkdir(parents=True, exist_ok=True)
        new_zones = new_zones.set_index(new_zone_id)
        new_zones['pop'] = pop['total']
        new_zones['wrk'] = wrk['total']
        new_zones['compreh'] = edu['compreh']
        new_zones['secndry'] = edu['secndry']
        new_zones['tertiary'] = edu['tertiary']
        new_zones.to_file(output_dir / output_zones_filename, driver='GPKG')
        self.fill_folder(lnd, edu, pop, wrk, bks, prk, car, year, str(output_dir))


        print(f"Done. Output in {output_path}. Please double check the recalculated values and copy the rest of the input files.")
    
    @staticmethod
    def _resolve_split_target(wrk_pop_target: int|None, num_splits: int|None, wrk_pop: float) -> int | None:
        if (wrk_pop_target is None) == (num_splits is None):
            raise ValueError("Specify exactly one of wrk_pop_target or num_splits.")

        if num_splits is not None:
            if num_splits < 1:
                raise ValueError("num_splits must be at least 1.")
            return int(num_splits)

        if wrk_pop_target is not None and wrk_pop_target <= 0:
            raise ValueError("wrk_pop_target must be greater than zero.")

        if wrk_pop <= wrk_pop_target:
            return None
        return int(np.ceil(wrk_pop / wrk_pop_target))

    def split_zones_and_recalculate(
        self,
        network: emme_network.EmmeNetwork,
        zones_to_split: list,
        wrk_pop_target: int | None,
        num_splits: int | None,
        use_wild_numbers: bool = True,
        max_iter: int = 300,
        output_path: str = ".",
        original_zone_id: str = "SIJ2019",
        new_zone_id: str = "SIJ2023",
        zone_id_column: Optional[str] = "SIJ_ID",
    ):
        """Create centroids for selected zones and recalculate zonedata for the splits.

        For each zone, the population and workplace totals are added together.
        Set exactly one of ``wrk_pop_target`` or ``num_splits``:

        - ``wrk_pop_target`` is the desired combined population and workplace
          count per centroid. Zones at or below the target do not get new
          cluster centroids; larger zones request
          ``ceil((population + workplaces) / wrk_pop_target)`` building
          clusters. This estimates the cluster count but does not guarantee
          that each resulting zone meets the target.
        - ``num_splits`` requests that many building clusters (and hence
          centroids) in every selected zone, regardless of its totals.

        Cluster centers are found from RYHTI building data using floor-area
        weighted K-means. The method adds those centroids to ``network`` (the
        first replaces the existing zone centroid), then calls
        :meth:`recalculate_zonedata` with ``split_areas=True`` to create
        Voronoi zone geometries and write recalculated zonedata to
        ``output_path``. The network is modified in place; this method returns
        ``None``.

        Args:
            network: Network containing a centroid for each selected zone.
            zones_to_split: Zone IDs present in the population/workplace data
                and the ``new_zone_id`` column of the source zone geometries.
            wrk_pop_target: Desired combined population and workplace count
                per centroid, used to estimate a cluster count. It does not
                guarantee that each resulting zone meets the target and is
                mutually exclusive with ``num_splits``.
            num_splits: Fixed number of centroids to create per selected zone.
                Mutually exclusive with ``wrk_pop_target``.
            use_wild_numbers: Assign added centroid IDs from the wild-number
                range when true; otherwise allocate from the zone ID.
            max_iter: Maximum K-means iterations used to locate building
                clusters.
            output_path: Directory for the split geometries and recalculated
                zonedata files.
            original_zone_id: Source zone identifier column used during
                recalculation.
            new_zone_id: Target zone identifier column used to select zones.
            zone_id_column: Optional additional target ID column to update in
                generated zone geometries.

        Raises:
            ValueError: If both or neither split-count options are provided,
                or if their values are outside the allowed range.
        """
        if not zones_to_split:
            print("No zones to split.")
            return

        for zone_id in tqdm(zones_to_split, total=len(zones_to_split), desc="Finding new centroids based on Ryhti building data"):
            wrk_pop = self.workplace.loc[zone_id, 'total'] + self.population.loc[zone_id, 'total']
            num_clusters = self._resolve_split_target(wrk_pop_target, num_splits, wrk_pop)
            if num_clusters is None:
                continue

            # Use Ryhti building data to find suitable clusters
            xy_coords = get_ryhti_clusters_within_zone(
                self.zones,
                zone_id,
                num_clusters,
                max_iter,
                zone_id_column=new_zone_id,
            )
            if xy_coords is None or len(xy_coords) == 0:
                continue
            new_centroids = [Point(xy) for xy in xy_coords]
            network.create_new_centroids_in_zone(zone_id, new_centroids, replace_existing=True, use_wild_numbers=use_wild_numbers)

        self.recalculate_zonedata(
            output_path=output_path,
            split_areas=True,
            network=network,
            original_zone_id=original_zone_id,
            new_zone_id=new_zone_id,
            zone_id_column=zone_id_column,
        )
        return

    def compare_zones(self, zones:gpd.GeoDataFrame, new_zones:gpd.GeoDataFrame, original_zone_id: str="SIJ2019", new_zone_id: str="SIJ2023") -> Optional[Dict[int, int]]:
        area_changes = {}
        """
        Compares two GeoDataFrames of zones and identifies which zones have been split or renamed.
        Creates an area_changes dictionary mapping original zone IDs to new zone IDs.

        Find the original zones that have been split into multiple new zones
        For zones that have been split, we will need to create a mapping between the original zone and the new zones
            {original_zone_id: [new_zone_id1, new_zone_id2, ...]}
        There are also cases where the new zone is just a renamed version of the original zone. 
        In this case, we will not need to split them either, but we will need to create a mapping 
        between the original zone and the new zone
            {original_zone_id: new_zone_id}
        
        Parameters:
        - zones: GeoDataFrame of original zones
        - new_zones: GeoDataFrame of new zones
        Optional parameters:
        - original_zone_id: Column name for original zone IDs, defaults to "SIJ2019".
        - new_zone_id: Column name for new zone IDs, defaults to "SIJ2023".

        Returns:
        - area_changes: Dictionary mapping original zone IDs to lists of new zone IDs        

        The default values are good for the Helsinki Region (HS14).
        Set ``original_zone_id`` and ``new_zone_id`` to your source and target
        identifier columns when using a custom zone division.
        """
        # TODO: Test the function to make sure it works as expected. The threshold needs adjustment to make sure that the correct zones are selected
        # Validate and repair geometries in both GeoDataFrames
        # zones = zones.copy()
        # new_zones = new_zones.copy()
        # zones['geometry'] = zones['geometry'].apply(lambda geom: geom if geom.is_valid else geom.buffer(0))
        # new_zones['geometry'] = new_zones['geometry'].apply(lambda geom: geom if geom.is_valid else geom.buffer(0))

        # # Filter GeometryCollections to only keep Polygon geometries
        # def filter_geometrycollection(geom):
        #     if geom.geom_type == 'GeometryCollection':
        #         polygons = [g for g in geom.geoms if g.geom_type == 'MultiPolygon']
        #         if len(polygons) == 1:
        #             return polygons[0]  # Return as Polygon if only one exists
        #         return MultiPolygon(polygons)  # Return as MultiPolygon if multiple exist
        #     return geom.buffer(0)

        # zones['geometry'] = zones['geometry'].apply(filter_geometrycollection)
        # new_zones['geometry'] = new_zones['geometry'].apply(filter_geometrycollection)

        # # Validate and repair geometries in both GeoDataFrames
        # zones['geometry'] = zones['geometry'].apply(lambda geom: geom.make_valid() if hasattr(geom, 'make_valid') else geom.buffer(0))
        # new_zones['geometry'] = new_zones['geometry'].apply(lambda geom: geom.make_valid() if hasattr(geom, 'make_valid') else geom.buffer(0))

        # # Iterate over each municipality separately to avoid overlaps
        # for municipality_code in zones['KELA'].unique():
        #     municipality_zones = zones[zones['KELA'] == municipality_code]
        #     municipality_new_zones = new_zones[new_zones['KELA'] == municipality_code]

        #     for original_zone in municipality_zones.itertuples():
        #         original_zone_geom = original_zone.geometry
        #         try:
        #             intersection_areas = municipality_new_zones.geometry.intersection(original_zone_geom).area

        #             original_area = original_zone_geom.area
        #             new_areas = municipality_new_zones.geometry.area

        #             matching_new_zones = municipality_new_zones[
        #                 (intersection_areas / original_area > 0.05) |
        #                 (intersection_areas / new_areas > 0.05)
        #             ]                
        #         except Exception as e:
        #             print(f"Error processing geometry for zone {original_zone.SIJ2019}: {e}")
        #             continue
        #         if len(matching_new_zones) > 1:
        #             area_changes[original_zone.SIJ2019] = list(matching_new_zones.SIJ2023)
        #         elif len(matching_new_zones) == 1 and matching_new_zones.SIJ2023.values[0] != original_zone.SIJ2019:
        #             area_changes[original_zone.SIJ2019] = [matching_new_zones.SIJ2023.values[0]]
        #         elif len(matching_new_zones) == 0:
        #             print(f"Original zone {original_zone.SIJ2019} in municipality {municipality_code} has no matching new zone.")
        #             continue
        
        # # Group new zones by original zone id
        grouped = new_zones.groupby(original_zone_id)[new_zone_id].unique()

        area_changes = {}

        for orig_id, new_ids in grouped.items():
            new_ids = list(new_ids)

            # Skip unchanged zones (same ID)
            if len(new_ids) == 1 and new_ids[0] == orig_id:
                continue

            area_changes[orig_id] = new_ids


        return area_changes if area_changes else None

    def _read_landcover(self, zones:gpd.GeoDataFrame, landcover_filepath: str, year:int, zone_id: str) -> gpd.GeoDataFrame:
        try:
            import rasterstats
        except ImportError:
            raise ImportError("The 'rasterstats' library is required to calculate built area.")

        sijoittelualueet = zones.to_crs("EPSG:3067")
        corine = rasterstats.zonal_stats(sijoittelualueet.geometry, landcover_filepath, categorical=True)
        df_corine = pd.DataFrame(data=corine)
                # Makes sure that all columns are present, even if some land use types are missing in the data
        if year == 2012:
            expected_cols = list(range(1, 49))
        elif year >= 2018:
            expected_cols = list(range(1, 50))
        df_corine = df_corine.reindex(columns=expected_cols, fill_value=0)

        landcover = sijoittelualueet.join(df_corine)
        landcover = self.calculate_landuse_metrics(landcover, year, zone_id)
        landcover.index.name = None
        return landcover

    def recalculate_landuse(
        self,
        zones: gpd.GeoDataFrame,
        landcover_file: str,
        year: int = 2023,
        area_changes: Optional[Dict[int, list[int]]] = None,
        use_raster: bool = True,
        original_zone_id: str = "SIJ2019",
        new_zone_id: str = "SIJ2023",
        external_zone_id_threshold: Optional[int] = 15500,
    ) -> tuple[pd.DataFrame, dict]:
        """
        Redistributes landuse data based on area changes and calculates the new landuse metrics for the modified zones.

        Parameters:
        - zones: GeoDataFrame of the new zones.
        - landcover_file: Path to the landcover raster file.
        - year: Year of the landcover data (default: 2023).
        - area_changes: Optional dictionary mapping original zone IDs to lists of new zone IDs.
        - use_raster: If True, uses CORINE raster data for redistribution; if False, uses land area shares.
        - original_zone_id: Source zone identifier column.
        - new_zone_id: Target zone identifier column.
        - external_zone_id_threshold: Helsinki-specific ID threshold retained for
          compatibility; set to None or a custom value for other zone systems.
        """

        # Corine ids representing built area, then convert squares to km^2
        original_landuse = self.landuse.copy()
        area_changes = area_changes or {}
        df_old = self._read_landcover(self.zones, landcover_file, year, zone_id=original_zone_id)
        df_new = self._read_landcover(zones, landcover_file, year, zone_id=new_zone_id)
        area_changes_mapped = {i: original for original, new in area_changes.items() for i in new}
        if use_raster:
            try:
                landuse_changes = {}

                for original, new_ids in area_changes.items():
                    # Ensure list-like
                    if not isinstance(new_ids, (list, tuple, set)):
                        new_ids = [new_ids]

                    new_ids = list(new_ids)

                    # Sum built area of all resulting zones
                    new_built_sum = df_new.loc[new_ids, 'builtar'].sum()

                    if new_built_sum == 0:
                        # Fallback: equal split to avoid losing population
                        share = 1.0 / len(new_ids)
                        for i in new_ids:
                            landuse_changes[i] = (original, share)
                    else:
                        for i in new_ids:
                            share = df_new.loc[i, 'builtar'] / new_built_sum
                            landuse_changes[i] = (original, share)

            except KeyError:
                raise KeyError(
                    "Area changes and zones do not match. Cut zones using a GIS editor, "
                    "or automatically split areas by setting split_areas=True"
                )

            df_new['detach'] = original_landuse['detach']
            df_new = self._calculate_detach_share_for_region(df_new, area_changes_mapped, original_landuse)
            df_new = df_new[['builtar', 'landar', 'sportsar', 'detach']]
            df = df_new.sort_index()
        # Only for redistributing future data, where corine is not available. 
        else:
            lnd_pred_list = []
            for index, row in zones.iterrows():
                original_zone = row[original_zone_id]
                new_zone = row[new_zone_id]
                if df_old.loc[original_zone, 'landar'] == 0:
                    land_area_share = 0
                    print(f"Warning: Original land area for zone {original_zone}, {new_zone} is 0. This can happen if the original zone had no land area, or if there was an issue with the landcover data. Setting land area share to 0 for this zone.")
                else:
                    land_area_share = df_new.loc[new_zone, 'landar'] / df_old.loc[original_zone, 'landar']
                if land_area_share > 1.0:
                    land_area_share = 1.0
                    print(f"Warning: Land area share for zone {original_zone}, {new_zone} is {land_area_share}. This can happen if the new zone has more land area than the original zone. Setting land area share to 1.0 for this zone.")
                if (
                    external_zone_id_threshold is not None
                    and isinstance(new_zone, (int, float, np.integer, np.floating))
                    and new_zone < external_zone_id_threshold
                ):
                    land_area_share = 1.0
                lnd_pred = {
                    new_zone_id: new_zone,
                    "builtar": original_landuse.loc[original_zone, 'builtar'] * land_area_share,
                    "landar": df_new.loc[new_zone, 'landar'],
                    "detach": original_landuse.loc[original_zone, 'detach'],
                }
                lnd_pred_list.append(lnd_pred)
                
            df = pd.DataFrame(lnd_pred_list).set_index(new_zone_id)
            # Make sure builtar is not larger than landar
            df['builtar'] = df.apply(lambda row: min(row['builtar'], row['landar']), axis=1)
            df = df.sort_index()
            landuse_changes = {}

            for original, new_ids in area_changes.items():
                new_built_sum = df_new.loc[new_ids, 'builtar'].sum()

                if new_built_sum == 0:
                    # fallback to equal split or skip
                    share = 1 / len(new_ids)
                    for i in new_ids:
                        landuse_changes[i] = (original, share)
                    continue

                for i in new_ids:
                    share = df_new.loc[i, 'builtar'] / new_built_sum
                    landuse_changes[i] = (original, share)
        return df, landuse_changes

    def recalculate_population(self, landuse_changes, new_zones, new_zones_id):
        original_population = self.population
        pop = original_population.copy()
        for id, landuse_share in landuse_changes.items():
            pop.loc[id, 'total'] = round(original_population.loc[landuse_share[0]]['total'] * landuse_share[1])
            pop.loc[id, 'sh_7-17'] = original_population.loc[landuse_share[0], 'sh_7-17']
            pop.loc[id, 'sh_1829'] = original_population.loc[landuse_share[0], 'sh_1829']
            pop.loc[id, 'sh_3049'] = original_population.loc[landuse_share[0], 'sh_3049']
            pop.loc[id, 'sh_5064'] = original_population.loc[landuse_share[0], 'sh_5064']
            pop.loc[id, 'sh_65-'] = original_population.loc[landuse_share[0], 'sh_65-']
        # Drop rows with ids not present in landuse_changes
        pop = pop[pop.index.isin(new_zones[new_zones_id])]
        pop = pop.sort_index()
        return pop
    
    def recalculate_workplace(self, landuse_changes, new_zones, new_zones_id):
        original_workplace = self.workplace
        print(original_workplace.columns)
        wrk = original_workplace.copy()
        for id, landuse_share in landuse_changes.items():
            wrk.loc[id, 'total'] = round(original_workplace.loc[landuse_share[0]]['total'] * landuse_share[1])
            wrk.loc[id, 'sh_serv'] = original_workplace.loc[landuse_share[0], 'sh_serv']
            wrk.loc[id, 'sh_shop'] = original_workplace.loc[landuse_share[0], 'sh_shop']
            wrk.loc[id, 'sh_logi'] = original_workplace.loc[landuse_share[0], 'sh_logi']
            wrk.loc[id, 'sh_indu'] = original_workplace.loc[landuse_share[0], 'sh_indu']
        wrk = wrk[wrk.index.isin(new_zones[new_zones_id])]
        wrk = wrk.sort_index()
        return wrk
    
    def recalculate_education(self, landuse_changes, new_zones, new_zones_id):
        # TODO: Actually recalculate from data
        original_education = self.education
        edu = original_education.copy()
        for id, landuse_share in landuse_changes.items():
            edu.loc[id, 'compreh'] = round(original_education.loc[landuse_share[0], 'compreh'] * landuse_share[1])
            edu.loc[id, 'secndry'] = round(original_education.loc[landuse_share[0], 'secndry'] * landuse_share[1])
            edu.loc[id, 'tertiary'] = round(original_education.loc[landuse_share[0], 'tertiary'] * landuse_share[1])
        edu = edu[edu.index.isin(new_zones[new_zones_id])]
        edu = edu.sort_index()
        return edu
    
    def recalculate_bikes(self, landuse_changes, new_zones, new_zones_id):
        # TODO: Actually recalculate from data
        # Currently not used in the model so only adding 0s now
        original_bikes = self.bikes
        bks = original_bikes.copy()
        for id, landuse_share in landuse_changes.items():
            if id == landuse_share[0]:
                bks.loc[id, 'distance'] = original_bikes.loc[landuse_share[0], 'distance']
                bks.loc[id, 'rel_capacity'] = original_bikes.loc[landuse_share[0], 'rel_capacity']
                bks.loc[id, 'rel_stations'] = original_bikes.loc[landuse_share[0], 'rel_stations']
                bks.loc[id, 'operator'] = original_bikes.loc[landuse_share[0], 'operator']
            else:
                bks.loc[id, 'distance'] = original_bikes.loc[landuse_share[0], 'distance']
                bks.loc[id, 'rel_capacity'] = 0.0
                bks.loc[id, 'rel_stations'] = 0.0
                bks.loc[id, 'operator'] = original_bikes.loc[landuse_share[0], 'operator']
        bks = bks[bks.index.isin(new_zones[new_zones_id])]
        bks = bks.sort_index()
        return bks
    
    def recalculate_parking(self, landuse_changes, new_zones, new_zones_id):
        original_parking= self.parking
        prk = original_parking.copy()
        for id, landuse_share in landuse_changes.items():
            prk.loc[id, 'parcosw'] = original_parking.loc[landuse_share[0], 'parcosw']
            prk.loc[id, 'parcose'] = original_parking.loc[landuse_share[0], 'parcose']
        prk = prk[prk.index.isin(new_zones[new_zones_id])]
        prk = prk.sort_index()
        return prk
    
    def recalculate_cars(self, landuse_changes, new_zones, new_zones_id):
        original_car = self.car
        car = original_car.copy()
        for id, landuse_share in landuse_changes.items():
            car.loc[id, 'caruse'] = original_car.loc[landuse_share[0], 'caruse']
            car.loc[id, 'cardens'] = original_car.loc[landuse_share[0], 'cardens']
        
        car = car[car.index.isin(new_zones[new_zones_id])]
        car = car.sort_index()
        return car
    
    def _calculate_detach_share_for_region(self, df, area_changes_mapped, original_lnd):
        for i in area_changes_mapped.keys():
            df.loc[i, 'detach'] = original_lnd.loc[area_changes_mapped[i], 'detach']
        
        return df
    
    def split_areas(
        self,
        network: emme_network.EmmeNetwork,
        output_directory: str,
        split_zones_filename: str = None,
        original_zone_id: str = "SIJ2019",
        new_zone_id: str = "SIJ2023",
        zone_id_column: Optional[str] = "SIJ_ID",
    ):
        """
        Split zones based on added centroids in the Emme scenario network.
        New zones are created using Voronoi polygons around the centroids within each original zone.
        Parameters:
        - scenario_directory: Path to the Emme scenario directory containing the network with added centroids.
        - output_directory: Directory to save the split zones GeoPackage.
        - split_zones_filename: Optional filename for the output GeoPackage. Defaults to "<new_zone_id>_aluejako_jaettu.gpkg".
        - original_zone_id: Column containing the input-zone identifiers.
        - new_zone_id: Column containing the centroid/target-zone identifiers.
        - zone_id_column: Optional additional zone-id column to update for generated geometries.
        Returns:
        - combined_zones: GeoDataFrame containing the original and split zones.
        - area_changes: Dictionary mapping original zone IDs to lists of new centroid node IDs used for splitting, useful for tracking area changes.
        """

        print("Splitting zones based on added centroids.")
        missing_columns = [
            column
            for column in (original_zone_id, new_zone_id)
            if column not in self.zones.columns
        ]
        if missing_columns:
            raise ValueError(f"Source zones are missing identifier column(s): {', '.join(missing_columns)}")
        if not os.path.exists(f"{output_directory}"):
            os.makedirs(f"{output_directory}")
        if not split_zones_filename:
            split_zones_filename = f"{new_zone_id}_aluejako_jaettu"
        split_zones_filename = Path(split_zones_filename)
        if split_zones_filename.suffix.lower() == ".gpkg":
            split_zones_filename = split_zones_filename.with_suffix("")

        centroids = network.centroids
        area_centroids = []

        for centroid in centroids.values():
            if centroid.id < 34000 or centroid.id >= 36000:
                area_centroids.append(centroid)
        
        # Create a dictionary with zones to split and the corresponding centroids
        area_changes = self._get_zones_to_split(area_centroids, new_zone_id=new_zone_id)
        
        if not area_changes:
            print("No zones to split.")
            return self.zones.copy(), {}
        # print(f"Zones to split: {area_changes}")
        
        split_zones = self.voronoi(
            self.zones,
            area_centroids,
            area_changes,
            original_zone_id=original_zone_id,
            new_zone_id=new_zone_id,
            zone_id_column=zone_id_column,
        )
        
        # Remove original zones that were split
        original_zones_to_keep = self.zones[~self.zones[new_zone_id].isin(area_changes.keys())]
        
        # Combine original zones with split zones
        combined_zones = pd.concat([original_zones_to_keep, split_zones], ignore_index=True)
        combined_zones.fillna(0, inplace=True)
        combined_zones.to_file(Path(output_directory) / f"{split_zones_filename.name}.gpkg", driver='GPKG')
        print("Zones split successfully.")
        
        return combined_zones, area_changes

    def _get_zones_to_split(
        self,
        centroids: list[emme_network.Node],
        new_zone_id: str = "SIJ2023",
    ):
        zones_to_split = {}
        for _, zone in self.zones.iterrows():
            matching_centroids = [
                centroid.id
                for centroid in centroids
                if Point(centroid.geometry).within(zone.geometry)
                and centroid.id != zone[new_zone_id]
            ]
            if matching_centroids:
                zones_to_split[zone[new_zone_id]] = matching_centroids + [zone[new_zone_id]]
        return zones_to_split

    @staticmethod
    def voronoi(
        zones: gpd.GeoDataFrame,
        centroids: list[emme_network.Node],
        zones_to_split,
        original_zone_id: str = "SIJ2019",
        new_zone_id: str = "SIJ2023",
        zone_id_column: Optional[str] = "SIJ_ID",
    ) -> gpd.GeoDataFrame:
        missing_columns = [
            column
            for column in (original_zone_id, new_zone_id)
            if column not in zones.columns
        ]
        if missing_columns:
            raise ValueError(f"Zones are missing identifier column(s): {', '.join(missing_columns)}")

        split_zones = []
        for zone_id, centroid_nodes in tqdm(zones_to_split.items(), total=len(zones_to_split), desc="Splitting zones based on centroids"):
            zone = zones.loc[zones[new_zone_id] == zone_id].iloc[0]
            matching_centroids: list[emme_network.Node] = []
            for centroid in centroids:
                if centroid.id in centroid_nodes:
                    matching_centroids.append(centroid)
            
            # Extract coordinates
            points = MultiPoint([centroid.geometry for centroid in matching_centroids])
            # Convert bounds to Polygon
            vor = voronoi_polygons(points, extend_to=zone.geometry)

            # Create new zones based on Voronoi regions
            for region in vor.geoms:
                if region.is_valid and region.intersects(zone.geometry):
                    intersection = region.intersection(zone.geometry)
                    # Pick the centroid that is within this region
                    matching_centroid = next(
                        (
                            centroid
                            for centroid in matching_centroids
                            if centroid.geometry.within(region)
                        ),
                        None,
                    )
                    if matching_centroid is None:
                        continue

                    split_zone = zone.to_dict()
                    split_zone[zones.geometry.name] = intersection
                    split_zone[new_zone_id] = matching_centroid.id
                    if zone_id_column is not None and zone_id_column in zones.columns:
                        split_zone[zone_id_column] = matching_centroid.id
                    split_zones.append(split_zone)

        return gpd.GeoDataFrame(
            split_zones,
            geometry=zones.geometry.name,
            crs=zones.crs,
            columns=zones.columns,
        )

    def fill_folder(self, lnd:pd.DataFrame, edu: pd.DataFrame, pop: pd.DataFrame, wrk: pd.DataFrame, bks: pd.DataFrame|None, prk:pd.DataFrame, car:pd.DataFrame|None, year: int, output_path:str):
        if not os.path.exists(f"{output_path}"):
            os.makedirs(f"{output_path}")

        def custom_format(x):
            if x > 10000:
                return f'{x:.0f}'
            else:
                return f'{x:.4g}'
        
        # BKS
        if bks is not None:
            f = open(f"{output_path}/{self.file_dict['bks']}", 'w')
            f.write('# Sharebikes 2023\n# rel_capacity: total capacity at stations / zone area\n# rel_stations: number of stations / zone_area\n# operator: operator city or region\n# HE: Helsinki-Espoo\n# VA: Vantaa\n# PO: Porvoo\n# LA: Lahti\n#\n')
            bks.to_csv(f, float_format='%.4g', sep="\t", lineterminator='\n')
            f.close()

        # CAR
        if car is not None:
            f = open(f"{output_path}/{self.file_dict['car']}", 'w')
            f.write('# cars of population 31.12.2017\n#\n# caruse: share of population that is car main user\n# cardens: cars per inhabitants\n#\n')
            car.to_csv(f, float_format='%.4g', sep="\t", lineterminator='\n')
            f.close()

        # CCO
        f = open(f"{output_path}/{self.file_dict['cco']}", 'w')
        f.write('# Car usage cost [eur/km]\n#\n')
        f.write("dist_cost\n")
        f.write(f'{self.car_cost.iloc[0, 0]:.4g}')
        f.close()

        # EDU
        edu = edu.astype({'compreh': 'int', 'secndry': 'int', 'tertiary': 'int'})
        f = open(f"{output_path}/{self.file_dict['edu']}", 'w')
        f.write('# Schools 2023\n#\n# compreh: Students in comprehensive school (1-9)\n# secndry: Students in upper secondary education (gymnasium, vocational)\n# tertiary: Students in tertiary education (university, college, polytechnic)\n#\n')
        edu.to_csv(f, sep="\t", lineterminator='\n')
        f.close()

        # EXT
        f = open(f"{output_path}/{self.file_dict['ext']}", 'w')
        f.write('# External growth\n#\n')
        self.external.to_csv(f, float_format='%.4g', sep="\t", lineterminator='\n')
        f.close()

        # LND
        f = open(f"{output_path}/{self.file_dict['lnd']}", 'w')
        f.write('# Land use 2023\n#\n# builtar: area of built environment\n# sportsar: area of sports or leisure facilities, currently not used in Helmet 5.0\n# detach: detached houses as share of total number of houses\n#\n')
        lnd.to_csv(f, float_format='%.4g', sep="\t", lineterminator='\n')
        f.close()

        # POP
        pop = pop.fillna(0)
        pop = pop.astype({'total': 'int','sh_7-17': 'float','sh_1829': 'float','sh_3049': 'float','sh_5064': 'float','sh_65-': 'float'})
        f = open(f"{output_path}/{self.file_dict['pop']}", 'w')
        f.write('# Population 2023\n#\n# total: total number of residents in zone\n# sh_7-17: share of population aged 7-17\n# sh_1829: share of population aged 18-29\n# sh_3049: share of population aged 30-49\n# sh_5064: share of population aged 50-64\n# sh_65-: share of population aged over 65\n#\n')
        pop.to_csv(f, float_format='%.4g', sep="\t", lineterminator='\n')
        f.close()

        # PNR
        if self.park_and_ride is not None:
            f = open(f"{output_path}/{self.file_dict['pnr']}", 'w')
            f.write('#  Park and ride\n# source: Fintraffic LIIPI\n# cost in euros per 12h\n#\n')
            self.park_and_ride.to_csv(f, float_format='%.4g', sep="\t", lineterminator='\n')
            f.close()

        # PRK, parking cost in split zones assumed to be the same as before splitting
        f = open(f"{output_path}/{self.file_dict['prk']}", 'w')
        f.write('# parking costs\n#\n# parcosw: parking cost at workplace\n# parcose: parking cost during errand\n#\n')
        prk.to_csv(f, float_format='%.4g', sep="\t", lineterminator='\n')
        f.close()

        # TCO
        f = open(f"{output_path}/{self.file_dict['tco']}", 'w')
        f.write('# Transit zone monthly cost HSL 2023 / others 2019\n#\n# J: Jarvenpaa\n# N: Nurmijarvi\n# V: Vihti\n# M: Mantsala/Hyvinkaa\n# P: Pornainen\n# DNJMP: Keski-Uudenmaan seutulippu\n# start: Matkahuolto 44 trips start fare\n# dist: Matkahuolto 44 trips distance fare\n#\n')
        self.transit_cost.to_csv(f, float_format='%.4g', sep="\t", lineterminator='\n')
        f.close()

        # TRK
        f = open(f"{output_path}/{self.file_dict['trk']}", 'w')
        f.write('# Truck allocations 2018\n#\n# Zones where trailer trucks are prohibited\n')
        for key, value in self.trucks.items():
            f.write(f'{key}\n')
            f.write(' '.join(map(str, value)))
            f.write('\n')
            if key == 'prohibited_zones':
                f.write('# Zones were garbage is taken\n')
        f.close()

        # WRK
        wrk = wrk.fillna(0)
        wrk = wrk.astype({'total': 'int', 'sh_serv': 'float', 'sh_shop': 'float', 'sh_logi': 'float', 'sh_indu': 'float'})
        f = open(f"{output_path}/{self.file_dict['wrk']}", 'w')
        f.write('# Workplaces 2022\n#\n# total: total number of workplaces in zone\n# sh_serv: service workplaces as share of total number of workplaces\n# sh_shop: retail workplaces as share of total number of workplaces\n# sh_logi: logistics workplaces as share of total number of workplaces\n# sh_indu: industry workplaces as share of total number of workplaces\n#\n')
        wrk.to_csv(f, float_format='%.4g', sep="\t", lineterminator='\n')
        f.close()

        return

    def calculate_landuse_metrics(self, gdf: gpd.GeoDataFrame, year: int, zone_id: str) -> gpd.GeoDataFrame:
        gdf['area'] = gdf['geometry'].area * 0.000001
        gdf = gdf.fillna(0)
        gdf['id'] = gdf.index
        if year == 2012:  
            built_columns = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15]
            water_columns = [46, 47, 48]
            wetland_columns = [40, 41, 42, 43, 44, 45]
            sports_columns = [13]
        elif year >= 2018:  # Corine has changed slightly
            built_columns = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16]
            water_columns = [47, 48, 49]
            wetland_columns = [41, 42, 43, 44, 45, 46]
            sports_columns = [14]
        gdf['builtar'] = (gdf[built_columns].sum(axis=1)) * AREA_MULTIPLIER
        gdf['vesi'] = (gdf[water_columns].sum(axis=1)) * AREA_MULTIPLIER
        gdf['kosteikko'] = (gdf[wetland_columns].sum(axis=1)) * AREA_MULTIPLIER
        gdf['sportsar'] = gdf[sports_columns].sum(axis=1) * AREA_MULTIPLIER

        gdf['landar'] = gdf.apply(lambda row: row['area']-row['vesi'] if row['vesi']>0 else row['builtar'], axis=1)
        gdf['builtar'] = gdf.apply(lambda row: row['builtar'] if row['builtar'] <= row['landar'] else row['landar'], axis=1)
        gdf['builtar'] = gdf['builtar'].apply(lambda x: 0.01 if x == 0 else x)  # Avoid division by zero in model system. Builtar might fall to 0 after splitting zones.
        gdf[zone_id] = gdf[zone_id].astype(int)
        gdf = gdf.set_index(zone_id).sort_index()
        gdf = gdf[['builtar', 'landar']]
    
        return gdf


