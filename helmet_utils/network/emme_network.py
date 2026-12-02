import webbrowser
import geopandas as gpd
import pandas as pd
import numpy as np
from pandas.api.types import is_float_dtype, is_integer_dtype
from datetime import datetime
from shapely.geometry import Point, LineString
from shapely.ops import transform as shapely_transform
import pyproj

from tabulate import tabulate
from .height_data import HeightData
from pathlib import Path
from tqdm import tqdm
import concurrent.futures
import os

from helmet_utils.utility_functions.ryhti import get_ryhti

class Node:
    """
    A class representing a node in the EMME network.
    """
    def __init__(self, node_id:int, geometry: Point, ui1, ui2, ui3, label, is_centroid=0, extra_attrs=None, network=None):
        self.id = node_id
        self._geometry = None
        self.x = None
        self.y = None
        self.geometry = geometry
        self.data1 = ui1
        self.data2 = ui2
        self.data3 = ui3
        self.label = label
        self.is_centroid = is_centroid
        self.extra_attrs = extra_attrs if extra_attrs is not None else {}
        self._network = network  # Reference to the EmmeNetwork this node belongs to

    @property
    def geometry(self):
        return self._geometry

    @geometry.setter
    def geometry(self, geometry):
        if geometry is None:
            self._geometry = None
            self.x = None
            self.y = None
            return

        if isinstance(geometry, (list, tuple, np.ndarray)):
            coords = list(geometry)
            if len(coords) == 2:
                geometry = Point(float(coords[0]), float(coords[1]))
            elif len(coords) >= 3:
                geometry = Point(float(coords[0]), float(coords[1]), float(coords[2]))
            else:
                raise ValueError(f"Unsupported geometry coordinates: {geometry!r}")

        if hasattr(geometry, "geom_type") and geometry.geom_type == "Point":
            self._geometry = geometry
            self.x = geometry.x
            self.y = geometry.y
            return

        raise TypeError(f"Node geometry must be a shapely Point or coordinate-like sequence, got {type(geometry).__name__}")
    
    def list_attribute_names(self):
        return ['id', 'geometry', 'x', 'y', 'data1', 'data2', 'data3', 'label', 'is_centroid'] + list(self.extra_attrs.keys())

    @property
    def is_intersection(self):
        pass  # Placeholder for future implementation

    def __str__(self):
        return self.id

    def incoming_links(self):
        if self._network:
            return [link for link in self._network.links.values() if link.j_node == self]
        return []

    def outgoing_links(self):
        if self._network:
            return [link for link in self._network.links.values() if link.i_node == self]
        return []

    def __repr__(self):
        return f"Node({self.id}, geometry=Point({self.x}, {self.y}), ui1={self.data1}, ui2={self.data2}, ui3={self.data3}, label='{self.label}', is_centroid={self.is_centroid}, {', '.join(f'{k}={v}' for k, v in self.extra_attrs.items())})"
    
class Link:
    """
    A class representing a link in the EMME network.
    """
    def __init__(self, from_node: Node, to_node: Node, length: float, modes: str, type:int, lanes:float, vdf:int, ul1, ul2, ul3, extra_attrs=None, network=None):
        self.i_node = from_node
        self.j_node = to_node
        self.length = length
        self.modes = modes
        self.type = type
        self.num_lanes = lanes
        self.volume_delay_func = vdf
        self.data1 = ul1
        self.data2 = ul2
        self.data3 = ul3
        self.extra_attrs = extra_attrs if extra_attrs is not None else {}
        self._network = network  # Reference to the EmmeNetwork this link belongs to
    
    def list_attribute_names(self):
        return ['i_node', 'j_node', 'length', 'modes', 'type', 'num_lanes', 'volume_delay_func', 'data1', 'data2', 'data3'] + list(self.extra_attrs.keys())

    def recalculate_length(self, how='euclidean'):
        """
        Recalculate the length of the link based on the coordinates of the from and to nodes.
        """
        if how=='euclidean' and self.i_node.geometry and self.j_node.geometry:
            self.length = self.i_node.geometry.distance(self.j_node.geometry)
        elif how=='network':
            # Use osmnx library to calculate network distance.
            raise NotImplementedError("Network distance calculation is not implemented yet.")
        else:
            raise ValueError("Both i_node and j_node must have valid geometries.")

    @property
    def id(self):
        return f"{self.i_node.id}-{self.j_node.id}"

    @property
    def geometry(self):
        if self.i_node.geometry is None or self.j_node.geometry is None:
            return None

        i_point = self.i_node.geometry
        j_point = self.j_node.geometry

        if i_point.geom_type != "Point" or j_point.geom_type != "Point":
            raise TypeError("Link geometry requires point geometries on both end nodes.")

        if i_point.has_z and j_point.has_z:
            return LineString([(i_point.x, i_point.y, i_point.z), (j_point.x, j_point.y, j_point.z)])
        return LineString([(i_point.x, i_point.y), (j_point.x, j_point.y)])
    
    @property
    def is_connector(self):
        # Check if the link connects to a centroid node
        return self.i_node.is_centroid or self.j_node.is_centroid
    
    @property
    def reverse_link(self):
        # Return the reverse link if it exists in the network
        reverse_id = f"{self.j_node.id}-{self.i_node.id}"
        if self._network and reverse_id in self._network.links:
            return self._network.links.get(reverse_id, None)
        return None
    
    def __str__(self):
        return self.id
   
    def __repr__(self):
        return f"Link({self.id}, length={self.length}, modes={self.modes}, type={self.type}, lanes={self.num_lanes}, vdf={self.volume_delay_func}, ul1={self.data1}, ul2={self.data2}, ul3={self.data3}, {', '.join(f'{k}={v}' for k, v in self.extra_attrs.items())})"
    
