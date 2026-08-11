#!/usr/bin/env python3
"""Lecture, modification et réécriture ciblée d'archives ODB++Design."""
from __future__ import annotations

import io
import math
import re
import tarfile
import zipfile
from copy import copy
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Dict, Iterable, List, Sequence, Tuple

from shapely.affinity import rotate, scale, translate
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union

from gerber_core import apply_offset, explode_polygons, make_ecstencil_geometry_from_data
from gerber_export import export_stencil_gerber

Hole = Tuple[float, float, float]


class OdbError(ValueError):
    pass


@dataclass
class OdbFeatures:
    polygons: List[Polygon]
    circular_pads: List[Hole]


@dataclass
class OdbLayer:
    name: str
    row: int
    kind: str


@dataclass
class OdbArchive:
    files: Dict[str, bytes]
    root: str
    source_member: str = ""
    zip_entries: List[Tuple[zipfile.ZipInfo, bytes]] = field(default_factory=list)
    container_files: Dict[str, bytes] = field(default_factory=dict)
    container_zip_entries: List[Tuple[zipfile.ZipInfo, bytes]] = field(default_factory=list)


def _safe_name(name: str) -> str:
    normalized = str(PurePosixPath(name.replace("\\", "/")))
    if normalized.startswith("/") or ".." in PurePosixPath(normalized).parts:
        raise OdbError(f"chemin dangereux dans l'archive ODB++ : {name}")
    return normalized


def _zip_files(payload: bytes) -> tuple[Dict[str, bytes], List[Tuple[zipfile.ZipInfo, bytes]]]:
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        files: Dict[str, bytes] = {}
        entries: List[Tuple[zipfile.ZipInfo, bytes]] = []
        for info in archive.infolist():
            name = _safe_name(info.filename)
            data = b"" if info.is_dir() else archive.read(info)
            entries.append((info, data))
            if not info.is_dir():
                files[name] = data
        return files, entries


def _tar_files(payload: bytes) -> Dict[str, bytes]:
    with tarfile.open(fileobj=io.BytesIO(payload), mode="r:*") as archive:
        files = {}
        for member in archive.getmembers():
            if not member.isfile():
                continue
            stream = archive.extractfile(member)
            if stream is not None:
                files[_safe_name(member.name)] = stream.read()
        return files


def _archive_files(payload: bytes, name: str) -> tuple[Dict[str, bytes], List[Tuple[zipfile.ZipInfo, bytes]]]:
    try:
        if zipfile.is_zipfile(io.BytesIO(payload)):
            return _zip_files(payload)
        return _tar_files(payload), []
    except (zipfile.BadZipFile, tarfile.TarError, OSError) as exc:
        raise OdbError(f"archive {name} illisible : {exc}") from exc


def _find_root(files: Dict[str, bytes]) -> str | None:
    matrices = [name for name in files if name.lower().endswith("/matrix/matrix") or name.lower() == "matrix/matrix"]
    if not matrices:
        return None
    matrix = min(matrices, key=lambda value: (len(PurePosixPath(value).parts), value))
    suffix = "matrix/matrix"
    return matrix[:-len(suffix)].rstrip("/")


def read_odb_archive(path: str) -> OdbArchive:
    source = Path(path)
    payload = source.read_bytes()
    files, zip_entries = _archive_files(payload, source.name)
    root = _find_root(files)
    if root is not None:
        return OdbArchive(files, root, zip_entries=zip_entries)

    # Certains exports Fusion placent l'ODB++ ZIP dans un paquet CAM ZIP.
    nested = []
    for member, data in files.items():
        if not member.lower().endswith((".zip", ".tgz", ".tar.gz")):
            continue
        try:
            inner_files, inner_entries = _archive_files(data, member)
        except OdbError:
            continue
        inner_root = _find_root(inner_files)
        if inner_root is not None:
            nested.append(OdbArchive(
                inner_files, inner_root, member, inner_entries,
                container_files=files, container_zip_entries=zip_entries,
            ))
    if len(nested) == 1:
        return nested[0]
    if len(nested) > 1:
        raise OdbError("plusieurs archives ODB++ imbriquées détectées ; une seule est attendue")
    raise OdbError("ce fichier n'est pas un ODB++ : matrix/matrix est introuvable")


