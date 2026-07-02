#!/usr/bin/env python3
"""Export DXF. Aucune dependance web ni XML."""
from __future__ import annotations

from typing import List
from shapely.geometry import Polygon


def dxf_escape(s: str) -> str:
    return s.replace("\n", " ")[:200]


def export_dxf(polygons: List[Polygon], comment: str = "Gerber paste offset export") -> str:
    lines = [
        "0", "SECTION", "2", "HEADER",
        "9", "$INSUNITS", "70", "4",
        "0", "ENDSEC",
        "0", "SECTION", "2", "TABLES",
        "0", "TABLE", "2", "LAYER", "70", "1",
        "0", "LAYER", "2", "CUT", "70", "0", "62", "7", "6", "CONTINUOUS",
        "0", "ENDTAB",
        "0", "ENDSEC",
        "0", "SECTION", "2", "ENTITIES",
        "999", dxf_escape(comment),
    ]
    for poly in polygons:
        rings = [poly.exterior, *poly.interiors]
        for ring in rings:
            coords = list(ring.coords)
            if len(coords) < 4:
                continue
            lines += ["0", "POLYLINE", "8", "CUT", "66", "1", "70", "1"]
            for x, y in coords[:-1]:
                lines += ["0", "VERTEX", "8", "CUT", "10", f"{x:.6f}", "20", f"{y:.6f}", "30", "0.0"]
            lines += ["0", "SEQEND"]
    lines += ["0", "ENDSEC", "0", "EOF"]
    return "\n".join(lines) + "\n"


def write_dxf(path: str, polygons: List[Polygon], comment: str = "Gerber paste offset export") -> None:
    with open(path, "w", encoding="ascii", errors="ignore") as f:
        f.write(export_dxf(polygons, comment))
