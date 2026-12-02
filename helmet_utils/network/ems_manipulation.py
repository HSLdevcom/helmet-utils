"""Utilities for reading Emme transaction files and extracting changes."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any


class EMSManipulation:
	"""Read an Emme ``.ems`` command-history file and extract changes."""

	def __init__(self, ems_file: str | Path) -> None:
		self.ems_file = Path(ems_file)

	def commands(self) -> list[dict[str, Any]]:
		"""Return the commands recorded in the EMS file, in file order."""
		with self.ems_file.open(encoding="utf-8") as ems:
			document: dict[str, Any] = json.load(ems)
		return document.get("command_history", [])

	def elevation_retrieval(
		self,
		output_file: str | Path | None = None,
		elevation_fixes: str | Path | None = None,
	) -> Path:
		"""Append ``@korkeus`` changes from the EMS file to a fixes CSV.

		``set_attribute`` commands are included even when the value is zero,
		because they represent an explicit change. New and split nodes are
		included when their creation-time elevation is nonzero.
		"""
		source_file = (
			Path(elevation_fixes)
			if elevation_fixes is not None
			else Path(__file__).resolve().parent.parent / "data" / "elevation_fixes.csv"
		)
		destination = (
			Path(output_file)
			if output_file is not None
			else self.ems_file.with_name(f"{self.ems_file.stem}_elevation_fixes.csv")
		)

		changes = self._elevation_changes(self.commands())
		destination.parent.mkdir(parents=True, exist_ok=True)

		with source_file.open(newline="", encoding="utf-8-sig") as source:
			reader = csv.DictReader(source)
			if reader.fieldnames is None or "node" not in reader.fieldnames or "elevation" not in reader.fieldnames:
				raise ValueError(f"Elevation fixes file must contain node,elevation columns: {source_file}")

			fieldnames = reader.fieldnames
			with destination.open("w", newline="", encoding="utf-8") as output:
				writer = csv.DictWriter(output, fieldnames=fieldnames)
				writer.writeheader()
				writer.writerows(reader)
				for node_id, elevation in changes:
					writer.writerow(
						{
							field: (node_id if field == "node" else elevation if field == "elevation" else "")
							for field in fieldnames
						}
					)

		return destination

	@staticmethod
	def _elevation_changes(commands: list[dict[str, Any]]) -> list[tuple[str, float]]:
		changes: list[tuple[str, float]] = []
		for command in commands:
			command_name = command.get("command")
			parameters = command.get("parameters", {})

			if command_name == "set_attribute":
				if (
					parameters.get("element_type") == "NODE"
					and parameters.get("attribute_name") == "@korkeus"
				):
					value = EMSManipulation._number(parameters.get("value"))
					for node_id in parameters.get("element_ids", []):
						changes.append((str(node_id), value))
				continue

			if command_name == "create_node":
				node_id = parameters.get("node_id")
				value = EMSManipulation._number(parameters.get("attributes", {}).get("@korkeus", 0))
				if node_id is not None and value != 0:
					changes.append((str(node_id), value))
				continue

			if command_name == "split_links_at_location":
				value = EMSManipulation._number(parameters.get("node_attributes", {}).get("@korkeus", 0))
				node_id = parameters.get("new_node_id")
				if node_id is not None and value != 0:
					changes.append((str(node_id), value))

		return changes

	@staticmethod
	def _number(value: Any) -> float:
		try:
			return float(value)
		except (TypeError, ValueError) as error:
			raise ValueError(f"Invalid @korkeus value: {value!r}") from error


def elevation_retrieval(
	ems_file: str | Path,
	output_file: str | Path | None = None,
	elevation_fixes: str | Path | None = None,
) -> Path:
	"""Convenience wrapper around :meth:`EMSManipulation.elevation_retrieval`."""
	return EMSManipulation(ems_file).elevation_retrieval(output_file, elevation_fixes)


EmsManipulation = EMSManipulation
