#!/usr/bin/env python3
"""
Gerber Paste -> Kapton UV DXF

Petite application web locale pour :
- charger un fichier solderpaste_top.gbr / solerpast_top.gbr issu de Fusion 360/Eagle,
- afficher les ouvertures de pâte,
- réduire ou agrandir les ouvertures par offset en mm,
- vérifier que les contours exportés sont fermés et valides,
- exporter un DXF compatible avec LightBurn.

L'application cible surtout les Gerber RS-274X de stencil/paste : flashes D03 avec
apertures circulaires, rectangulaires, oblongues ou polygonales. Les tracés D01
sont aussi convertis en zones par buffer si une aperture circulaire est active.
"""
from __future__ import annotations

import html
import io
import json
import math
import os
import re
import tempfile
import uuid
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

try:
    from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box
    from shapely.ops import unary_union
except Exception as exc:  # pragma: no cover
    raise SystemExit("Installer shapely : pip install shapely") from exc

HOST = "127.0.0.1"
PORT = int(os.environ.get("GERBER_KAPTON_PORT", "8080"))
WORKDIR = Path(tempfile.gettempdir()) / "gerber_kapton_uv"
WORKDIR.mkdir(parents=True, exist_ok=True)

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
        # Supprime commentaires G04 et découpe sur * en conservant les paramètres %...%.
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
        if cmd.startswith("%"):
            cmd = cmd.strip("%")
            self._handle_extended(cmd)
            return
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
            self.warnings.append("Coordonnées incrémentales détectées : support partiel.")
            return
        # Sélection d'aperture D10, D11...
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
            # Exemple : FSLAX24Y24 ou FSLAX35Y35
            m = re.search(r"FS([LT])A?X(\d)(\d)Y(\d)(\d)", cmd)
            if m:
                self.zero_omit = m.group(1)
                self.int_digits = int(m.group(2))
                self.dec_digits = int(m.group(3))
            else:
                self.warnings.append(f"Format FS non reconnu : {cmd}")
            return
        if cmd.startswith("ADD"):
            # Exemples : ADD10C,0.200 ; ADD11R,1.2X0.8 ; ADD12O,1.2X0.8 ; ADD13P,1.0X4X45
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
                        self.warnings.append(f"Paramètre aperture ignoré : {part}")
            self.apertures[code] = Aperture(code, kind, params)
            return
        if cmd.startswith("LP"):
            # Polarité. Pour solder paste on attend généralement LPD.
            if "LPC" in cmd:
                self.warnings.append("Polarité clear LPC détectée : non gérée comme soustraction.")
            return
        # Macros et autres extensions : on laisse une alerte non bloquante.
        if cmd.startswith("AM"):
            self.warnings.append("Aperture macro AM détectée : support limité, vérifier le DXF.")
            return

    def _handle_operation(self, cmd: str) -> None:
        # Certaines commandes combinent G54D10 ou G01X...D03.
        m_ap = re.search(r"D(\d+)$", cmd)
        dcode = m_ap.group(1) if m_ap else None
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
            self.warnings.append(f"D-code non géré : {cmd}")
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
            self.warnings.append(f"Flash sans aperture connue à X{x:.3f} Y{y:.3f}")
            return
        aperture = self.apertures[self.current_aperture]
        poly = aperture_to_polygon(aperture, x, y)
        if poly is not None and not poly.is_empty:
            self.polygons.append(poly)
        else:
            self.warnings.append(f"Aperture non convertie : D{aperture.code} {aperture.kind} {aperture.params}")

    def _draw(self, x1: float, y1: float, x2: float, y2: float) -> None:
        if not self.current_aperture or self.current_aperture not in self.apertures:
            self.warnings.append("Tracé D01 sans aperture connue.")
            return
        ap = self.apertures[self.current_aperture]
        if ap.kind != "C" or not ap.params:
            self.warnings.append("Tracé D01 avec aperture non circulaire : support limité.")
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
        return '<svg width="900" height="200"><text x="20" y="40">Aucune ouverture trouvée</text></svg>'
    minx, miny, maxx, maxy = unary_union(polygons).bounds
    pad = max(maxx - minx, maxy - miny) * 0.05 + 1e-6
    minx -= pad; miny -= pad; maxx += pad; maxy += pad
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
            d = f"M {coords[0][0]:.3f},{coords[0][1]:.3f} " + " ".join(f"L {x:.3f},{y:.3f}" for x, y in coords[1:]) + " Z"
            d_parts.append(d)
        paths.append(f'<path d="{" ".join(d_parts)}" fill="rgba(80,120,255,0.30)" stroke="black" stroke-width="1" fill-rule="evenodd"/>')
    return f'<svg viewBox="0 0 {width_px+20} {height_px+20}" width="100%" height="650" xmlns="http://www.w3.org/2000/svg">' + "\n".join(paths) + "</svg>"


