import numpy as np
import pandas as pd
import geopandas as gpd

from shapely.geometry import LineString, MultiPolygon, Polygon
from shapely.ops import split, unary_union



def quadrat_cut_geometry(geometry, quadrat_width, min_num=3):
    """
    Split a Polygon or MultiPolygon up into sub-polygons of a specified size.


    The MIT License (MIT)

    Copyright (c) 2016-2024 Geoff Boeing https://geoffboeing.com/

    Permission is hereby granted, free of charge, to any person obtaining a copy
    of this software and associated documentation files (the "Software"), to deal
    in the Software without restriction, including without limitation the rights
    to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
    copies of the Software, and to permit persons to whom the Software is
    furnished to do so, subject to the following condition

    Parameters
    ----------
    geometry : shapely.geometry.Polygon or shapely.geometry.MultiPolygon
        the geometry to split up into smaller sub-polygons
    quadrat_width : numeric
        the linear width of the quadrats with which to cut up the geometry (in
        the units the geometry is in)
    min_num : int
        the minimum number of linear quadrat lines (e.g., min_num=3 would
        produce a quadrat grid of 4 squares)

    Returns
    -------
    geometry : shapely.geometry.MultiPolygon
    """
    # create n evenly spaced points between the min and max x and y bounds
    if quadrat_width == "YKR":
        # Perform grid cutting according to YKR grid
        quadrat_width = 250  # YKR grid size in meters
        west, south, east, north = geometry.bounds
        # Move bounds to force YKR squares YKR zone bounds example: 410500, 410750; 6844750, 6845000
        west = west - (west % quadrat_width) 
        south = south - (south % quadrat_width)
        east = east + (quadrat_width - (east % quadrat_width)) if (east % quadrat_width) != 0 else east
        north = north + (quadrat_width - (north % quadrat_width)) if (north % quadrat_width) != 0 else north

    else:
        west, south, east, north = geometry.bounds
    x_num = int(np.ceil((east - west) / quadrat_width) + 1)
    y_num = int(np.ceil((north - south) / quadrat_width) + 1)
    x_points = np.linspace(west, east, num=max(x_num, min_num))
    y_points = np.linspace(south, north, num=max(y_num, min_num))

    # create a quadrat grid of lines at each of the evenly spaced points
    vertical_lines = [LineString([(x, y_points[0]), (x, y_points[-1])]) for x in x_points]
    horizont_lines = [LineString([(x_points[0], y), (x_points[-1], y)]) for y in y_points]
    # Create a list of all the center points of the resulting squares
    lines = vertical_lines + horizont_lines

    # recursively split the geometry by each quadrat line
    geometries = [geometry]

    for line in lines:
        # split polygon by line if they intersect, otherwise just keep it
        split_geoms = [split(g, line).geoms if g.intersects(line) else [g] for g in geometries]
        # now flatten the list and process these split geoms on the next line in the list of lines
        geometries = [g for g_list in split_geoms for g in g_list]
    
    # Clip geometries with the original geometry, then merge squares less than 66% of the size of full squares with adjacent squares
    if quadrat_width == 250:
        problematic_geoms_num = 0
        full_square_area = quadrat_width * quadrat_width
        clipped_geometries = []
        for geom in geometries:
            clipped_geom = geom.intersection(geometry)
            if not clipped_geom.is_empty:
                clipped_geometries.append(clipped_geom)
        
        # Iteratively merge small geometries with adjacent ones until they are large enough
        geometries = clipped_geometries
        cut_squares = pd.DataFrame(geometries, columns=["geometry"])
        cut_squares["to_merge"] = cut_squares["geometry"].apply(lambda g: g.area < (0.66 * full_square_area))

        while cut_squares["to_merge"].any():
            small_geoms = cut_squares[cut_squares["to_merge"]]["geometry"].tolist()
            large_geoms = cut_squares[~cut_squares["to_merge"]]["geometry"].tolist()
            merged_indices = set()
            progress_made = False  # Track if any merging happens in this iteration

            for i, small_geom in enumerate(small_geoms):
                # First, try to merge with large geoms that have the full square area
                prioritized_large_geoms = [lg for lg in large_geoms if lg.area == full_square_area]
                other_large_geoms = sorted([lg for lg in large_geoms if lg.area != full_square_area], key=lambda g: g.area)

                merged = False
                # Attempt to merge with prioritized large geoms (full square area)
                for j, large_geom in enumerate(prioritized_large_geoms):
                    if small_geom.touches(large_geom):
                        new_geom = unary_union([small_geom, large_geom])
                        large_geoms[large_geoms.index(large_geom)] = new_geom  # Update the original list
                        merged_indices.add(i)
                        progress_made = True
                        merged = True
                        break

                # If no merge happened with prioritized geoms, try the smallest other large geoms
                if not merged:
                    for j, large_geom in enumerate(other_large_geoms):
                        if small_geom.touches(large_geom):
                            new_geom = unary_union([small_geom, large_geom])
                            large_geoms[large_geoms.index(large_geom)] = new_geom  # Update the original list
                            merged_indices.add(i)
                            progress_made = True
                            merged = True
                            break

                # If still no merge happened, try merging with another small geom
                if not merged:
                    for j, other_small_geom in enumerate(small_geoms):
                        if i != j and small_geom.touches(other_small_geom):
                            new_geom = unary_union([small_geom, other_small_geom])
                            small_geoms[j] = new_geom  # Update the small geoms list
                            merged_indices.add(i)
                            progress_made = True
                            break

            # Update the cut_squares DataFrame
            remaining_small_geoms = [g for i, g in enumerate(small_geoms) if i not in merged_indices]
            geometries = large_geoms + remaining_small_geoms
            cut_squares = pd.DataFrame(geometries, columns=["geometry"])
            cut_squares["to_merge"] = cut_squares["geometry"].apply(lambda g: g.area < (0.66 * full_square_area))

            # Break the loop if no progress is made
            if not progress_made:
                # Make a geopackage of problematic geometries by appending as a layer
                problematic_geoms = cut_squares[cut_squares["to_merge"]]
                if not problematic_geoms.empty:
                    problematic_geoms_num += 1
                    gdf_problematic = gpd.GeoDataFrame(problematic_geoms, geometry="geometry", crs="EPSG:3067")
                    gdf_problematic.to_file("problematic_geometries.gpkg", layer=f"problematic_geometries_{problematic_geoms_num}", driver="GPKG", mode="a")
                break

        geometries = cut_squares["geometry"].tolist()

    # Ensure all geometries are Polygons before creating the MultiPolygon
    polygons = []
    for geom in geometries:
        if isinstance(geom, Polygon):
            polygons.append(geom)
        elif isinstance(geom, MultiPolygon):
            polygons.extend(geom.geoms)

    return MultiPolygon(polygons)
