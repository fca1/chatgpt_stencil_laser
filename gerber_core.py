#!/usr/bin/env python3
"""Noyau metier Gerber: parsing, offset, validation, SVG.

Aucune dependance web ici. Ce module peut etre utilise par l'IHM web,
par les tests, ou par une execution batch pilotee par XML.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

try:
    from shapely.affinity import rotate
    from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box
    from shapely.ops import unary_union
except Exception as exc:  # pragma: no cover
    raise SystemExit("Installer shapely : pip install shapely") from exc

Point2D = Tuple[float, float]

ECSTENCIL_PCB_WIDTH_RANGE = (50.0, 350.0)
ECSTENCIL_PCB_HEIGHT_RANGE = (50.0, 250.0)
ECSTENCIL_PCB_HOLE_DIAMETER_RANGE_MM = (3.0, 3.1)
ECSTENCIL_STENCIL_HOLE_DIAMETER_MM = 5.0
ECSTENCIL_PCB_HOLE_X_RANGE_MM = (2.5, 10.0)
ECSTENCIL_STENCIL_HOLE_X_OFFSET_MM = 30.0
ECSTENCIL_LEFT_MARGIN_MM = 49.0
ECSTENCIL_RIGHT_MARGIN_MM = 48.5
ECSTENCIL_VERTICAL_MARGIN_MM = 20.0
ECSTENCIL_POSITION_TOLERANCE_MM = 0.5


@dataclass
class Aperture:
    code: str
    kind: str
    params: List[float]


@dataclass
class ParsedGerber:
    polygons: List[Polygon]
    apertures: Dict[str, Aperture]
    units: str
    warnings: List[str] = field(default_factory=list)
    circular_flashes: List[Tuple[float, float, float]] = field(default_factory=list)
    draw_segments: List[Tuple[Point2D, Point2D]] = field(default_factory=list)


class GerberParseError(ValueError):
    pass


class EcStencilCompatibilityError(ValueError):
    """Le PCB ne respecte pas une ou plusieurs contraintes ecStencil."""


class GerberParser:
    def __init__(self) -> None:
        self.units = "mm"
        self.int_digits = 2
        self.dec_digits = 5
        self.zero_omit = "L"
        self.absolute = True
        self.apertures: Dict[str, Aperture] = {}
        self.current_aperture: Optional[str] = None
        self.x = 0.0
        self.y = 0.0
        self.warnings: List[str] = []
        self.polygons: List[Polygon] = []
        self.circular_flashes: List[Tuple[float, float, float]] = []
        self.draw_segments: List[Tuple[Point2D, Point2D]] = []
        self.in_region = False
        self.region_points: List[Point2D] = []

    def parse(self, text: str) -> ParsedGerber:
        clean = []
        for raw_line in text.replace("\r", "\n").split("\n"):
            line = raw_line.strip()
            if not line:
                continue
            if line.startswith("G04"):
                continue
            clean.append(line)
        stream = "".join(clean)
        commands = [c.strip() for c in stream.split("*") if c.strip()]
        for command in commands:
            self._handle_command(command)
        valid_polys = [p for p in self.polygons if not p.is_empty and p.area > 0]
        return ParsedGerber(
            valid_polys,
            self.apertures,
            self.units,
            self.warnings,
            self.circular_flashes,
            self.draw_segments,
        )

    def _handle_command(self, cmd: str) -> None:
        # Les blocs etendus RS-274X sont encadres par %, mais le split sur *
        # peut produire des commandes comme "%D10" juste apres un bloc %...*%.
        # On ne doit donc traiter comme extension que les vrais prefixes etendus.
        if cmd.startswith("%"):
            stripped = cmd.strip("%")
            if stripped.startswith(("MO", "FS", "AD", "LP", "AM", "IN", "IP", "TF")):
                self._handle_extended(stripped)
                return
            cmd = stripped
        if cmd in ("M02", "M00"):
            return
        if cmd.startswith("G70"):
            self.units = "inch"
            return
        if cmd.startswith("G71"):
            self.units = "mm"
            return
        if cmd.startswith("G90"):
            self.absolute = True
            return
        if cmd.startswith("G91"):
            self.absolute = False
            self.warnings.append("Coordonnees incrementales detectees : support partiel.")
            return
        if cmd == "G36":
            self.in_region = True
            self.region_points = []
            return
        if cmd == "G37":
            self._finish_region()
            self.in_region = False
            return
        m = re.fullmatch(r"D(\d+)", cmd)
        if m and int(m.group(1)) >= 10:
            self.current_aperture = m.group(1)
            return
        self._handle_operation(cmd)

    def _handle_extended(self, cmd: str) -> None:
        if cmd.startswith("MOMM"):
            self.units = "mm"
            return
        if cmd.startswith("MOIN"):
            self.units = "inch"
            return
        if cmd.startswith("FS"):
            m = re.search(r"FS([LT])A?X(\d)(\d)Y(\d)(\d)", cmd)
            if m:
                self.zero_omit = m.group(1)
                self.int_digits = int(m.group(2))
                self.dec_digits = int(m.group(3))
            else:
                self.warnings.append(f"Format FS non reconnu : {cmd}")
            return
        if cmd.startswith("ADD"):
            m = re.match(r"ADD(\d+)([A-Z]+),?(.+)?", cmd)
            if not m:
                self.warnings.append(f"Aperture non reconnue : {cmd}")
                return
            code, kind, param_text = m.group(1), m.group(2), m.group(3) or ""
            params: List[float] = []
            if param_text:
                for part in re.split(r"[Xx]", param_text):
                    part = part.strip()
                    if not part:
                        continue
                    try:
                        params.append(float(part))
                    except ValueError:
                        self.warnings.append(f"Parametre aperture ignore : {part}")
            self.apertures[code] = Aperture(code, kind, params)
            return
        if cmd.startswith("LP"):
            if "LPC" in cmd:
                self.warnings.append("Polarite clear LPC detectee : non geree comme soustraction.")
            return
        if cmd.startswith("AM"):
            self.warnings.append("Aperture macro AM detectee : support limite, verifier le DXF.")
            return
        if cmd.startswith("TF"):
            return

    def _handle_operation(self, cmd: str) -> None:
        m_ap = re.search(r"D(\d+)$", cmd)
        dcode = str(int(m_ap.group(1))) if m_ap else None
        if dcode and int(dcode) >= 10 and not re.search(r"[XYIJ]", cmd):
            self.current_aperture = dcode
            return
        if "G54" in cmd and dcode and int(dcode) >= 10:
            self.current_aperture = dcode
            return
        x_new = self.x
        y_new = self.y
        mx = re.search(r"X([+-]?\d+)", cmd)
        my = re.search(r"Y([+-]?\d+)", cmd)
        if mx:
            x_new = self._coord(mx.group(1), self.x)
        if my:
            y_new = self._coord(my.group(1), self.y)
        if dcode is None:
            md = re.search(r"D0([123])", cmd)
            dcode = md.group(1) if md else None
        if dcode == "3":
            self._flash(x_new, y_new)
        elif dcode == "1":
            self._draw(self.x, self.y, x_new, y_new)
        elif dcode == "2" or dcode is None:
            if self.in_region and dcode == "2":
                self._finish_region()
                self.region_points = [(x_new, y_new)]
        else:
            self.warnings.append(f"D-code non gere : {cmd}")
        self.x, self.y = x_new, y_new

    def _coord(self, token: str, current: float) -> float:
        sign = -1 if token.startswith("-") else 1
        raw = token.lstrip("+-")
        if "." in raw:
            val = float(raw)
        else:
            total = self.int_digits + self.dec_digits
            if self.zero_omit == "L":
                raw = raw.rjust(total, "0")
            else:
                raw = raw.ljust(total, "0")
            val = int(raw) / (10 ** self.dec_digits)
        if self.units == "inch":
            val *= 25.4
        return sign * val if self.absolute else current + sign * val

    def _flash(self, x: float, y: float) -> None:
        if not self.current_aperture or self.current_aperture not in self.apertures:
            self.warnings.append(f"Flash sans aperture connue a X{x:.3f} Y{y:.3f}")
            return
        aperture = self.apertures[self.current_aperture]
        if aperture.kind.upper() == "C" and aperture.params:
            self.circular_flashes.append((x, y, aperture.params[0]))
        poly = aperture_to_polygon(aperture, x, y)
        if poly is not None and not poly.is_empty:
            self.polygons.append(poly)
        else:
            self.warnings.append(f"Aperture non convertie : D{aperture.code} {aperture.kind} {aperture.params}")

    def _draw(self, x1: float, y1: float, x2: float, y2: float) -> None:
        if self.in_region:
            if not self.region_points:
                self.region_points.append((x1, y1))
            self.region_points.append((x2, y2))
            return
        if not self.current_aperture or self.current_aperture not in self.apertures:
            self.warnings.append("Trace D01 sans aperture connue.")
            return
        ap = self.apertures[self.current_aperture]
        if ap.kind != "C" or not ap.params:
            self.warnings.append("Trace D01 avec aperture non circulaire : support limite.")
            return
        width = ap.params[0]
        self.draw_segments.append(((x1, y1), (x2, y2)))
        line = LineString([(x1, y1), (x2, y2)])
        self.polygons.append(line.buffer(width / 2.0, quad_segs=24, cap_style=1, join_style=1))

    def _finish_region(self) -> None:
        if len(self.region_points) >= 3:
            polygon = Polygon(self.region_points)
            if not polygon.is_empty and polygon.area > 0:
                self.polygons.extend(explode_polygons(polygon.buffer(0) if not polygon.is_valid else polygon))
        self.region_points = []


def aperture_to_polygon(ap: Aperture, x: float, y: float) -> Optional[Polygon]:
    kind = ap.kind.upper()
    p = ap.params
    if kind == "C" and len(p) >= 1:
        return Point(x, y).buffer(p[0] / 2.0, quad_segs=48)
    if kind == "R" and len(p) >= 2:
        return box(x - p[0] / 2.0, y - p[1] / 2.0, x + p[0] / 2.0, y + p[1] / 2.0)
    if kind == "O" and len(p) >= 2:
        w, h = p[0], p[1]
        if w >= h:
            r = h / 2.0
            rect = box(x - (w - h) / 2.0, y - r, x + (w - h) / 2.0, y + r)
            c1 = Point(x - (w - h) / 2.0, y).buffer(r, quad_segs=32)
            c2 = Point(x + (w - h) / 2.0, y).buffer(r, quad_segs=32)
        else:
            r = w / 2.0
            rect = box(x - r, y - (h - w) / 2.0, x + r, y + (h - w) / 2.0)
            c1 = Point(x, y - (h - w) / 2.0).buffer(r, quad_segs=32)
            c2 = Point(x, y + (h - w) / 2.0).buffer(r, quad_segs=32)
        return unary_union([rect, c1, c2])
    if kind == "P" and len(p) >= 2:
        diameter = p[0]
        n = max(3, int(p[1]))
        angle0 = math.radians(p[2] if len(p) >= 3 else 0)
        pts = []
        for i in range(n):
            a = angle0 + 2 * math.pi * i / n
            pts.append((x + math.cos(a) * diameter / 2.0, y + math.sin(a) * diameter / 2.0))
        return Polygon(pts)
    return None


def parse_gerber(text: str) -> ParsedGerber:
    return GerberParser().parse(text)


def apply_offset(polygons: List[Polygon], offset_mm: float) -> List[Polygon]:
    if not polygons:
        return []
    geom = unary_union(polygons)
    if offset_mm:
        geom = geom.buffer(offset_mm, quad_segs=48, join_style=2)
    return explode_polygons(geom)


def explode_polygons(geom) -> List[Polygon]:
    if geom.is_empty:
        return []
    if isinstance(geom, Polygon):
        return [geom]
    if isinstance(geom, MultiPolygon):
        return [g for g in geom.geoms if not g.is_empty and g.area > 0]
    out: List[Polygon] = []
    for g in getattr(geom, "geoms", []):
        out.extend(explode_polygons(g))
    return out


def validation_report(polygons: List[Polygon]) -> Dict[str, object]:
    invalid = []
    not_closed = []
    for i, p in enumerate(polygons, start=1):
        if not p.is_valid or p.area <= 0:
            invalid.append(i)
        coords = list(p.exterior.coords)
        if not coords or coords[0] != coords[-1]:
            not_closed.append(i)
    min_area = min((p.area for p in polygons), default=0)
    return {
        "count": len(polygons),
        "invalid": invalid,
        "not_closed": not_closed,
        "all_closed": not invalid and not not_closed,
        "min_area_mm2": round(min_area, 6),
        "total_area_mm2": round(sum(p.area for p in polygons), 6),
    }


def make_svg(polygons: List[Polygon], width_px: int = 900, height_px: int = 650) -> str:
    if not polygons:
        return '<svg width="900" height="200"><text x="20" y="40">Aucune ouverture trouvee</text></svg>'
    minx, miny, maxx, maxy = unary_union(polygons).bounds
    pad = max(maxx - minx, maxy - miny) * 0.05 + 1e-6
    minx -= pad
    miny -= pad
    maxx += pad
    maxy += pad
    sx = width_px / (maxx - minx)
    sy = height_px / (maxy - miny)
    s = min(sx, sy)

    def tr(pt: Point2D) -> Point2D:
        x, y = pt
        return ((x - minx) * s + 10, height_px - ((y - miny) * s + 10))

    paths = []
    for p in polygons:
        rings = [p.exterior, *p.interiors]
        d_parts = []
        for ring in rings:
            coords = [tr(c) for c in ring.coords]
            if not coords:
                continue
            d = f"M {coords[0][0]:.3f},{coords[0][1]:.3f} " + " ".join(
                f"L {x:.3f},{y:.3f}" for x, y in coords[1:]
            ) + " Z"
            d_parts.append(d)
        paths.append(
            f'<path d="{" ".join(d_parts)}" fill="rgba(80,120,255,0.30)" stroke="black" stroke-width="1" fill-rule="evenodd"/>'
        )
    return f'<svg viewBox="0 0 {width_px+20} {height_px+20}" width="100%" height="650" xmlns="http://www.w3.org/2000/svg">' + "\n".join(paths) + "</svg>"


def process_gerber_file(input_gbr: str, offset_mm: float) -> tuple[List[Polygon], Dict[str, object], List[str]]:
    text = open(input_gbr, "r", encoding="utf-8", errors="replace").read()
    parsed = parse_gerber(text)
    out = apply_offset(parsed.polygons, offset_mm)
    return out, validation_report(out), parsed.warnings


def parse_excellon_holes(text: str) -> List[Tuple[float, float, float]]:
    """Extrait les perçages simples d'un Excellon courant (coordonnées mm)."""
    units = "mm"
    zero_omit = "T"
    tools: Dict[str, float] = {}
    current_tool: Optional[str] = None
    holes: List[Tuple[float, float, float]] = []
    x = y = 0.0
    for raw in text.replace("\r", "\n").split("\n"):
        line = raw.strip().upper()
        if not line or line.startswith(";"):
            continue
        if "METRIC" in line:
            units = "mm"
            zero_omit = "L" if "LZ" in line else "T"
        elif "INCH" in line:
            units = "inch"
            zero_omit = "L" if "LZ" in line else "T"
        tool_def = re.match(r"T(\d+)C([0-9.]+)", line)
        if tool_def:
            diameter = float(tool_def.group(2)) * (25.4 if units == "inch" else 1.0)
            tools[tool_def.group(1)] = diameter
            continue
        tool_select = re.fullmatch(r"T(\d+)", line)
        if tool_select:
            current_tool = tool_select.group(1)
            continue
        mx = re.search(r"X([+-]?[0-9.]+)", line)
        my = re.search(r"Y([+-]?[0-9.]+)", line)
        if not (mx or my) or current_tool not in tools:
            continue

        def coord(token: str) -> float:
            if "." in token:
                value = float(token)
            else:
                # Formats Excellon les plus courants : 3.3 en métrique, 2.4 en pouces.
                decimals = 3 if units == "mm" else 4
                value = int(token) / (10 ** decimals)
            return value * (25.4 if units == "inch" else 1.0)

        if mx:
            x = coord(mx.group(1))
        if my:
            y = coord(my.group(1))
        holes.append((x, y, tools[current_tool]))
    return holes


