#!/usr/bin/env python3
"""Export Gerber RS-274X du stencil en millimètres."""
from __future__ import annotations

from pathlib import Path
from typing import Iterable, List, Sequence

from shapely.geometry import Polygon


def _coord(value: float) -> str:
    scaled = round(value * 1_000_000)
    sign = "-" if scaled < 0 else ""
    return sign + str(abs(scaled)).rjust(10, "0")


def _operation(x: float, y: float, d_code: str) -> str:
    return f"X{_coord(x)}Y{_coord(y)}{d_code}*"


def _region(lines: List[str], coordinates: Iterable[tuple[float, float]]) -> None:
    points = list(coordinates)
    if len(points) < 3:
        return
    if points[0] != points[-1]:
        points.append(points[0])
    lines.append("G36*")
    lines.append(_operation(points[0][0], points[0][1], "D02"))
    lines.extend(_operation(x, y, "D01") for x, y in points[1:])
    lines.append("G37*")


def export_stencil_gerber(
    polygons: Sequence[Polygon],
    *,
    outline_index: int | None = 0,
    circle_indices: Sequence[int] = (),
    comment: str = "ecStencil Gerber export",
    side: str = "Top",
) -> str:
    """Produit l'image Gerber équivalente au DXF de découpe.

    Le contour est un trait de 0,1 mm, les ouvertures sont des régions sombres
    et les indices circulaires sont émis comme flashes D03 natifs.
    """
    circles = set(circle_indices)
    lines = [
        f"G04 {comment.replace('*', ' ')}*",
        "%FSLAX46Y46*%",
        "%MOMM*%",
        f"%TF.FileFunction,Paste,{'Bottom' if side.lower() == 'bottom' else 'Top'}*%",
        "%LPD*%",
        "%ADD10C,0.100000*%",
        "%ADD11C,5.000000*%",
        "G01*",
    ]

    if outline_index is not None and 0 <= outline_index < len(polygons):
        coords = list(polygons[outline_index].exterior.coords)
        if coords:
            lines.append("D10*")
            lines.append(_operation(coords[0][0], coords[0][1], "D02"))
            lines.extend(_operation(x, y, "D01") for x, y in coords[1:])

    for index, polygon in enumerate(polygons):
        if (outline_index is not None and index == outline_index) or index in circles:
            continue
        _region(lines, polygon.exterior.coords)
        for interior in polygon.interiors:
            lines.append("%LPC*%")
            _region(lines, interior.coords)
            lines.append("%LPD*%")

    if circles:
        lines.append("D11*")
        for index in sorted(circles):
            center = polygons[index].centroid
            lines.append(_operation(center.x, center.y, "D03"))

    lines.append("M02*")
    return "\n".join(lines) + "\n"


def write_stencil_gerber(
    path: str,
    polygons: Sequence[Polygon],
    *,
    outline_index: int | None = 0,
    circle_indices: Sequence[int] = (),
    comment: str = "ecStencil Gerber export",
    side: str = "Top",
) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        export_stencil_gerber(
            polygons,
            outline_index=outline_index,
            circle_indices=circle_indices,
            comment=comment,
            side=side,
        ),
        encoding="ascii",
        errors="ignore",
    )