def dxf_escape(s: str) -> str:
    return s.replace("\n", " ")[:200]


def export_dxf(polygons: List[Polygon], comment: str = "Gerber paste offset export") -> str:
    # DXF ASCII R12, unités mm. LWPOLYLINE n'existe pas en R12, on utilise POLYLINE/VERTEX/SEQEND.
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
            # On omet le dernier point car le flag closed referme la polyline.
            for x, y in coords[:-1]:
                lines += ["0", "VERTEX", "8", "CUT", "10", f"{x:.6f}", "20", f"{y:.6f}", "30", "0.0"]
            lines += ["0", "SEQEND"]
    lines += ["0", "ENDSEC", "0", "EOF"]
    return "\n".join(lines) + "\n"


HTML_PAGE = r"""
<!doctype html>
<html lang="fr">
<head>
  <meta charset="utf-8">
  <title>Gerber Paste → Kapton UV DXF</title>
  <style>
    body { font-family: system-ui, Arial, sans-serif; margin: 24px; max-width: 1180px; }
    .row { display: flex; gap: 14px; align-items: center; flex-wrap: wrap; }
    .panel { border: 1px solid #ccc; border-radius: 8px; padding: 14px; margin: 12px 0; }
    button, input { font-size: 15px; padding: 6px 10px; }
    code { background: #f4f4f4; padding: 2px 4px; }
    .ok { color: #087b2f; font-weight: 600; }
    .bad { color: #b00020; font-weight: 600; }
    #svg { border: 1px solid #ddd; min-height: 200px; overflow: auto; }
    pre { white-space: pre-wrap; background:#f7f7f7; padding:10px; }
  </style>
</head>
<body>
  <h1>Gerber solder paste → stencil Kapton UV</h1>
  <div class="panel">
    <div class="row">
      <input id="file" type="file" accept=".gbr,.ger,.gtp,.gts,.txt">
      <button onclick="upload()">Charger</button>
      <label>Offset mm : <input id="offset" type="number" step="0.1" value="0.0" style="width:90px"></label>
      <button onclick="stepOffset(-0.1)">−0,1 mm</button>
      <button onclick="stepOffset(0.1)">+0,1 mm</button>
      <button onclick="refreshPreview()">Appliquer</button>
      <button onclick="downloadDxf()">Exporter DXF</button>
    </div>
    <p>Offset négatif = ouverture réduite. Offset positif = ouverture agrandie.</p>
  </div>
  <div class="panel"><h3>Contrôle</h3><div id="report">Aucun fichier chargé.</div></div>
  <div class="panel"><h3>Prévisualisation</h3><div id="svg"></div></div>
  <div class="panel"><h3>Messages</h3><pre id="log"></pre></div>
<script>
let sessionId = null;
function setLog(x) { document.getElementById('log').textContent = x || ''; }
function setReport(r) {
  if (!r) return;
  const status = r.all_closed ? '<span class="ok">OK : contours fermés et valides</span>' : '<span class="bad">Attention : contours invalides ou ouverts</span>';
  document.getElementById('report').innerHTML = status +
    `<br>Ouvertures : <b>${r.count}</b>` +
    `<br>Surface totale : <b>${r.total_area_mm2}</b> mm²` +
    `<br>Surface mini : <b>${r.min_area_mm2}</b> mm²` +
    (r.invalid.length ? `<br>Invalides : ${r.invalid.join(', ')}` : '') +
    (r.not_closed.length ? `<br>Non fermés : ${r.not_closed.join(', ')}` : '');
}
async function upload() {
  const f = document.getElementById('file').files[0];
  if (!f) { alert('Choisir un fichier .gbr'); return; }
  const fd = new FormData(); fd.append('file', f);
  const res = await fetch('/upload', {method:'POST', body:fd});
  const data = await res.json();
  if (!res.ok) { setLog(data.error || 'Erreur'); return; }
  sessionId = data.session_id;
  setLog((data.warnings || []).join('\n'));
  await refreshPreview();
}
function stepOffset(v) {
  const el = document.getElementById('offset');
  el.value = (Math.round((parseFloat(el.value || '0') + v) * 10) / 10).toFixed(1);
  refreshPreview();
}
async function refreshPreview() {
  if (!sessionId) { return; }
  const off = document.getElementById('offset').value || '0';
  const res = await fetch(`/preview?session=${encodeURIComponent(sessionId)}&offset=${encodeURIComponent(off)}`);
  const data = await res.json();
  if (!res.ok) { setLog(data.error || 'Erreur'); return; }
  document.getElementById('svg').innerHTML = data.svg;
  setReport(data.report);
  setLog((data.warnings || []).join('\n'));
}
function downloadDxf() {
  if (!sessionId) { alert('Charger un fichier avant export'); return; }
  const off = document.getElementById('offset').value || '0';
  window.location = `/export.dxf?session=${encodeURIComponent(sessionId)}&offset=${encodeURIComponent(off)}`;
}
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        try:
            if self.path == "/" or self.path.startswith("/?"):
                return self._send(HTTPStatus.OK, HTML_PAGE, "text/html; charset=utf-8")
            if self.path.startswith("/preview"):
                return self._preview()
            if self.path.startswith("/export.dxf"):
                return self._export()
            return self._send(HTTPStatus.NOT_FOUND, "Not found", "text/plain")
        except Exception as exc:
            return self._json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_POST(self) -> None:
        try:
            if self.path == "/upload":
                return self._upload()
            return self._send(HTTPStatus.NOT_FOUND, "Not found", "text/plain")
        except Exception as exc:
            return self._json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def _upload(self) -> None:
        import cgi
        fs = cgi.FieldStorage(fp=self.rfile, headers=self.headers, environ={
            "REQUEST_METHOD": "POST",
            "CONTENT_TYPE": self.headers.get("Content-Type", ""),
        })
        item = fs["file"] if "file" in fs else None
        if item is None or not getattr(item, "filename", ""):
            return self._json({"error": "Aucun fichier reçu"}, HTTPStatus.BAD_REQUEST)
        raw = item.file.read()
        text = raw.decode("utf-8", errors="replace")
        parsed = parse_gerber(text)
        sid = uuid.uuid4().hex
        data = {
            "filename": Path(item.filename).name,
            "source": text,
            "warnings": parsed.warnings,
        }
        (WORKDIR / f"{sid}.json").write_text(json.dumps(data), encoding="utf-8")
        return self._json({"session_id": sid, "warnings": parsed.warnings})

    def _load(self, sid: str) -> ParsedGerber:
        if not re.fullmatch(r"[a-f0-9]{32}", sid or ""):
            raise GerberParseError("Session invalide")
        path = WORKDIR / f"{sid}.json"
        if not path.exists():
            raise GerberParseError("Session introuvable, recharge le fichier")
        data = json.loads(path.read_text(encoding="utf-8"))
        return parse_gerber(data["source"])

    def _query(self) -> Dict[str, str]:
        from urllib.parse import parse_qs, urlparse
        q = parse_qs(urlparse(self.path).query)
        return {k: v[-1] for k, v in q.items()}

    def _preview(self) -> None:
        q = self._query()
        parsed = self._load(q.get("session", ""))
        offset = float(q.get("offset", "0") or 0)
        out = apply_offset(parsed.polygons, offset)
        return self._json({"svg": make_svg(out), "report": validation_report(out), "warnings": parsed.warnings})

    def _export(self) -> None:
        q = self._query()
        parsed = self._load(q.get("session", ""))
        offset = float(q.get("offset", "0") or 0)
        out = apply_offset(parsed.polygons, offset)
        report = validation_report(out)
        if not report["all_closed"]:
            raise GerberParseError("Export refusé : contours non fermés ou invalides")
        dxf = export_dxf(out, f"Offset {offset:.3f} mm ; {report['count']} contours")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/dxf")
        self.send_header("Content-Disposition", 'attachment; filename="kapton_stencil_offset.dxf"')
        self.end_headers()
        self.wfile.write(dxf.encode("ascii", errors="ignore"))

    def _json(self, obj: Dict[str, object], status: HTTPStatus = HTTPStatus.OK) -> None:
        self._send(status, json.dumps(obj), "application/json; charset=utf-8")

    def _send(self, status: HTTPStatus, body: str, content_type: str) -> None:
        payload = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, fmt: str, *args) -> None:  # plus silencieux
        print("[web] " + fmt % args)


def main() -> None:
    print(f"Interface locale : http://{HOST}:{PORT}")
    print("Ctrl+C pour arrêter")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