def _build_zip(files: Dict[str, bytes], entries: Sequence[Tuple[zipfile.ZipInfo, bytes]]) -> bytes:
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        written = set()
        for info, original_data in entries:
            name = _safe_name(info.filename)
            # ZipFile remplace silencieusement external_attr=0 par des droits
            # Unix 0600. KiCad produit volontairement 0 : le restaurer dans la
            # table centrale après écriture conserve exactement son dialecte ZIP.
            output_info = copy(info)
            original_external_attr = output_info.external_attr
            archive.writestr(output_info, b"" if info.is_dir() else files.get(name, original_data))
            archive.filelist[-1].external_attr = original_external_attr
            written.add(name)
        for name in sorted(set(files) - written):
            info = zipfile.ZipInfo(name)
            info.create_system = 0
            info.external_attr = 0x20
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, files[name])
    return stream.getvalue()


def write_odb_zip(path: str, odb: OdbArchive) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    inner_payload = _build_zip(odb.files, odb.zip_entries)
    if odb.source_member and odb.container_zip_entries:
        container_files = dict(odb.container_files)
        container_files[odb.source_member] = inner_payload
        payload = _build_zip(container_files, odb.container_zip_entries)
    else:
        payload = inner_payload
    target.write_bytes(payload)


def _text(odb: OdbArchive, path: str) -> str:
    try:
        return odb.files[path].decode("utf-8")
    except KeyError as exc:
        raise OdbError(f"entité ODB++ manquante : {path}") from exc
    except UnicodeDecodeError:
        return odb.files[path].decode("latin-1")


def _path(odb: OdbArchive, relative: str) -> str:
    prefix = f"{odb.root}/" if odb.root else ""
    wanted = (prefix + relative).lower()
    matches = [name for name in odb.files if name.lower() == wanted]
    if not matches:
        raise OdbError(f"entité ODB++ manquante : {relative}")
    return matches[0]


def parse_matrix(text: str) -> tuple[List[str], List[OdbLayer]]:
    def blocks(kind: str) -> List[dict[str, str]]:
        result = []
        for body in re.findall(rf"{kind}\s*\{{(.*?)\}}", text, flags=re.I | re.S):
            values = {}
            for line in body.splitlines():
                if "=" in line:
                    key, value = line.split("=", 1)
                    values[key.strip().upper()] = value.strip()
            result.append(values)
        return result

    steps = [block.get("NAME", "").lower() for block in blocks("STEP") if block.get("NAME")]
    layers = [
        OdbLayer(block.get("NAME", "").lower(), int(block.get("ROW", "0") or 0), block.get("TYPE", "").upper())
        for block in blocks("LAYER")
        if block.get("NAME")
    ]
    return steps, layers


def _dimension(value: str, feature_units: str, symbol_units: str | None) -> float:
    unit = symbol_units or feature_units
    raw = float(value)
    return raw / 1000.0 if unit == "MM" else raw * 0.0254


def _oval(width: float, height: float) -> Polygon:
    if width >= height:
        radius = height / 2
        half = (width - height) / 2
        return unary_union([box(-half, -radius, half, radius), Point(-half, 0).buffer(radius), Point(half, 0).buffer(radius)])
    radius = width / 2
    half = (height - width) / 2
    return unary_union([box(-radius, -half, radius, half), Point(0, -half).buffer(radius), Point(0, half).buffer(radius)])


def _symbol_geometry(name: str, feature_units: str, explicit_units: str | None) -> tuple[Polygon, float | None]:
    if match := re.fullmatch(r"r([0-9.]+)", name, flags=re.I):
        diameter = _dimension(match.group(1), feature_units, explicit_units)
        return Point(0, 0).buffer(diameter / 2, quad_segs=48), diameter
    if match := re.fullmatch(r"s([0-9.]+)", name, flags=re.I):
        side = _dimension(match.group(1), feature_units, explicit_units)
        return box(-side / 2, -side / 2, side / 2, side / 2), None
    if match := re.fullmatch(r"rect([0-9.]+)x([0-9.]+)(?:xr([0-9.]+)(?:x[0-9]+)?)?", name, flags=re.I):
        width = _dimension(match.group(1), feature_units, explicit_units)
        height = _dimension(match.group(2), feature_units, explicit_units)
        radius = _dimension(match.group(3), feature_units, explicit_units) if match.group(3) else 0.0
        if radius:
            radius = min(radius, width / 2, height / 2)
            return box(-width / 2 + radius, -height / 2 + radius, width / 2 - radius, height / 2 - radius).buffer(radius, join_style=1), None
        return box(-width / 2, -height / 2, width / 2, height / 2), None
    if match := re.fullmatch(r"oval([0-9.]+)x([0-9.]+)", name, flags=re.I):
        return _oval(
            _dimension(match.group(1), feature_units, explicit_units),
            _dimension(match.group(2), feature_units, explicit_units),
        ), None
    raise OdbError(f"symbole ODB++ non pris en charge sur la couche stencil : {name}")