def read_drill_holes(path: str) -> List[Tuple[float, float, float]]:
    text = open(path, "r", encoding="utf-8", errors="replace").read()
    if "%FS" in text.upper() or "%ADD" in text.upper():
        return parse_gerber(text).circular_flashes
    return parse_excellon_holes(text)


def make_ecstencil_geometry(
    paste_polygons: List[Polygon], pcb_outline_gbr: str, pcb_drill_file: str
) -> tuple[List[Polygon], Dict[str, object]]:
    """Valide le PCB et ajoute contour + deux trous d'enregistrement ecStencil."""
    outline_text = open(pcb_outline_gbr, "r", encoding="utf-8", errors="replace").read()
    outline = parse_gerber(outline_text)
    if not outline.polygons:
        raise EcStencilCompatibilityError("le Gerber de contour PCB ne contient aucun contour exploitable")
    if outline.draw_segments:
        # Les Gerber Edge.Cuts utilisent une aperture de trait. Les extrémités de
        # ligne donnent les vraies cotes PCB, sans ajouter la demi-épaisseur du trait.
        points = [point for segment in outline.draw_segments for point in segment]
        minx = min(point[0] for point in points)
        miny = min(point[1] for point in points)
        maxx = max(point[0] for point in points)
        maxy = max(point[1] for point in points)
    else:
        minx, miny, maxx, maxy = unary_union(outline.polygons).bounds
    holes = read_drill_holes(pcb_drill_file)
    return make_ecstencil_geometry_from_data(
        paste_polygons, (minx, miny, maxx, maxy), holes
    )


