from __future__ import annotations

from typing import Optional, Tuple, Union
import time
import hashlib

import geopandas as gpd
import numpy as np
import requests
import webbrowser


RYHTI_URL = (
    "https://paikkatiedot.ymparisto.fi/geoserver/ryhti_building/ogc/features/v1/"
    "collections/open_building/items"
)


# CORE API FETCH
def _fetch_from_api(
    bbox: Tuple[float, float, float, float],
    max_retries: int = 3
) -> dict:
    minx, miny, maxx, maxy = bbox

    url = (
        f"{RYHTI_URL}?f=application/json"
        f"&bbox={minx},{miny},{maxx},{maxy}"
    )

    for _ in range(max_retries):
        try:
            r = requests.get(url, timeout=10)
            r.raise_for_status()
            return r.json()
        except Exception:
            time.sleep(2)

    raise RuntimeError("Failed to fetch RYHTI data after retries")


# OPTIONAL SIMPLE IN-MEMORY CACHE (session-only)
_RYHTI_MEMORY_CACHE: dict[str, gpd.GeoDataFrame] = {}


def _bbox_key(bbox: Tuple[float, float, float, float]) -> str:
    return hashlib.md5(str(bbox).encode()).hexdigest()


# CORE FETCH + PARSE
def _get_ryhti_by_bbox(
    bbox: Tuple[float, float, float, float],
    output_crs: str = "EPSG:3879",
    use_memory_cache: bool = False
) -> gpd.GeoDataFrame:

    key = _bbox_key(bbox)

    if use_memory_cache and key in _RYHTI_MEMORY_CACHE:
        return _RYHTI_MEMORY_CACHE[key]

    data = _fetch_from_api(bbox)

    features = data.get("features", [])
    if not features:
        return gpd.GeoDataFrame(columns=["geometry"], crs=output_crs)

    gdf = gpd.GeoDataFrame.from_features(features)
    gdf.set_crs("EPSG:4326", inplace=True)
    gdf = gdf.to_crs(output_crs)

    if use_memory_cache:
        _RYHTI_MEMORY_CACHE[key] = gdf

    return gdf


def get_ryhti(
    geometry: Optional[gpd.GeoDataFrame] = None,
    zones: Optional[gpd.GeoDataFrame] = None,
    zone_id: Optional[int] = None,
    zone_id_column: str = "SIJ2023",
    visualize: bool = False,
    output_crs: str = "EPSG:3879",
    use_memory_cache: bool = False
) -> Optional[gpd.GeoDataFrame]:
    """
    Fetch RYHTI building data for a polygon or zone.

    Parameters:
    - geometry: direct polygon GeoDataFrame
    - zones + zone_id: alternative lookup method
    - zone_id_column: identifier column used to select the zone from ``zones``
    - use_memory_cache: session-only cache (default OFF)
    """

    if geometry is None:
        if zones is None or zone_id is None:
            raise ValueError("Provide either geometry OR (zones + zone_id)")

        geometry = zones[zones[zone_id_column] == zone_id]

    if geometry.empty:
        return None

    geom_4326 = geometry.to_crs("EPSG:4326").geometry.iloc[0]
    bbox = geom_4326.bounds

    gdf = _get_ryhti_by_bbox(
        bbox=bbox,
        output_crs=output_crs,
        use_memory_cache=use_memory_cache
    )

    if gdf.empty:
        return gdf

    gdf = gdf.clip(geometry.to_crs(output_crs))

    if visualize and not gdf.empty:
        m = gdf.explore()
        m.save("ryhti.html")
        webbrowser.open("ryhti.html")

    return gdf

def get_ryhti_clusters_within_zone(
    zones: gpd.GeoDataFrame,
    zone_id: int,
    n_clusters: int,
    max_iter: int = 100,
    visualize: bool = False,
    zone_id_column: str = "SIJ2023",
) -> Optional[np.ndarray]:
    """Cluster buildings within a zone selected by ``zone_id_column``."""

    ryhti_data = get_ryhti(
        zones=zones,
        zone_id=zone_id,
        zone_id_column=zone_id_column,
        visualize=visualize
    )

    if ryhti_data is None or ryhti_data.empty:
        return None

    ryhti_data = ryhti_data.to_crs("EPSG:3879")

    ryhti_data["floor_area"] = ryhti_data["floor_area"].replace(0, np.nan)
    ryhti_data["floor_area"] = ryhti_data["floor_area"].fillna(
        ryhti_data["gross_floor_area"]
    )

    coords = np.column_stack((ryhti_data.geometry.x, ryhti_data.geometry.y))
    weights = ryhti_data["floor_area"].to_numpy()

    from sklearn.cluster import KMeans

    model = KMeans(
        n_clusters=n_clusters,
        random_state=42,
        max_iter=max_iter
    )

    model.fit(coords, sample_weight=weights)

    return model.cluster_centers_