class EmmeNetwork:
    """
    This is a class for working with an EMME network. Created in scenario_reader.py
    """

    def __init__(self, nodes: dict[int, Node], links: dict[str, Link]):
        self.nodes = nodes
        self.links = links

        # Set back-references to the network in nodes and links
        for node in self.nodes.values():
            node._network = self
        for link in self.links.values():
            link._network = self

    @property
    def centroids(self) -> dict[int,Node]:
        # Return a set of centroid Node objects
        return {node.id: node for node in self.nodes.values() if node.is_centroid}
    
    @property
    def regular_nodes(self) -> dict[int,Node]:
        # Return a set of regular (non-centroid) Node objects
        return {node.id: node for node in self.nodes.values() if not node.is_centroid}

    def available_node_identifier(self, start_id=1, end_id=999999):
        existing_ids = set(self.nodes.keys())
        available_id = start_id
        while available_id in existing_ids and available_id <= end_id:
            available_id += 1
        # If we have exhausted the range of possible IDs, raise an error
        if available_id > end_id:
            raise ValueError("No available node identifiers in the specified range.")
        return available_id

    def node(self, node_id):
        return self.nodes.get(node_id, None)
    
    def link(self, i_node_id, j_node_id):
        link_id = f"{i_node_id}-{j_node_id}"
        return self.links.get(link_id, None)
    
    def attributes(self, attribute_type: str):
        if attribute_type.lower() == 'node':
            # All nodes should have the same attributes, so we can just return the attributes of the first node
            return self.nodes[next(iter(self.nodes))].list_attribute_names() if self.nodes else []
        elif attribute_type.lower() == 'link':
            return self.links[next(iter(self.links))].list_attribute_names() if self.links else []
        else:
            raise ValueError("Invalid attribute type. Use 'node' or 'link'. Other types have not been implemented yet.")

    def links_to_geodataframe(self):
        # Convert links to GeoDataFrame
        data = []
        for link in self.links.values():
            row = {
                'From': link.i_node.id,
                'To': link.j_node.id,
                'Length': link.length,
                'Modes': link.modes,
                'Typ': link.type,
                'Lan': link.num_lanes,
                'VDF': link.volume_delay_func,
                'geometry': link.geometry,
                'Data1': link.data1,
                'Data2': link.data2,
                'Data3': link.data3,
            }
            row.update(link.extra_attrs)
            data.append(row)
        return gpd.GeoDataFrame(data, geometry='geometry', crs='EPSG:3879')
    
    def nodes_to_geodataframe(self):
        # Convert links to GeoDataFrame
        data = []
        for node in self.nodes.values():
            row = {
                'Node': node.id,
                'Data1': node.data1,
                'Data2': node.data2,
                'Data3': node.data3,
                'Label': node.label,
                'geometry': node.geometry,
                'X-coord': node.geometry.x,
                'Y-coord': node.geometry.y,
                'is_centroid': node.is_centroid,
                '@hsl': 1 if any(char in node.label for char in 'ABCDE') else 0,
                # Add other attributes as needed
            }
            row.update(node.extra_attrs)
            data.append(row)
        return gpd.GeoDataFrame(data, geometry='geometry', crs='EPSG:3879')

    def visualize(self, visualization_type='default', column=None, cmap=None):
        to_be_visualized = self.links_to_geodataframe()
        to_be_visualized['geometry'] = to_be_visualized['geometry'].apply(lambda x: x.offset_curve(-0.6))
        # Define different visualizations based on the type
        if (visualization_type == 'default'):
            columns_to_drop = [col for col in to_be_visualized.columns if col.startswith('@')]
            # Drop the columns and use the 'explore' method from GeoDataFrame
            no_extras = to_be_visualized.drop(columns=columns_to_drop)
            map = no_extras.explore(column=column, cmap=cmap)
            map.save('map.html')
            webbrowser.open('map.html')
        elif (visualization_type == 'bikes'):
            visualize_bikes = to_be_visualized[to_be_visualized['@pyoratieluokka']>0].copy()
            visualize_bikes['geometry'] = visualize_bikes['geometry'].apply(lambda x: x.offset_curve(-1))
            map = to_be_visualized.explore(column=column, cmap=cmap)
            visualize_bikes.explore(m=map, column="@pyoratieluokka", cmap=cmap)
            map.save('map.html')
            webbrowser.open('map.html')
        elif (visualization_type == 'all'):
            map = to_be_visualized.explore(column=column, cmap=cmap)
            map.save('map.html')
            webbrowser.open('map.html')

    def update_nodes(self, updated_nodes: dict, recalculate_lengths=True):
        """
        Update the nodes in the network with the provided updated nodes dict.
        Only recalculate link lengths for links that include an updated node.
        """
        updated_node_ids = set(updated_nodes.keys())
        for node_id, updated_node in updated_nodes.items():
            if node_id in self.nodes:
                self.nodes[node_id].geometry = updated_node.geometry
                self.nodes[node_id].is_centroid = updated_node.is_centroid
                self.nodes[node_id].data1 = updated_node.data1
                self.nodes[node_id].data2 = updated_node.data2
                self.nodes[node_id].data3 = updated_node.data3
                self.nodes[node_id].label = updated_node.label
                self.nodes[node_id].extra_attrs = updated_node.extra_attrs
            else:
                self.nodes[node_id] = updated_node
        # Only update links that include an updated node
        self.links.update({link_id: link for link_id, link in self.links.items() if link.i_node.id in updated_node_ids or link.j_node.id in updated_node_ids})
        if recalculate_lengths:
            for link in self.links.values():
                if link.i_node.id in updated_node_ids or link.j_node.id in updated_node_ids:
                    link.recalculate_length()

    
    # Functions for modifying the network

    def add_gradients(
        self,
        api_key: str,
        processors: int,
        elevation_fixes: Path | None = None,
        full: bool = True,
        in_place: bool = True
    ) -> "EmmeNetwork":
        """
        Adds elevation (@korkeus) to nodes and slope (@kaltevuus) to links.

        Parameters:
        - api_key: API key for elevation service
        - processors: number of parallel workers
        - elevation_fixes: optional CSV for correcting elevation data
        - full: if False, only compute missing gradients
        - in_place: if True, modifies the network; otherwise returns a copy
        """

        if elevation_fixes is None:
            elevation_fixes = Path(__file__).resolve().parent.parent / "data" / "elevation_fixes.csv"

        network: "EmmeNetwork" = self if in_place else self._deepcopy()

        # Ensure height data attributes exist
        if "@kaltevuus" not in network.attributes("link"):
            for link in network.links.values():
                link.extra_attrs["@kaltevuus"] = 0.0

        if "@korkeus" not in network.attributes("node"):
            for node in network.nodes.values():
                node.extra_attrs["@korkeus"] = 0.0

        # Determine which nodes actually need elevation updates
        nodes_to_update: set[int]

        if full:
            nodes_to_update = set(network.nodes.keys())
        else:
            nodes_to_update = set()

            for link in network.links.values():
                i_node = link.i_node
                j_node = link.j_node

                # Skip connectors (based on centroid rule)
                if i_node.is_centroid or j_node.is_centroid:
                    continue

                # Conditions for recomputation
                if (
                    link.extra_attrs.get("@kaltevuus", 0.0) == 0.0
                    or i_node.extra_attrs.get("@korkeus", 0.0) == 0.0
                    or j_node.extra_attrs.get("@korkeus", 0.0) == 0.0
                ):
                    nodes_to_update.add(i_node.id)
                    nodes_to_update.add(j_node.id)

            if not nodes_to_update:
                return network

        # Run elevation + gradient computation
        height_data = HeightData(api_key=api_key, network=network)
        height_data.add_height_data_parallel(processors=processors, node_ids=nodes_to_update)
        height_data.gradient(elevation_fixes=elevation_fixes)

        return network
        
    def recalculate_lengths(self, where='all', how='euclidean', inplace=False):
        """
        Recalculate the lengths of the links in the network.
        
        Parameters:
        - where: 'all' to recalculate all links, 'centroids' to recalculate only centroid links.
        - how: 'euclidean' for Euclidean distance, 'network' for network distance.
        - inplace: If True, modifies the current object; if False, returns a new EmmeNetwork object.
        """
        network = self if inplace else self._deepcopy()

        if where == 'connectors' or where == 'centroids':
            links_to_update = [link for link in self.links.values() if link.i_node.is_centroid or link.j_node.is_centroid]
        else:
            links_to_update = self.links.values()

        if how == 'euclidean':
            for link in links_to_update:
                link.length = link.geometry.length
        elif how == 'network' and where == 'all':
            # TODO: Calculate using osmnx library or similar
            # This is a placeholder for network distance calculation.
            raise NotImplementedError("Network distance calculation is not implemented yet.")
        elif how == 'network' and where == 'centroids':
            raise NotImplementedError("Network distance calculation for centroids is not implemented.")
        else:
            raise ValueError("Invalid 'how' parameter. Use 'euclidean' or 'network'.")
        
        for link in links_to_update:
            network.links[link.id] = link
        
        return network

    
    def reposition_centroids(self, zones:gpd.GeoDataFrame, method:str, corine_raster_file=None, only_new=False, sij_id="SIJ2023", old_sij_id=None, recalculate_lengths=True, n_workers=4,):
        """
        Reposition centroids based on the provided zones and Corine raster file.

        Parameters:
        - zones: GeoDataFrame containing the zones with geometries.
        - method: Method to compute the new centroid position ('corine' or 'ryhti').
        - corine_raster_file: Path to the Corine raster file for land use data
        """
        zones = zones.to_crs("EPSG:3067")
        centroids = [c for c in self.centroids.values() if c.id <= 33999]
        project = pyproj.Transformer.from_crs("EPSG:3067", "EPSG:3879", always_xy=True).transform

        if only_new and old_sij_id is None:
            raise ValueError("To reposition new centroids, please provide the old_sij_id parameter.")
        method = self._normalize_centroid_method(method)

        if only_new and old_sij_id is not None:
            self.create_missing_centroids(zones, method, corine_raster_file, n_workers, sij_id, old_sij_id, recalculate_lengths)
        else:
            if old_sij_id is not None:
                self.create_missing_centroids(zones, method, corine_raster_file, n_workers, sij_id, old_sij_id, recalculate_lengths)
            args = []
            for centroid in centroids:
                zone_id = centroid.id
                zone = zones.loc[zones[sij_id] == zone_id]
                args.append((method, zone_id, zone, corine_raster_file))
            # Run in parallel and collect results
            results = []
            with concurrent.futures.ProcessPoolExecutor(max_workers=n_workers) as executor:
                for zone_id, new_center in tqdm(executor.map(self._centroid_reposition_worker, args), total=len(args), desc="Repositioning centroids"):
                    if new_center is not None:
                        new_center_3879 = shapely_transform(project, new_center)
                        results.append((zone_id, new_center_3879))
            self._apply_centroid_results(results, recalculate_lengths=recalculate_lengths)
    
    @staticmethod
    def _normalize_centroid_method(method: str) -> str:
        """Normalize centroid methods to the canonical names used in the network logic."""
        if method is None:
            raise ValueError("Centroid method must be provided.")

        normalized = str(method).strip().lower().replace("_", "-")
        aliases = {
            "corine": "corine",
            "corine-weighted": "corine",
            "ryhti": "ryhti",
            "ryhti-weighted": "ryhti-weighted",
            "ryhti-weighted-average": "ryhti-weighted",
            "ryhti-median": "ryhti-median",
        }
        if normalized not in aliases:
            raise ValueError(
                f"Unsupported centroid method '{method}'. "
                "Use one of: corine, ryhti, ryhti-weighted, ryhti-median."
            )
        return aliases[normalized]

    def create_new_centroids_in_zone(self, original_zone_number:int, centroid_geoms:list, replace_existing:bool=True, use_wild_numbers:bool=True):
        """
        Increases the number of centroids within an existing zone by adding new centroids at specified geometries.

        Parameters:
        - original_zone_number: The zone number where new centroids will be added.
        - centroid_geoms: List of shapely Point geometries for the new centroids.
        - replace_existing: If True, the original centroid will be replaced with the first new centroid using the original zone id.
                            If False, the original centroid will be kept as is, and new centroids will be assigned new ids.
        - use_wild_numbers: If True, new centroids will be assigned wild numbers
                            If False, official numbering allocations will be used.
        """    
        for i, centroid in enumerate(centroid_geoms):
            if i == 0 and replace_existing:
                new_centroid_id = original_zone_number
            else:
                if use_wild_numbers:
                    new_centroid_id = self.available_node_identifier(start_id=36000)
                else:
                    new_centroid_id = self.available_node_identifier(start_id=original_zone_number)
            ui1 = self.nodes[original_zone_number].data1
            ui2 = self.nodes[original_zone_number].data2
            ui3 = self.nodes[original_zone_number].data3
            label = self.nodes[original_zone_number].label
            new_centroid = Node(new_centroid_id, centroid, ui1, ui2, ui3, label, is_centroid=1)
            self.nodes[new_centroid_id] = new_centroid
        return 

    def _apply_centroid_results(self, results, recalculate_lengths: bool = True):
        """Apply updated centroid geometries and refresh connector lengths once."""
        if not results:
            return

        for zone_id, new_center_3879 in results:
            if zone_id in self.nodes:
                self.nodes[zone_id].geometry = new_center_3879

        if recalculate_lengths:
            updated_nodes = {zone_id: self.nodes[zone_id] for zone_id, _ in results if zone_id in self.nodes}
            self.update_nodes(updated_nodes, recalculate_lengths=True)

    def create_missing_centroids(self, zones, method, corine_raster_file, n_workers:int, sij_id, old_sij_id, recalculate_lengths:bool):
        """
        Create missing centroids for new zones based on the provided zones and Corine raster file.
        """
        method = self._normalize_centroid_method(method)
        project = pyproj.Transformer.from_crs("EPSG:3067", "EPSG:3879", always_xy=True).transform        
        # Find all zones where count(old_sij_id) > 1
        zones_to_reposition = zones[zones.duplicated(subset=[old_sij_id], keep=False)][sij_id].to_list()
        args = []
        new_zone_attributes = []
        
        # Fill lists of arguments
        for zone_id in zones_to_reposition:
            zone = zones.loc[zones[sij_id] == zone_id]
            # Use ui attributes from the corresponding old zone
            ui1 = self.nodes[zones.loc[zones[sij_id] == zone_id, old_sij_id].values[0]].data1, 
            ui2 = self.nodes[zones.loc[zones[sij_id] == zone_id, old_sij_id].values[0]].data2, 
            ui3 = self.nodes[zones.loc[zones[sij_id] == zone_id, old_sij_id].values[0]].data3
            label = self.nodes[zones.loc[zones[sij_id] == zone_id, old_sij_id].values[0]].label
            args.append((method, zone_id, zone, corine_raster_file))
            new_zone_attributes.append((ui1, ui2, ui3, label))

        results = []
        with concurrent.futures.ProcessPoolExecutor(max_workers=n_workers) as executor:
            for zone_id, center_3067 in tqdm(executor.map(self._centroid_reposition_worker, args), total=len(args), desc="Adding new centroids for split zones"):
                if center_3067 is not None:
                    center_3879 = shapely_transform(project, center_3067)
                    results.append((zone_id, center_3879))
                else:
                    print(f"Could not compute new centroid for zone {zone_id}.")
        for (zone_id, center_3879), (ui1, ui2, ui3, label) in zip(results, new_zone_attributes):
            if zone_id not in self.nodes:
                try:
                    new_centroid = Node(node_id=zone_id, geometry=center_3879, ui1=ui1, ui2=ui2, ui3=ui3, label=label, is_centroid=1)
                    self.nodes[zone_id] = new_centroid
                except Exception as e:
                    print(f"Error creating centroid for zone {zone_id}: {e} \n Geometry: {center_3879}, ui1: {ui1}, ui2: {ui2}, ui3: {ui3}, label: {label},")
            else:
                self.nodes[zone_id].geometry = center_3879
        self._apply_centroid_results(results, recalculate_lengths=recalculate_lengths)
    

    @staticmethod
    def _centroid_reposition_worker(args):
        method, centroid_id, zone, corine_raster_file = args
        normalized_method = EmmeNetwork._normalize_centroid_method(method)
        new_center = EmmeNetwork._compute_center_of_gravity(zone, normalized_method, corine_raster_file)
        return centroid_id, new_center
    
    @staticmethod
    def _compute_center_of_gravity(zone, method, corine_raster_file):
        # Compute the center of gravity of a polygon based on the corine raster
        # Weights for each Corine land cover class. Others are set to 0.
        method = EmmeNetwork._normalize_centroid_method(method)
        import rasterio
        from rasterio import mask, transform
        corine_weights = {
            1: 2,
            2: 1,
            3: 1.5,
            4: 1.5,
            5: 0.1,
            6: 1,
            7: 1,
            8: 0.2,
            9: 0.5,
            10: 0.1,
            11: 0.8,
            12: 0,
            13: 0.5,
            14: 0.5,
            15: 0.2,
            16: 0.2,
        }

        # Check if the zone is empty
        if zone.is_empty.all():
            return None

        if method == "corine" and corine_raster_file is None:
            raise ValueError("Corine raster file must be provided for the 'corine' method.")
        elif method in {"ryhti", "ryhti-weighted", "ryhti-median"}:
            ryhti_data = get_ryhti(geometry=zone, visualize=False, output_crs="EPSG:3067")
            if ryhti_data is None or ryhti_data.empty:
                return zone.centroid
            # Fill missing floor_area values with gross_floor_area
            ryhti_data['floor_area'] = ryhti_data['floor_area'].replace(0, np.nan)
            ryhti_data['floor_area'] = ryhti_data['floor_area'].fillna(ryhti_data['gross_floor_area'])

            if method in {"ryhti-weighted", "ryhti"}:
                # Weighted center of gravity
                total_weight = ryhti_data['floor_area'].sum()
                if total_weight > 0:
                    xc = (ryhti_data['geometry'].x * ryhti_data['floor_area']).sum() / total_weight
                    yc = (ryhti_data['geometry'].y * ryhti_data['floor_area']).sum() / total_weight
                else:
                    xc = zone.centroid.x
                    yc = zone.centroid.y
            elif method == "ryhti-median":
                # Median-based center of gravity, non-weighted
                xc = ryhti_data['geometry'].x.median()
                yc = ryhti_data['geometry'].y.median()

            return Point(xc, yc)
        else:
            # Read corine raster file with rasterio
            polygon = zone.geometry.values[0]
            with rasterio.open(corine_raster_file) as corine_raster:
                out_image, out_transform = mask.mask(corine_raster, [polygon], crop=True)
                data = out_image[0]  # Assuming the first band contains the Corine land cover data
                rows, cols = np.where(np.isin(data, list(corine_weights.keys())))

                if len(rows) == 0:
                    # Return zone geometric center if no relevant pixels are found
                    return polygon.centroid

                xs, ys, ws = [], [], []

                for row, col in zip(rows, cols):
                    val = data[row, col]
                    weight = corine_weights.get(val, 0)
                    if weight == 0:
                        continue
                    x, y = transform.xy(out_transform, row, col, offset='center')
                    xs.append(x)
                    ys.append(y)
                    ws.append(weight)

                ws = np.array(ws)
                xs = np.array(xs)
                ys = np.array(ys)

                if ws.sum() == 0:
                    return polygon.centroid

                xc = (xs * ws).sum() / ws.sum()
                yc = (ys * ws).sum() / ws.sum()

                return Point(xc, yc)
        
    def add_lam_data(self, data_type='all', zones=None):
        from .lam_data import LamData
        lam_data = LamData()
        fintraffic_lam = lam_data.fintraffic_lam_to_network(self, zones=zones)
        hel_lam = lam_data.hel_lam_to_network(fintraffic_lam)
        bike_lam = lam_data.bike_lam_to_network(hel_lam)
        self.update(EmmeNetwork(bike_lam))


    # Export functions
    def export(self, output_folder):
        self.export_base_network(output_folder)
        self.export_extra_links(output_folder)
        self.export_extra_nodes(output_folder)
        self.export_netfield_links(output_folder)

    def export_geopackage(self, filename):
        self.to_file(filename, driver='GPKG')

    def export_base_network(self, output_folder, project_name='default_project', scen_number='1', scen_name='default_scenario', export_datetime=None):
        os.makedirs(output_folder, exist_ok=True)  # Ensure the output folder exists
        current_date = export_datetime if export_datetime else datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        links = self.links_to_geodataframe()
        links['c'] = 'a'
        links = links[['c', 'From', 'To', 'Length', 'Modes', 'Typ', 'Lan', 'VDF', 'Data1', 'Data2', 'Data3']]
        
        nodes = self.nodes_to_geodataframe()
        nodes['X-coord'] = nodes['geometry'].x.apply(self.float_to_string)
        nodes['Y-coord'] = nodes['geometry'].y.apply(self.float_to_string)
        nodes['Data1'] = nodes['Data1'].apply(self.format_float)
        nodes['Data2'] = nodes['Data2'].apply(self.format_float)
        nodes['Data3'] = nodes['Data3'].apply(self.format_float)

        # Drop 'geometry' column and create 'c' column based on 'is_centroid'
        nodes = nodes.drop(columns=['geometry'])
        nodes['c'] = nodes['is_centroid'].map({1: 'a*', 0: 'a'})
        nodes = nodes.sort_values(by='Node', ascending=True)
        links = links.sort_values(by='From', ascending=True)

        # Reorder the columns
        nodes = nodes[['c', 'Node', 'X-coord', 'Y-coord', 'Data1', 'Data2', 'Data3', 'Label']]
        links['Length'] = links['Length'].apply(self.format_float)
        links['Typ'] = links['Typ'].apply(self.format_float)
        links['Lan'] = links['Lan'].apply(self.format_float)
        links['VDF'] = links['VDF'].apply(self.format_float)
        links['Data1'] = links['Data1'].apply(self.format_float)
        links['Data2'] = links['Data2'].apply(self.format_float)
        links['Data3'] = links['Data3'].apply(self.format_float)

        output_path = Path(output_folder) / f"base_network_{scen_number}.txt"
        with open(output_path, 'w') as f:
            f.write(f"c Modeller - Base Network Transaction\nc Date: {current_date}\nc Project: {project_name}\nc Scenario {scen_number}: {scen_name}\nt nodes\n")
            self._to_fwf(nodes, f)
            f.write("\nt links\n")
            self._to_fwf(links, f)

    def export_extra_links(self, output_folder, scen_number=1, include_model_results=True):
        os.makedirs(output_folder, exist_ok=True)  # Ensure the output folder exists
        links = self.links_to_geodataframe()
        model_has_run = "@car_work_vrk" in links.columns
        helmet_5 = "@kaltevuus" in links.columns
        print(links.head())
        # Allow user to remove model_results from extra_links
        if not include_model_results:
            to_be_printed = links[['From','To','@hinta_aht','@hinta_pt','@hinta_iht','@pyoratieluokka','@kaltevuus']].copy()
            to_be_printed = to_be_printed.rename(columns={'From':'inode', 'To':'jnode'})
        else:
            # Select all columns starting with "@" plus "From" and "To", excluding those ending in '_from' or '_to'
            to_be_printed = links[links.columns[links.columns.str.startswith('@') & ~links.columns.str.endswith(('_from', '_to')) | links.columns.isin(['From', 'To'])]].copy()
            to_be_printed = to_be_printed.rename(columns={'From': 'inode', 'To': 'jnode'})
        
        to_be_printed = to_be_printed.sort_values(by=['inode', 'jnode'], ascending=True)
        to_be_printed = to_be_printed[to_be_printed['jnode']>0]

        # Apply formatting functions
        to_be_printed['inode'] = to_be_printed['inode'].apply(self.float_to_string)
        to_be_printed['jnode'] = to_be_printed['jnode'].apply(self.float_to_string)
        for col in to_be_printed.columns:
            if col not in ['inode', 'jnode']:
                to_be_printed[col] = to_be_printed[col].apply(self.format_float)

        # Prepare export by creating the extra_attribute definitions read by EMME
        definition_string = "t extra_attributes\n"
        for column_name in to_be_printed.columns:
            if column_name in ['inode', 'jnode']:
                continue
            elif column_name in ['@hinta_aht','@hinta_pt','@hinta_iht']:
                definition_string = definition_string + f"{column_name} LINK 0.0 ''\n"
            else:
                # Defining the attribute hints
                times_of_day = ['_aht','_vrk','_pt','_iht']
                for time in times_of_day:
                    if time in column_name:
                        if any(sub in column_name for sub in ['aux_transit','cost','time']):
                            column_name_stripped = column_name.replace(time, "")
                            break
                        else:
                            column_name_stripped = column_name.replace(time, " volume")
                            break
                else:
                    # If no changes, don't change anything
                    column_name_stripped = column_name
                definition_string = definition_string + f"{column_name} LINK 0.0 '{column_name_stripped.lstrip('@')}'\n"
        definition_string = definition_string + "end extra_attributes\n"

        output_path = Path(output_folder) / f"extra_links_{scen_number}.txt"
        with open(output_path, 'w') as f:
            f.write(definition_string)
            self._to_fwf(to_be_printed, f)

    def export_extra_nodes(self, output_folder, scen_number=1, include_model_results=True):
        os.makedirs(output_folder, exist_ok=True)  # Ensure the output folder exists
        # Select the 'Node' column and all columns containing '@'
        nodes = self.nodes_to_geodataframe()
        if not include_model_results:
            to_be_printed = nodes[['Node', '@korkeus', '@hsl']]
            to_be_printed = to_be_printed.rename(columns={'Node': 'inode'})
        else:
            to_be_printed = nodes[['Node'] + [col for col in nodes.columns if '@' in col]]
            to_be_printed = to_be_printed.rename(columns={'Node': 'inode'})

        # Prepare export by creating the extra_attribute definitions read by EMME
        definition_string = "t extra_attributes\n"
        for column_name in to_be_printed.columns:
            if column_name == 'inode':
                continue
            if column_name == '@hsl':
                definition_string += f"{column_name} NODE 0.0 'Hsl alue'\n"
            elif 'transit_won' in column_name:
                definition_string += f"{column_name} NODE 0.0 'transit_work {self._get_transit_description(column_name)}'\n"
            elif 'transit_len' in column_name:
                definition_string += f"{column_name} NODE 0.0 'transit_leisure {self._get_transit_description(column_name)}'\n"
            else:
                definition_string += f"{column_name} NODE 0.0 ''\n"
        definition_string += "end extra_attributes\n"
        to_be_printed = to_be_printed.sort_values(by='inode', ascending=True)
        formatted_df = to_be_printed.map(lambda x: f'{x:g}' if isinstance(x, (int, float)) else x)

        output_path = Path(output_folder) / f"extra_nodes_{scen_number}.txt"
        with open(output_path, 'w') as f:
            f.write(definition_string)
            formatted_df.to_string(f, index=None)

    @staticmethod
    def _get_transit_description(column_name):
        description_string = ''
        if 'boa' in column_name:
            description_string += 'total_boardings'
        elif 'trb' in column_name:
            description_string += 'transfer_boardings'
        if 'vrk' in column_name:
            description_string += ' vrk'
        elif 'aht' in column_name:
            description_string += ' aht'
        elif 'pt' in column_name:
            description_string += ' pt'
        elif 'iht' in column_name: 
            description_string += ' iht'
        return description_string

    def export_netfield_links(self, output_folder, scen_number=1):  # Does not work
        os.makedirs(output_folder, exist_ok=True)  # Ensure the output folder exists
        to_be_printed = self.links_to_geodataframe()
        netfield_columns = [col for col in to_be_printed.columns if '#' in col and '_to' not in col and '_from' not in col]
        if not netfield_columns:
            return None
        
        to_be_printed = to_be_printed.loc[self['To']>0, ['From', 'To'] + netfield_columns]
        to_be_printed = to_be_printed.rename(columns={'From': 'inode', 'To': 'jnode'})
        to_be_printed = to_be_printed.sort_values(by=['inode', 'jnode'], ascending=True)
        formatted_df = to_be_printed.map(lambda x: f'{x:g}' if isinstance(x, (int, float)) else x)
        # Prepare export by creating the extra_attribute definitions read by EMME
        definition_string = "t network_fields\n"
        for column_name in to_be_printed.columns:
            if column_name in ['inode', 'jnode']:
                continue
            definition_string += f"{column_name} LINK STRING '{column_name.lstrip('#')}'\n"
            formatted_df[column_name] = formatted_df[column_name].apply(lambda x: f"'{x}'" if pd.notnull(x) else "''")
        definition_string += "end network_fields\n"

        output_path = Path(output_folder) / f"netfield_links_{scen_number}.txt"
        with open(output_path, 'w') as f:
            f.write(definition_string)
            formatted_df.to_string(f, index=None)
    
    def _to_fwf(self, df, file):
        content = tabulate(df.values.tolist(), list(df.columns), tablefmt="plain", disable_numparse=True)
        # Adjust formatting to match the original file
        # content = content.replace("  ", " ").replace(" \n", "\n")
        file.write(content)
    
    def _deepcopy(self):
        new_nodes = {}
        for node_id, node in self.nodes.items():
            new_nodes[node_id] = Node(
                node_id=node.id,
                geometry=node.geometry,
                ui1=node.data1,
                ui2=node.data2,
                ui3=node.data3,
                label=node.label,
                is_centroid=node.is_centroid,
                extra_attrs=node.extra_attrs.copy()
            )

        new_links = {}
        for link_id, link in self.links.items():
            new_links[link_id] = Link(
                from_node=new_nodes[link.i_node.id],
                to_node=new_nodes[link.j_node.id],
                length=link.length,
                modes=link.modes,
                type=link.type,
                lanes=link.num_lanes,
                vdf=link.volume_delay_func,
                ul1=link.data1,
                ul2=link.data2,
                ul3=link.data3,
                extra_attrs=link.extra_attrs.copy()
            )

        return EmmeNetwork(new_nodes, new_links)

    @staticmethod
    def float_to_string(value):
        if value % 1 == 0:
            return str(int(value))
        else:
            return str(value)
        

    @staticmethod
    def format_float(value):
        if type(value) == int:
            return str(int(value))
        else:
            return f"{value:.6f}".rstrip('0').rstrip('.')