def make_ecstencil_geometry_from_data(
    paste_polygons: List[Polygon],
    pcb_bounds: Tuple[float, float, float, float],
    holes: List[Tuple[float, float, float]],
) -> tuple[List[Polygon], Dict[str, object]]:
    """Applique ecStencil à des géométries déjà extraites (Gerber ou ODB++)."""
    minx, miny, maxx, maxy = pcb_bounds
    original_bounds = (minx, miny, maxx, maxy)
    original_width, original_height = maxx - minx, maxy - miny
    reasons: List[str] = []

    candidates = [
        h for h in holes
        if ECSTENCIL_PCB_HOLE_DIAMETER_RANGE_MM[0] - 1e-9
        <= h[2]
        <= ECSTENCIL_PCB_HOLE_DIAMETER_RANGE_MM[1] + 1e-9
    ]
    if len(candidates) < 2:
        reasons.append(f"seulement {len(candidates)} trou Ø3,00–3,10 mm détecté(s), 2 requis")

    # Rang : diamètres les plus proches de 3 mm, puis écart maximal entre les
    # deux trous. Le cas vertical gagne uniquement en cas d'égalité parfaite.
    pair_options = []
    for i, first in enumerate(candidates):
        for second in candidates[i + 1:]:
            diameter_penalty = round((first[2] - 3.0) + (second[2] - 3.0), 9)
            max_diameter = round(max(first[2], second[2]), 9)
            separation = math.hypot(first[0] - second[0], first[1] - second[1])

            left_offsets = (first[0] - minx, second[0] - minx)
            vertical = (
                all(ECSTENCIL_PCB_HOLE_X_RANGE_MM[0] - ECSTENCIL_POSITION_TOLERANCE_MM <= value <= ECSTENCIL_PCB_HOLE_X_RANGE_MM[1] + ECSTENCIL_POSITION_TOLERANCE_MM for value in left_offsets)
                and abs(first[0] - second[0]) <= ECSTENCIL_POSITION_TOLERANCE_MM
                and abs(first[1] - second[1]) > ECSTENCIL_POSITION_TOLERANCE_MM
            )
            if vertical:
                vertical_dimensions_ok = (
                    ECSTENCIL_PCB_WIDTH_RANGE[0] <= original_width <= ECSTENCIL_PCB_WIDTH_RANGE[1]
                    and ECSTENCIL_PCB_HEIGHT_RANGE[0] <= original_height <= ECSTENCIL_PCB_HEIGHT_RANGE[1]
                )
                pair_options.append(((diameter_penalty, max_diameter, -separation, 0), "vertical", first, second, vertical_dimensions_ok))

            top_offsets = (maxy - first[1], maxy - second[1])
            horizontal = (
                all(ECSTENCIL_PCB_HOLE_X_RANGE_MM[0] - ECSTENCIL_POSITION_TOLERANCE_MM <= value <= ECSTENCIL_PCB_HOLE_X_RANGE_MM[1] + ECSTENCIL_POSITION_TOLERANCE_MM for value in top_offsets)
                and abs(first[1] - second[1]) <= ECSTENCIL_POSITION_TOLERANCE_MM
                and abs(first[0] - second[0]) > ECSTENCIL_POSITION_TOLERANCE_MM
            )
            if horizontal:
                rotated_dimensions_ok = (
                    ECSTENCIL_PCB_WIDTH_RANGE[0] <= original_height <= ECSTENCIL_PCB_WIDTH_RANGE[1]
                    and ECSTENCIL_PCB_HEIGHT_RANGE[0] <= original_width <= ECSTENCIL_PCB_HEIGHT_RANGE[1]
                )
                pair_options.append(((diameter_penalty, max_diameter, -separation, 1), "horizontal", first, second, rotated_dimensions_ok))

    valid_pair: Optional[Tuple[Tuple[float, float, float], Tuple[float, float, float]]] = None
    orientation = "vertical"
    source_pair: Optional[Tuple[Tuple[float, float, float], Tuple[float, float, float]]] = None
    if pair_options:
        dimensionally_valid = [option for option in pair_options if option[4]]
        _, orientation, first, second, _ = min(dimensionally_valid or pair_options, key=lambda option: option[0])
        source_pair = tuple(sorted((first, second), key=(lambda hole: hole[0]) if orientation == "horizontal" else (lambda hole: hole[1])))
    elif candidates:
        reasons.append(
            "aucune paire Ø3,00–3,10 mm ne respecte soit le bord gauche avec un alignement vertical, "
            "soit le bord supérieur avec un alignement horizontal (distance au bord 2,5–10 mm)"
        )

    rotation_deg = 90 if orientation == "horizontal" and source_pair else 0
    if rotation_deg:
        minx, miny, maxx, maxy = -original_bounds[3], original_bounds[0], -original_bounds[1], original_bounds[2]
        paste_polygons = [rotate(polygon, 90, origin=(0, 0)) for polygon in paste_polygons]
        valid_pair = tuple(sorted(((-hole[1], hole[0], hole[2]) for hole in source_pair), key=lambda hole: hole[1]))  # type: ignore[assignment]
    elif source_pair:
        valid_pair = tuple(sorted(source_pair, key=lambda hole: hole[1]))  # type: ignore[assignment]

    width, height = maxx - minx, maxy - miny
    if not (ECSTENCIL_PCB_WIDTH_RANGE[0] <= width <= ECSTENCIL_PCB_WIDTH_RANGE[1]):
        reasons.append(f"largeur PCB après orientation {width:.2f} mm hors plage 50–350 mm")
    if not (ECSTENCIL_PCB_HEIGHT_RANGE[0] <= height <= ECSTENCIL_PCB_HEIGHT_RANGE[1]):
        reasons.append(f"hauteur PCB après orientation {height:.2f} mm hors plage 50–250 mm")
    if reasons:
        raise EcStencilCompatibilityError("PCB incompatible ecStencil : " + "; ".join(reasons))

    stencil_outline = box(
        minx - ECSTENCIL_LEFT_MARGIN_MM,
        miny - ECSTENCIL_VERTICAL_MARGIN_MM,
        maxx + ECSTENCIL_RIGHT_MARGIN_MM,
        maxy + ECSTENCIL_VERTICAL_MARGIN_MM,
    )
    registration_holes = [
        Point(minx - ECSTENCIL_STENCIL_HOLE_X_OFFSET_MM, h[1]).buffer(
            ECSTENCIL_STENCIL_HOLE_DIAMETER_MM / 2.0, quad_segs=64
        )
        for h in valid_pair or ()
    ]
    result = [stencil_outline, *paste_polygons, *registration_holes]
    report = {
        "ecstencil_compatible": True,
        "ecstencil_source_edge": "superieur" if rotation_deg else "gauche",
        "ecstencil_rotation_deg": rotation_deg,
        "ecstencil_original_pcb_width_mm": round(original_width, 3),
        "ecstencil_original_pcb_height_mm": round(original_height, 3),
        "pcb_width_mm": round(width, 3),
        "pcb_height_mm": round(height, 3),
        "ecstencil_outline_width_mm": round(width + ECSTENCIL_LEFT_MARGIN_MM + ECSTENCIL_RIGHT_MARGIN_MM, 3),
        "ecstencil_outline_height_mm": round(height + 2 * ECSTENCIL_VERTICAL_MARGIN_MM, 3),
        "ecstencil_source_holes": "; ".join(f"({h[0]:.3f}, {h[1]:.3f}, Ø{h[2]:.3f})" for h in source_pair or ()),
        "ecstencil_pcb_holes": "; ".join(f"({h[0]:.3f}, {h[1]:.3f})" for h in valid_pair or ()),
        "ecstencil_stencil_holes": "; ".join(f"({minx - ECSTENCIL_STENCIL_HOLE_X_OFFSET_MM:.3f}, {h[1]:.3f})" for h in valid_pair or ()),
    }
    return result, report
