"""The outline of the 50 states and DC, read from the committed GeoJSON file."""

import json
from pathlib import Path

from planner.domain.boundary import Boundary


class BoundaryFileError(Exception):
    """The boundary file is missing or is not the expected GeoJSON feature."""


def load_boundary(path: Path) -> Boundary:
    try:
        with path.open(encoding="utf-8") as handle:
            feature = json.load(handle)
        geometry = feature["geometry"]
        tolerance = float(feature["properties"]["edge_tolerance_degrees"])
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise BoundaryFileError(f"{path} is not a readable boundary feature: {error!r}") from error
    if geometry.get("type") != "MultiPolygon":
        raise BoundaryFileError(f"{path} must hold a MultiPolygon geometry.")
    return Boundary(geometry["coordinates"], edge_tolerance=tolerance)
