#!/usr/bin/env python3
"""IHM web locale.

La communication avec le moteur se fait par fichier XML GerberKaptonJob. L'IHM
creee, charge, modifie et sauvegarde uniquement ce XML, puis appelle le moteur.
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import tempfile
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from dxf_export import export_dxf
from gerber_core import GerberParseError, apply_offset, make_svg, parse_gerber, validation_report
from xml_job import GerberJob, read_job_xml, write_job_xml

HOST = "127.0.0.1"
PORT = int(os.environ.get("GERBER_KAPTON_PORT", "8080"))
WORKDIR = Path(tempfile.gettempdir()) / "gerber_kapton_uv"
WORKDIR.mkdir(parents=True, exist_ok=True)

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
    <h3>Chargement</h3>
    <div class="row">
      <input id="file" type="file" accept=".gbr,.ger,.gtp,.gts,.txt">
      <button onclick="uploadGerber()">Charger Gerber</button>
      <input id="xmlfile" type="file" accept=".xml">
      <button onclick="uploadXml()">Reprendre XML</button>
      <button onclick="downloadXml()">Sauver XML</button>
    </div>
    <p>Le XML est le contrat entre l'IHM et le moteur Gerber/DXF. Il permet de relancer en mode batch sans interface.</p>
  </div>
  <div class="panel">
    <h3>Paramètres IHM / Job XML</h3>
    <div class="row">
      <label>Offset mm : <input id="offset" type="number" step="0.1" value="0.0" style="width:90px"></label>
      <button onclick="stepOffset(-0.1)">−0,1 mm</button>
      <button onclick="stepOffset(0.1)">+0,1 mm</button>
      <button onclick="refreshPreview(true)">Appliquer + mettre à jour XML</button>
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
  const allClosed = r.all_closed === true || r.all_closed === 'true';
  const status = allClosed ? '<span class="ok">OK : contours fermés et valides</span>' : '<span class="bad">Attention : contours invalides ou ouverts</span>';
  const invalid = Array.isArray(r.invalid) ? r.invalid : String(r.invalid || '').split(',').filter(Boolean);
  const notClosed = Array.isArray(r.not_closed) ? r.not_closed : String(r.not_closed || '').split(',').filter(Boolean);
  document.getElementById('report').innerHTML = status +
    `<br>Ouvertures : <b>${r.count || 0}</b>` +
    `<br>Surface totale : <b>${r.total_area_mm2 || 0}</b> mm²` +
    `<br>Surface mini : <b>${r.min_area_mm2 || 0}</b> mm²` +
    (invalid.length ? `<br>Invalides : ${invalid.join(', ')}` : '') +
    (notClosed.length ? `<br>Non fermés : ${notClosed.join(', ')}` : '');
}
async function uploadGerber() {
  const f = document.getElementById('file').files[0];
  if (!f) { alert('Choisir un fichier .gbr'); return; }
  const fd = new FormData(); fd.append('file', f);
  const res = await fetch('/upload-gerber', {method:'POST', body:fd});
  const data = await res.json();
  if (!res.ok) { setLog(data.error || 'Erreur'); return; }
  sessionId = data.session_id;
  document.getElementById('offset').value = Number(data.offset_mm || 0).toFixed(1);
  setLog((data.warnings || []).join('\n'));
  await refreshPreview(false);
}
async function uploadXml() {
  const f = document.getElementById('xmlfile').files[0];
  if (!f) { alert('Choisir un fichier XML'); return; }
  const fd = new FormData(); fd.append('file', f);
  const res = await fetch('/upload-xml', {method:'POST', body:fd});
  const data = await res.json();
  if (!res.ok) { setLog(data.error || 'Erreur'); return; }
  sessionId = data.session_id;
  document.getElementById('offset').value = Number(data.offset_mm || 0).toFixed(1);
  await refreshPreview(false);
}
function stepOffset(v) {
  const el = document.getElementById('offset');
  el.value = (Math.round((parseFloat(el.value || '0') + v) * 10) / 10).toFixed(1);
  refreshPreview(true);
}
async function refreshPreview(saveXml) {
  if (!sessionId) { return; }
  const off = document.getElementById('offset').value || '0';
  const res = await fetch(`/preview?session=${encodeURIComponent(sessionId)}&offset=${encodeURIComponent(off)}&save=${saveXml ? '1':'0'}`);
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
function downloadXml() {
  if (!sessionId) { alert('Charger un fichier avant sauvegarde XML'); return; }
  const off = document.getElementById('offset').value || '0';
  window.location = `/job.xml?session=${encodeURIComponent(sessionId)}&offset=${encodeURIComponent(off)}`;
}
</script>
</body>
</html>
"""


