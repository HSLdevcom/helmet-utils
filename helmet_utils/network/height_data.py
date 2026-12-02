from __future__ import annotations

import os
import time
import tempfile
import multiprocessing
from concurrent.futures import ProcessPoolExecutor, as_completed
from typing import Dict, Tuple, Iterable, TYPE_CHECKING
from pathlib import Path

import httpx
import rasterio
import numpy as np
import geopandas as gpd
from shapely.geometry import Point
from rtree import index

from helmet_utils.utility_functions.zones import quadrat_cut_geometry

if TYPE_CHECKING:
    from .emme_network import EmmeNetwork, Node


class HeightData:
    def __init__(self, api_key: str, network: EmmeNetwork) -> None:
        self.api_key: str = api_key
        self.network: EmmeNetwork = network

        # Only regular nodes
        self.nodes: Dict[int, Node] = network.regular_nodes

        self.gdf_squares: gpd.GeoDataFrame | None = None

    @staticmethod
    def _split_geodataframe(gdf: gpd.GeoDataFrame, n_chunks: int) -> list[gpd.GeoDataFrame]:
        if gdf.empty:
            return []

        n_chunks = max(1, min(int(n_chunks), len(gdf)))
        boundaries = np.linspace(0, len(gdf), n_chunks + 1, dtype=int)
        return [
            gdf.iloc[start:end].copy()
            for start, end in zip(boundaries[:-1], boundaries[1:])
            if start < end
        ]

    def add_height_data_parallel(self, processors: int = 4, node_ids: Iterable[int] | None = None) -> None:
        processors = max(1, min(processors, multiprocessing.cpu_count()))

        print("Preparing nodes...")

        if node_ids is not None:
            nodes = {node_id: self.nodes[node_id] for node_id in node_ids if node_id in self.nodes}
        else:
            nodes = self.nodes

        if not nodes:
            print("No nodes available for elevation processing.")
            return

        node_coords: Dict[int, Tuple[float, float]] = {
            node_id: (node.geometry.x, node.geometry.y)
            for node_id, node in nodes.items()
        }

        gdf_nodes: gpd.GeoDataFrame = gpd.GeoDataFrame(
            {"node_id": list(node_coords.keys())},
            geometry=[Point(xy) for xy in node_coords.values()],
            crs="EPSG:3879"
        ).to_crs("EPSG:3067")

        self._prepare_area(gdf_nodes)

        if self.gdf_squares is None or self.gdf_squares.empty:
            print("No square tiles overlap the requested nodes.")
            return

        squares = self.gdf_squares.explode(index_parts=False)
        square_chunks = HeightData._split_geodataframe(squares, processors)

        print(f"Processing elevation data using {processors} processors...")

        updated_points: Dict[int, Point] = {}
        futures_to_watch = []

        with ProcessPoolExecutor(max_workers=processors) as executor:
            futures = [
                executor.submit(
                    HeightData.process_squares,
                    chunk,
                    gdf_nodes,
                    self.api_key
                )
                for chunk in square_chunks
            ]

            for i, future in enumerate(as_completed(futures), 1):
                result: Dict[int, Point] = future.result()
                updated_points.update(result)
                print(f"Progress: {int(i / len(futures) * 100)}%", end="\r")

        # Update Node geometries (adds Z-coordinates)
        for node_id, point in updated_points.items():
            if node_id in self.network.nodes:
                self.network.nodes[node_id].geometry = point

        print("\nFinished elevation processing.")

    def gradient(self, elevation_fixes: Path | None = None) -> None:
        print("Calculating gradients...")

        # Optional manual fixes
        if elevation_fixes:
            import pandas as pd
            df = pd.read_csv(elevation_fixes)

            for _, row in df.iterrows():
                node = self.network.nodes.get(row["node"])
                if node:
                    node.extra_attrs["@korkeus"] = float(row["elevation"])
                    geom = node.geometry
                    node.geometry = Point(geom.x, geom.y, float(row["elevation"]))

        # --- Compute gradients ---
        for link in self.network.links.values():
            i_node = link.i_node
            j_node = link.j_node

            z_i: float = i_node.geometry.z if i_node.geometry.has_z else 0.0
            z_j: float = j_node.geometry.z if j_node.geometry.has_z else 0.0

            # Store node elevations
            i_node.extra_attrs["@korkeus"] = z_i
            j_node.extra_attrs["@korkeus"] = z_j

            # Skip connectors
            if link.is_connector or j_node.id <= 0:
                slope = 0.0
            else:
                dist: float = i_node.geometry.distance(j_node.geometry)
                slope: float = ((z_i - z_j) / dist) * 100 if dist > 0 else 0.0

            link.extra_attrs["@kaltevuus"] = slope

        print("Gradient calculation complete.")


    @staticmethod
    def process_squares(
        squares: gpd.GeoDataFrame,
        gdf_nodes: gpd.GeoDataFrame,
        api_key: str
    ) -> Dict[int, Point]:

        if squares.empty:
            return {}

        idx = HeightData.build_index(gdf_nodes)
        results: Dict[int, Point] = {}

        for bounds in squares.bounds.values:
            min_x, min_y, max_x, max_y = bounds
            padded_bounds = (min_x - 10, min_y - 10, max_x + 10, max_y + 10)
            candidates = list(idx.intersection(padded_bounds))

            if not candidates:
                continue

            subset = gdf_nodes.iloc[candidates]
            bbox = subset.union_all().buffer(20).bounds

            elevations = HeightData.fetch_elevation(bbox, subset, api_key)
            results.update(elevations)

        return results


    @staticmethod
    def fetch_elevation(
        bounds: Tuple[float, float, float, float],
        subset: gpd.GeoDataFrame,
        api_key: str
    ) -> Dict[int, Point]:

        x1, y1, x2, y2 = bounds

        url = (
            "https://avoin-karttakuva.maanmittauslaitos.fi/ortokuvat-ja-korkeusmallit/wcs/v2"
            f"?service=WCS&version=2.0.1&request=GetCoverage&api-key={api_key}"
            "&CoverageID=korkeusmalli_2m"
            f"&SUBSET=E({int(x1)},{int(x2)})"
            f"&SUBSET=N({int(y1)},{int(y2)})"
            "&format=image/tiff&geotiff:compression=LZW"
        )

        def fetch() -> httpx.Response:
            last_error: httpx.RequestError | None = None
            for attempt in range(3):
                try:
                    r = httpx.get(url, timeout=10)
                    r.raise_for_status()
                    return r
                except httpx.RequestError as exc:
                    last_error = exc
                    if attempt < 2:
                        time.sleep(2)
            raise RuntimeError("Failed to fetch elevation data after 3 attempts") from last_error

        response = fetch()
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(delete=False) as tmp:
                temp_path = tmp.name
                tmp.write(response.content)

            results: Dict[int, Point] = {}

            with rasterio.open(tmp.name) as ds:
                for _, row in subset.iterrows():
                    pt: Point = row.geometry
                    node_id: int = row.node_id

                    r, c = ds.index(pt.x, pt.y)
                    elev = ds.read(1, window=((r, r+1), (c, c+1)))[0][0]

                    results[node_id] = Point(pt.x, pt.y, max(0.0, float(elev)))

            return results
        finally:
            if temp_path is not None and os.path.exists(temp_path):
                os.remove(temp_path)

    # ---------------------------------------------------------------------
    # UTILITIES
    # ---------------------------------------------------------------------

    def _prepare_area(self, gdf_nodes: gpd.GeoDataFrame) -> None:
        print("Preparing spatial tiles...")

        if gdf_nodes.empty:
            self.gdf_squares = gpd.GeoDataFrame(geometry=[], crs="EPSG:3067")
            return

        area = gdf_nodes.union_all().convex_hull
        tiles = quadrat_cut_geometry(area.buffer(10), quadrat_width=9500)
        tile_geometries = list(tiles.geoms) if hasattr(tiles, "geoms") else [tiles]

        gdf = gpd.GeoDataFrame(geometry=tile_geometries, crs="EPSG:3067")

        idx = self.build_index(gdf_nodes)

        gdf["has_nodes"] = gdf.geometry.apply(
            lambda geom: any(idx.intersection(geom.bounds))
        )

        self.gdf_squares = gdf[gdf["has_nodes"]].drop(columns="has_nodes")

    @staticmethod
    def build_index(gdf: gpd.GeoDataFrame) -> index.Index:
        idx = index.Index()
        for position, geom in enumerate(gdf.geometry):
            idx.insert(position, geom.bounds)
        return idx