def _arc_points(start, end, center, clockwise: bool) -> List[tuple[float, float]]:
    sx, sy = start
    ex, ey = end
    cx, cy = center
    radius = math.hypot(sx - cx, sy - cy)
    a0 = math.atan2(sy - cy, sx - cx)
    a1 = math.atan2(ey - cy, ex - cx)
    if clockwise:
        while a1 >= a0:
            a1 -= 2 * math.pi
    else:
        while a1 <= a0:
            a1 += 2 * math.pi
    sweep = a1 - a0
    count = max(4, int(abs(sweep) / (math.pi / 32)))
    return [(cx + radius * math.cos(a0 + sweep * i / count), cy + radius * math.sin(a0 + sweep * i / count)) for i in range(1, count + 1)]


def _surface_geometry(lines: Sequence[str], coordinate_scale: float) -> Polygon | None:
    islands: List[Polygon] = []
    holes: List[Polygon] = []
    current: List[tuple[float, float]] = []
    current_type = "I"
    for line in lines:
        parts = line.split()
        if not parts:
            continue
        if parts[0] == "OB":
            current = [(float(parts[1]) * coordinate_scale, float(parts[2]) * coordinate_scale)]
            current_type = parts[3]
        elif parts[0] == "OS" and current:
            current.append((float(parts[1]) * coordinate_scale, float(parts[2]) * coordinate_scale))
        elif parts[0] == "OC" and current:
            end = (float(parts[1]) * coordinate_scale, float(parts[2]) * coordinate_scale)
            center = (float(parts[3]) * coordinate_scale, float(parts[4]) * coordinate_scale)
            current.extend(_arc_points(current[-1], end, center, parts[5].upper() == "Y"))
        elif parts[0] == "OE" and len(current) >= 3:
            polygon = Polygon(current)
            (islands if current_type == "I" else holes).append(polygon.buffer(0) if not polygon.is_valid else polygon)
            current = []
    if not islands:
        return None
    geometry = unary_union(islands)
    if holes:
        geometry = geometry.difference(unary_union(holes))
    exploded = explode_polygons(geometry)
    return unary_union(exploded) if exploded else None


