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
    from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box
    from shapely.ops import unary_union
except Exception as exc:  # pragma: no cover
    raise SystemExit("Installer shapely : pip install shapely") from exc

Point2D = Tuple[float, float]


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


class GerberParseError(ValueError):
    pass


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
        return ParsedGerber(valid_polys, self.apertures, self.units, self.warnings)

    def _handle_command(self, cmd: str) -> None:
        # Les blocs etendus RS-274X sont encadres par %, mais le split sur *
        # peut produire des commandes comme "%D10" juste apres un bloc %...*%.
        # On ne doit donc traiter comme extension que les vrais prefixes etendus.
        if cmd.startswith("%"):
            stripped = cmd.strip("%")
            if stripped.startswith(("MO", "FS", "AD", "LP", "AM", "IN", "IP")):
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
            pass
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
        poly = aperture_to_polygon(aperture, x, y)
        if poly is not None and not poly.is_empty:
            self.polygons.append(poly)
        else:
            self.warnings.append(f"Aperture non convertie : D{aperture.code} {aperture.kind} {aperture.params}")

    def _draw(self, x1: float, y1: float, x2: float, y2: float) -> None:
        if not self.current_aperture or self.current_aperture not in self.apertures:
            self.warnings.append("Trace D01 sans aperture connue.")
            return
        ap = self.apertures[self.current_aperture]
        if ap.kind != "C" or not ap.params:
            self.warnings.append("Trace D01 avec aperture non circulaire : support limite.")
            return
        width = ap.params[0]
        line = LineString([(x1, y1), (x2, y2)])
        self.polygons.append(line.buffer(width / 2.0, resolution=24, cap_style=1, join_style=1))


def aperture_to_polygon(ap: Aperture, x: float, y: float) -> Optional[Polygon]:
    kind = ap.kind.upper()
    p = ap.params
    if kind == "C" and len(p) >= 1:
        return Point(x, y).buffer(p[0] / 2.0, resolution=48)
    if kind == "R" and len(p) >= 2:
        return box(x - p[0] / 2.0, y - p[1] / 2.0, x + p[0] / 2.0, y + p[1] / 2.0)
    if kind == "O" and len(p) >= 2:
        w, h = p[0], p[1]
        if w >= h:
            r = h / 2.0
            rect = box(x - (w - h) / 2.0, y - r, x + (w - h) / 2.0, y + r)
            c1 = Point(x - (w - h) / 2.0, y).buffer(r, resolution=32)
            c2 = Point(x + (w - h) / 2.0, y).buffer(r, resolution=32)
        else:
            r = w / 2.0
            rect = box(x - r, y - (h - w) / 2.0, x + r, y + (h - w) / 2.0)
            c1 = Point(x, y - (h - w) / 2.0).buffer(r, resolution=32)
            c2 = Point(x, y + (h - w) / 2.0).buffer(r, resolution=32)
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
        geom = geom.buffer(offset_mm, resolution=48, join_style=2)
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