def _sid_path(sid: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{32}", sid or ""):
        raise GerberParseError("Session invalide")
    path = WORKDIR / sid / "job.xml"
    if not path.exists():
        raise GerberParseError("Session introuvable, recharge le fichier ou le XML")
    return path


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        try:
            if self.path == "/" or self.path.startswith("/?"):
                return self._send(HTTPStatus.OK, HTML_PAGE, "text/html; charset=utf-8")
            if self.path.startswith("/preview"):
                return self._preview()
            if self.path.startswith("/export.dxf"):
                return self._export()
            if self.path.startswith("/job.xml"):
                return self._download_xml()
            return self._send(HTTPStatus.NOT_FOUND, "Not found", "text/plain")
        except Exception as exc:
            return self._json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_POST(self) -> None:
        try:
            if self.path == "/upload-gerber":
                return self._upload_gerber()
            if self.path == "/upload-xml":
                return self._upload_xml()
            return self._send(HTTPStatus.NOT_FOUND, "Not found", "text/plain")
        except Exception as exc:
            return self._json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def _multipart_file(self):
        content_type = self.headers.get("Content-Type", "")
        m = re.search(r"boundary=(.+)", content_type)
        if not m:
            raise GerberParseError("Upload multipart invalide: boundary manquant")
        boundary = m.group(1).strip().strip('"')
        length = int(self.headers.get("Content-Length", "0") or 0)
        body = self.rfile.read(length)
        marker = ("--" + boundary).encode()
        for part in body.split(marker):
            if b"Content-Disposition" not in part or b'name="file"' not in part:
                continue
            header, sep, data = part.partition(b"\r\n\r\n")
            if not sep:
                header, sep, data = part.partition(b"\n\n")
            if not sep:
                continue
            header_text = header.decode("utf-8", errors="replace")
            fm = re.search(r'filename="([^"]*)"', header_text)
            filename = fm.group(1) if fm else "upload.bin"
            data = data.rstrip(b"\r\n-")
            return type("UploadItem", (), {"filename": filename, "file": io.BytesIO(data)})()
        raise GerberParseError("Aucun fichier recu")

    def _upload_gerber(self) -> None:
        item = self._multipart_file()
        sid = uuid.uuid4().hex
        sdir = WORKDIR / sid
        sdir.mkdir(parents=True, exist_ok=True)
        source_name = Path(item.filename).name
        gerber_path = sdir / source_name
        gerber_path.write_bytes(item.file.read())
        job = GerberJob(input_gbr=str(gerber_path), output_dxf=str(sdir / "kapton_stencil_offset.dxf"), offset_mm=0.0, source_name=source_name)
        write_job_xml(str(sdir / "job.xml"), job)
        parsed = parse_gerber(gerber_path.read_text(encoding="utf-8", errors="replace"))
        return self._json({"session_id": sid, "offset_mm": job.offset_mm, "warnings": parsed.warnings})

    def _upload_xml(self) -> None:
        item = self._multipart_file()
        sid = uuid.uuid4().hex
        sdir = WORKDIR / sid
        sdir.mkdir(parents=True, exist_ok=True)
        xml_path = sdir / "job.xml"
        xml_path.write_bytes(item.file.read())
        job = read_job_xml(str(xml_path))
        # Si le Gerber pointe vers un chemin accessible, on le conserve. Sinon l'IHM pourra au moins pre-remplir les champs.
        if not job.output_dxf:
            job.output_dxf = str(sdir / "kapton_stencil_offset.dxf")
        write_job_xml(str(xml_path), job)
        return self._json({"session_id": sid, "offset_mm": job.offset_mm, "warnings": job.warnings, "report": job.report})

    def _query(self) -> dict[str, str]:
        q = parse_qs(urlparse(self.path).query)
        return {k: v[-1] for k, v in q.items()}

    def _job_from_session(self) -> tuple[Path, GerberJob]:
        q = self._query()
        path = _sid_path(q.get("session", ""))
        job = read_job_xml(str(path))
        if "offset" in q:
            job.offset_mm = float(q.get("offset", "0") or 0)
        return path, job

    def _compute(self, job: GerberJob):
        if not job.input_gbr or not Path(job.input_gbr).exists():
            raise GerberParseError("InputGerber du XML introuvable. Recharger le Gerber ou corriger le chemin dans le XML.")
        text = Path(job.input_gbr).read_text(encoding="utf-8", errors="replace")
        parsed = parse_gerber(text)
        out = apply_offset(parsed.polygons, job.offset_mm)
        report = validation_report(out)
        return out, report, parsed.warnings

    def _preview(self) -> None:
        path, job = self._job_from_session()
        out, report, warnings = self._compute(job)
        job.report = report
        job.warnings = warnings
        job.preview_svg = make_svg(out)
        if self._query().get("save") == "1":
            write_job_xml(str(path), job)
        return self._json({"svg": job.preview_svg, "report": report, "warnings": warnings, "offset_mm": job.offset_mm})

    def _export(self) -> None:
        path, job = self._job_from_session()
        out, report, warnings = self._compute(job)
        job.report = report
        job.warnings = warnings
        if not report["all_closed"]:
            raise GerberParseError("Export refuse : contours non fermes ou invalides")
        write_job_xml(str(path), job)
        dxf = export_dxf(out, f"Offset {job.offset_mm:.3f} mm ; {report['count']} contours")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/dxf")
        self.send_header("Content-Disposition", 'attachment; filename="kapton_stencil_offset.dxf"')
        self.end_headers()
        self.wfile.write(dxf.encode("ascii", errors="ignore"))

    def _download_xml(self) -> None:
        path, job = self._job_from_session()
        try:
            out, report, warnings = self._compute(job)
            job.report = report
            job.warnings = warnings
            job.preview_svg = make_svg(out)
            write_job_xml(str(path), job)
        except Exception:
            # Sauvegarde tout de meme le XML pour pouvoir corriger le chemin Gerber ensuite.
            write_job_xml(str(path), job)
        payload = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/xml; charset=utf-8")
        self.send_header("Content-Disposition", 'attachment; filename="gerber_kapton_job.xml"')
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _json(self, obj: dict[str, object], status: HTTPStatus = HTTPStatus.OK) -> None:
        self._send(status, json.dumps(obj), "application/json; charset=utf-8")

    def _send(self, status: HTTPStatus, body: str, content_type: str) -> None:
        payload = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, fmt: str, *args) -> None:
        print("[web] " + fmt % args)


def run_web(host: str = HOST, port: int = PORT) -> None:
    print(f"Interface locale : http://{host}:{port}")
    print("Ctrl+C pour arreter")
    ThreadingHTTPServer((host, port), Handler).serve_forever()