def parse_features(text: str) -> OdbFeatures:
    units_match = re.search(r"^UNITS=(MM|INCH)\s*$", text, flags=re.I | re.M)
    units = units_match.group(1).upper() if units_match else "INCH"
    coordinate_scale = 1.0 if units == "MM" else 25.4
    symbols: Dict[int, tuple[Polygon, float | None]] = {}
    for match in re.finditer(r"^\$(\d+)\s+(\S+)(?:\s+([MI]))?\s*$", text, flags=re.M):
        explicit = {"M": "MM", "I": "INCH"}.get(match.group(3) or "")
        symbols[int(match.group(1))] = _symbol_geometry(match.group(2), units, explicit)

    positives = []
    negatives = []
    circular_pads: List[Hole] = []
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index].strip()
        parts = line.split(";", 1)[0].split()
        if not parts:
            index += 1
            continue
        geometry = None
        polarity = "P"
        if parts[0] == "P" and len(parts) >= 7:
            x, y = float(parts[1]) * coordinate_scale, float(parts[2]) * coordinate_scale
            if parts[3] == "-1":
                raise OdbError("pads ODB++ redimensionnés avec apt_def=-1 non pris en charge")
            symbol_index = int(parts[3])
            if symbol_index not in symbols:
                raise OdbError(f"symbole ODB++ ${symbol_index} introuvable")
            geometry, diameter = symbols[symbol_index]
            polarity = parts[4]
            orient = int(parts[6])
            angle = {0: 0, 1: 90, 2: 180, 3: 270, 4: 0, 5: 90, 6: 180, 7: 270}.get(orient)
            mirrored = orient in (4, 5, 6, 7, 9)
            if orient in (8, 9):
                angle = float(parts[7])
            if angle:
                geometry = rotate(geometry, -angle, origin=(0, 0))
            if mirrored:
                geometry = scale(geometry, xfact=-1, yfact=1, origin=(0, 0))
            geometry = translate(geometry, xoff=x, yoff=y)
            if diameter is not None and polarity == "P":
                circular_pads.append((x, y, diameter))
        elif parts[0] == "L" and len(parts) >= 8:
            symbol_index = int(parts[5])
            if symbol_index not in symbols:
                raise OdbError(f"symbole de ligne ODB++ ${symbol_index} introuvable")
            symbol, diameter = symbols[symbol_index]
            width = diameter or (symbol.bounds[2] - symbol.bounds[0])
            geometry = LineString([
                (float(parts[1]) * coordinate_scale, float(parts[2]) * coordinate_scale),
                (float(parts[3]) * coordinate_scale, float(parts[4]) * coordinate_scale),
            ]).buffer(width / 2, cap_style=1, join_style=1)
            polarity = parts[6]
        elif parts[0] == "S" and len(parts) >= 2:
            surface_lines = []
            index += 1
            while index < len(lines) and lines[index].strip() != "SE":
                surface_lines.append(lines[index].strip())
                index += 1
            geometry = _surface_geometry(surface_lines, coordinate_scale)
            polarity = parts[1]
        if geometry is not None and not geometry.is_empty:
            (positives if polarity == "P" else negatives).append(geometry)
        index += 1

    combined = unary_union(positives) if positives else Polygon()
    if negatives and not combined.is_empty:
        combined = combined.difference(unary_union(negatives))
    return OdbFeatures(explode_polygons(combined), circular_pads)


def export_features(
    polygons: Sequence[Polygon], *, outline_index: int | None = None,
    circle_indices: Sequence[int] = (), entity_id: str | None = None
) -> str:
    circle_set = set(circle_indices)
    feature_count = len(polygons) - len(circle_set) - (1 if outline_index is not None else 0)
    feature_count += len(circle_set) + (4 if outline_index is not None else 0)
    lines = ["UNITS=MM"]
    if entity_id is not None:
        lines.append(f"ID={entity_id}")
    if outline_index is not None and circle_set:
        lines.append("# ECSTENCIL_GENERATED")
    lines += ["#", "#Num Features", "#", f"F {feature_count}", "#", "#Feature symbol names", "#"]
    if outline_index is not None:
        lines.append("$0 r100")
    if circle_set:
        lines.append("$1 r5000")
    lines += ["#", "#Layer features", "#"]
    if outline_index is not None:
        coords = list(polygons[outline_index].exterior.coords)
        for first, second in zip(coords, coords[1:]):
            lines.append(f"L {first[0]:.6f} {first[1]:.6f} {second[0]:.6f} {second[1]:.6f} 0 P 0")
    for index, polygon in enumerate(polygons):
        if index == outline_index or index in circle_set:
            continue
        lines.append("S P 0")
        # ODB++ impose les îlots dans le sens horaire et les trous dans le sens antihoraire.
        rings = [(polygon.exterior, "I"), *((ring, "H") for ring in polygon.interiors)]
        for ring, kind in rings:
            coords = list(ring.coords)
            if (kind == "I" and ring.is_ccw) or (kind == "H" and not ring.is_ccw):
                coords.reverse()
            lines.append(f"OB {coords[0][0]:.6f} {coords[0][1]:.6f} {kind}")
            lines.extend(f"OS {x:.6f} {y:.6f}" for x, y in coords[1:])
            lines.append("OE")
        lines.append("SE")
    for index in sorted(circle_set):
        center = polygons[index].centroid
        lines.append(f"P {center.x:.6f} {center.y:.6f} 1 P 0 0")
    return "\n".join(lines) + "\n"


def _already_ecstencil(text: str) -> bool:
    """Détecte nos sorties actuelles et celles créées avant l'ajout du marqueur."""
    if re.search(r"^#\s*ECSTENCIL_GENERATED\s*$", text, flags=re.M):
        return True
    has_symbols = bool(
        re.search(r"^\$0\s+r100\s*$", text, flags=re.M)
        and re.search(r"^\$1\s+r5000\s*$", text, flags=re.M)
    )
    outline_lines = len(re.findall(r"^L\s+\S+\s+\S+\s+\S+\s+\S+\s+0\s+P\s+0\s*$", text, flags=re.M))
    d5_pads = len(re.findall(r"^P\s+\S+\s+\S+\s+1\s+P\s+0\s+0\s*$", text, flags=re.M))
    return has_symbols and outline_lines >= 4 and d5_pads >= 2


def process_odb_archive(
    input_path: str, output_path: str, offset_mm: float,
    ecstencil_enabled: bool, write_output: bool = True,
):
    odb = read_odb_archive(input_path)
    matrix_path = _path(odb, "matrix/matrix")
    steps, layers = parse_matrix(_text(odb, matrix_path))
    paste_layers = sorted((layer for layer in layers if layer.kind == "SOLDER_PASTE"), key=lambda layer: layer.row)
    drill_layers = [layer for layer in layers if layer.kind == "DRILL"]
    if not paste_layers:
        raise OdbError("aucune couche TYPE=SOLDER_PASTE dans matrix/matrix")
    if not steps:
        raise OdbError("aucun STEP dans matrix/matrix")

    selected_step = None
    for step in steps:
        try:
            _path(odb, f"steps/{step}/profile")
            _path(odb, f"steps/{step}/layers/{paste_layers[0].name}/features")
            selected_step = step
            break
        except OdbError:
            continue
    if selected_step is None:
        raise OdbError("aucun STEP ne contient le profil et les couches de pâte")

    profile_path = _path(odb, f"steps/{selected_step}/profile")
    profile = parse_features(_text(odb, profile_path))
    if not profile.polygons:
        raise OdbError("le profil du STEP ODB++ est vide")
    pcb_bounds = unary_union(profile.polygons).bounds

    holes: List[Hole] = []
    for layer in drill_layers:
        try:
            feature_path = _path(odb, f"steps/{selected_step}/layers/{layer.name}/features")
        except OdbError:
            continue
        holes.extend(parse_features(_text(odb, feature_path)).circular_pads)

    reports = {}
    previews = {}
    for position, layer in enumerate(paste_layers):
        side = "top" if position == 0 else ("bottom" if position == len(paste_layers) - 1 else layer.name)
        feature_path = _path(odb, f"steps/{selected_step}/layers/{layer.name}/features")
        original_features = _text(odb, feature_path)
        if ecstencil_enabled and _already_ecstencil(original_features):
            raise OdbError(
                "cette archive contient déjà un stencil ecStencil. "
                "Rechargez l'archive ODB++/CAM originale pour éviter une seconde rotation et un décalage des ouvertures."
            )
        parsed = parse_features(original_features)
        id_match = re.search(r"^ID=(\d+)\s*$", original_features, flags=re.M)
        polygons = apply_offset(parsed.polygons, offset_mm)
        report = {"paste_count": len(polygons), "layer": layer.name}
        outline_index = None
        circle_indices: Sequence[int] = ()
        if ecstencil_enabled:
            polygons, ec_report = make_ecstencil_geometry_from_data(polygons, pcb_bounds, holes)
            report.update(ec_report)
            outline_index = 0
            circle_indices = (len(polygons) - 2, len(polygons) - 1)
        odb.files[feature_path] = export_features(
            polygons, outline_index=outline_index, circle_indices=circle_indices,
            entity_id=id_match.group(1) if id_match else None,
        ).encode("ascii")
        reports[side] = report
        previews[side] = polygons

    # Les paquets CAM Fusion contiennent aussi des Gerber. PCBWay GerberView les
    # privilégie à l'ODB++ imbriqué : garder ces images synchronisées permet de
    # visualiser et de commander exactement les mêmes stencils.
    if write_output and ecstencil_enabled and odb.container_files:
        for side in ("top", "bottom"):
            if side not in previews:
                continue
            suffix = f"/solderpaste_{side}.gbr"
            matches = [name for name in odb.container_files if name.lower().endswith(suffix)]
            for name in matches:
                polygons = previews[side]
                odb.container_files[name] = export_stencil_gerber(
                    polygons,
                    outline_index=0,
                    circle_indices=(len(polygons) - 2, len(polygons) - 1),
                    comment=f"ecStencil ODB++ {side}",
                    side=side,
                ).encode("ascii")

    if write_output:
        write_odb_zip(output_path, odb)
    return reports, previews, odb.source_member
