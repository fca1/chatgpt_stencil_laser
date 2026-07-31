#!/usr/bin/env python3
"""Application Flask Gerber solder paste -> DXF Kapton UV.

Architecture:
- app.py: IHM Flask + routage web uniquement.
- gerber_core.py: parsing Gerber, offset, validation, SVG.
- dxf_export.py: export DXF.
- xml_job.py: contrat XML entre IHM et moteur.
- processor.py: execution batch depuis XML, sans IHM.

L'IHM ne transmet pas d'objets metier au moteur: elle cree/met a jour un XML
GerberKaptonJob, puis appelle le processeur avec ce XML.
"""
from __future__ import annotations

import argparse
import os
import shutil
import socket
import sys
import threading
import uuid
import webbrowser
from dataclasses import asdict
from pathlib import Path

from flask import Flask, flash, redirect, render_template, request, send_file, url_for
from werkzeug.utils import secure_filename

from processor import run_job_xml
from xml_job import GerberJob, read_job_xml, write_job_xml, create_job_xml

APP_ROOT = Path(__file__).resolve().parent
FROZEN = bool(getattr(sys, "frozen", False))
RESOURCE_ROOT = Path(getattr(sys, "_MEIPASS", APP_ROOT))
if FROZEN:
    WORKSPACE = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ecStencil" / "workspace"
else:
    WORKSPACE = APP_ROOT / "workspace"
UPLOAD_DIR = WORKSPACE / "uploads"
JOB_DIR = WORKSPACE / "jobs"
EXPORT_DIR = WORKSPACE / "exports"
ALLOWED_GERBER_EXT = {".gbr", ".ger", ".gtp", ".gts", ".pho", ".gko", ".gm1"}
ALLOWED_DRILL_EXT = {".gbr", ".ger", ".drl", ".xln", ".txt"}
ALLOWED_ODB_SUFFIXES = (".zip", ".tgz", ".tar.gz")


def ensure_workspace() -> None:
    for folder in (UPLOAD_DIR, JOB_DIR, EXPORT_DIR):
        folder.mkdir(parents=True, exist_ok=True)


def create_app() -> Flask:
    ensure_workspace()
    app = Flask(
        __name__,
        template_folder=str(RESOURCE_ROOT / "templates"),
        static_folder=str(RESOURCE_ROOT / "static"),
    )
    app.config["SECRET_KEY"] = "local-dev-gerber-kapton-uv"
    app.config["MAX_CONTENT_LENGTH"] = 32 * 1024 * 1024

    @app.get("/")
    def index():
        job_id = request.args.get("job")
        context = build_job_context(job_id) if job_id else None
        return render_template("index.html", context=context, job_id=job_id)

    @app.post("/upload-gerber")
    def upload_gerber():
        file = request.files.get("gerber_file")
        if not file or not file.filename:
            flash("Aucun fichier Gerber selectionne.", "warning")
            return redirect(url_for("index"))
        ext = Path(file.filename).suffix.lower()
        if ext not in ALLOWED_GERBER_EXT:
            flash("Extension non reconnue. Utilise un fichier .gbr, .ger, .gtp, .gts ou .pho.", "danger")
            return redirect(url_for("index"))

        job_id = new_job_id()
        safe_name = secure_filename(file.filename) or f"input_{job_id}.gbr"
        input_path = UPLOAD_DIR / f"{job_id}_{safe_name}"
        output_path = EXPORT_DIR / f"{job_id}_{Path(safe_name).stem}_offset.dxf"
        xml_path = JOB_DIR / f"{job_id}.xml"
        file.save(input_path)

        create_job_xml(str(xml_path), str(input_path), str(output_path), offset_mm=0.0)
        flash("Gerber charge. Le XML de travail a ete cree et le DXF initial genere.", "success")
        return process_and_redirect(job_id)

    @app.post("/upload-xml")
    def upload_xml():
        file = request.files.get("xml_file")
        if not file or not file.filename:
            flash("Aucun fichier XML selectionne.", "warning")
            return redirect(url_for("index"))
        if Path(file.filename).suffix.lower() != ".xml":
            flash("Le fichier doit etre un XML GerberKaptonJob.", "danger")
            return redirect(url_for("index"))

        job_id = new_job_id()
        xml_path = JOB_DIR / f"{job_id}.xml"
        file.save(xml_path)
        try:
            job = read_job_xml(str(xml_path))
            # Si l'ancien XML pointe vers un fichier inexistant, l'IHM reste pre-remplie
            # et l'utilisateur pourra recharger un Gerber.
            if job.input_gbr and Path(job.input_gbr).exists():
                return process_and_redirect(job_id)
            flash("XML charge. Le Gerber source reference n'existe pas sur ce PC : recharge le Gerber si necessaire.", "info")
        except Exception as exc:
            xml_path.unlink(missing_ok=True)
            flash(f"XML invalide : {exc}", "danger")
            return redirect(url_for("index"))
        return redirect(url_for("index", job=job_id))

    @app.post("/upload-odb")
    def upload_odb():
        file = request.files.get("odb_file")
        if not file or not file.filename:
            flash("Aucune archive ODB++ sélectionnée.", "warning")
            return redirect(url_for("index"))
        if not file.filename.lower().endswith(ALLOWED_ODB_SUFFIXES):
            flash("L'ODB++ doit être une archive .zip, .tgz ou .tar.gz.", "danger")
            return redirect(url_for("index"))
        job_id = new_job_id()
        safe_name = secure_filename(file.filename) or f"odb_{job_id}.zip"
        input_path = UPLOAD_DIR / f"{job_id}_{safe_name}"
        output_path = EXPORT_DIR / f"{job_id}_{Path(safe_name).stem}_ecstencil_odb.zip"
        xml_path = JOB_DIR / f"{job_id}.xml"
        file.save(input_path)
        job = GerberJob(
            input_odb=str(input_path),
            output_dxf=str(EXPORT_DIR / f"{job_id}_{Path(safe_name).stem}_ecStencilTop.dxf"),
            output_dxf_bottom=str(EXPORT_DIR / f"{job_id}_{Path(safe_name).stem}_ecStencilBottom.dxf"),
            output_odb=str(output_path),
            source_name=safe_name,
        )
        write_job_xml(str(xml_path), job)
        flash("Archive ODB++ chargée. Les couches de pâte vont être analysées.", "success")
        return process_and_redirect(job_id)

    @app.post("/job/<job_id>/update")
    def update_job(job_id: str):
        xml_path = job_xml_path(job_id)
        if not xml_path.exists():
            flash("Job introuvable.", "danger")
            return redirect(url_for("index"))
        try:
            job = read_job_xml(str(xml_path))
            action = request.form.get("action", "apply")
            step = parse_float(request.form.get("step_mm"), job.step_mm)
            current_offset = parse_float(request.form.get("offset_mm"), job.offset_mm)
            if action == "minus_step":
                current_offset -= step
            elif action == "plus_step":
                current_offset += step
            job.offset_mm = round(current_offset, 6)
            job.step_mm = step
            job.output_dxf = request.form.get("output_dxf") or job.output_dxf
            job.output_odb = request.form.get("output_odb") or job.output_odb
            job.ecstencil_enabled = request.form.get("ecstencil_enabled") == "on"
            if not job.ecstencil_enabled and job.output_gerber:
                Path(job.output_gerber).unlink(missing_ok=True)
                job.output_gerber = ""
            outline_file = request.files.get("pcb_outline_gbr")
            drill_file = request.files.get("pcb_drill_file")
            if outline_file and outline_file.filename:
                job.pcb_outline_gbr, job.pcb_outline_name = save_job_upload(
                    outline_file, job_id, "outline", ALLOWED_GERBER_EXT
                )
            if drill_file and drill_file.filename:
                job.pcb_drill_file, job.pcb_drill_name = save_job_upload(
                    drill_file, job_id, "drill", ALLOWED_DRILL_EXT
                )
            write_job_xml(str(xml_path), job)
        except Exception as exc:
            flash(f"Mise a jour impossible : {exc}", "danger")
            return redirect(url_for("index", job=job_id))
        return process_and_redirect(job_id)

    @app.post("/job/<job_id>/replace-gerber")
    def replace_gerber(job_id: str):
        xml_path = job_xml_path(job_id)
        if not xml_path.exists():
            flash("Job XML introuvable.", "danger")
            return redirect(url_for("index"))
        file = request.files.get("gerber_file")
        if not file or not file.filename:
            flash("Aucun Gerber selectionne.", "warning")
            return redirect(url_for("index", job=job_id))
        safe_name = secure_filename(file.filename) or f"input_{job_id}.gbr"
        input_path = UPLOAD_DIR / f"{job_id}_{safe_name}"
        file.save(input_path)
        job = read_job_xml(str(xml_path))
        job.input_gbr = str(input_path)
        job.source_name = safe_name
        if not job.output_dxf:
            job.output_dxf = str(EXPORT_DIR / f"{job_id}_{Path(safe_name).stem}_offset.dxf")
        write_job_xml(str(xml_path), job)
        flash("Gerber associe au XML.", "success")
        return process_and_redirect(job_id)

    @app.post("/job/<job_id>/replace-odb")
    def replace_odb(job_id: str):
        xml_path = job_xml_path(job_id)
        if not xml_path.exists():
            flash("Job XML introuvable.", "danger")
            return redirect(url_for("index"))
        file = request.files.get("odb_file")
        if not file or not file.filename:
            flash("Aucune archive ODB++ sélectionnée.", "warning")
            return redirect(url_for("index", job=job_id))
        if not file.filename.lower().endswith(ALLOWED_ODB_SUFFIXES):
            flash("L'ODB++ doit être une archive .zip, .tgz ou .tar.gz.", "danger")
            return redirect(url_for("index", job=job_id))
        safe_name = secure_filename(file.filename) or f"odb_{job_id}.zip"
        input_path = UPLOAD_DIR / f"{job_id}_{safe_name}"
        file.save(input_path)
        job = read_job_xml(str(xml_path))
        job.input_odb = str(input_path)
        job.source_name = safe_name
        if not job.output_odb:
            job.output_odb = str(EXPORT_DIR / f"{job_id}_{Path(safe_name).stem}_ecstencil_odb.zip")
        write_job_xml(str(xml_path), job)
        flash("Archive ODB++ associée au XML.", "success")
        return process_and_redirect(job_id)

    @app.get("/job/<job_id>/download/<kind>")
    def download(job_id: str, kind: str):
        xml_path = job_xml_path(job_id)
        if not xml_path.exists():
            flash("Job introuvable.", "danger")
            return redirect(url_for("index"))
        job = read_job_xml(str(xml_path))
        if kind == "xml":
            return send_file(xml_path, as_attachment=True, download_name=f"gerber_kapton_job_{job_id}.xml")
        if kind in ("dxf", "dxf_top", "dxf_bottom"):
            selected = job.output_dxf_bottom if kind == "dxf_bottom" else job.output_dxf
            dxf_path = Path(selected)
            if not dxf_path.exists():
                flash("DXF introuvable. Relance le traitement.", "warning")
                return redirect(url_for("index", job=job_id))
            return send_file(dxf_path, as_attachment=True, download_name=dxf_path.name)
        if kind == "gerber":
            gerber_path = Path(job.output_gerber)
            if not job.output_gerber or not gerber_path.exists():
                flash("Gerber ecStencil introuvable. Relance le traitement.", "warning")
                return redirect(url_for("index", job=job_id))
            return send_file(gerber_path, as_attachment=True, download_name=gerber_path.name)
        if kind == "odb":
            odb_path = Path(job.output_odb)
            if not job.output_odb or not odb_path.exists():
                flash("Archive ODB++ de sortie introuvable. Relance le traitement.", "warning")
                return redirect(url_for("index", job=job_id))
            return send_file(odb_path, as_attachment=True, download_name=odb_path.name)
        flash("Type de telechargement inconnu.", "danger")
        return redirect(url_for("index", job=job_id))

    @app.post("/job/<job_id>/duplicate")
    def duplicate_job(job_id: str):
        src = job_xml_path(job_id)
        if not src.exists():
            flash("Job introuvable.", "danger")
            return redirect(url_for("index"))
        new_id = new_job_id()
        dst = job_xml_path(new_id)
        shutil.copyfile(src, dst)
        flash("Job XML duplique.", "success")
        return redirect(url_for("index", job=new_id))

    return app


def build_job_context(job_id: str) -> dict | None:
    xml_path = job_xml_path(job_id)
    if not xml_path.exists():
        flash("Job introuvable.", "warning")
        return None
    try:
        job = read_job_xml(str(xml_path))
    except Exception as exc:
        flash(f"Lecture XML impossible : {exc}", "danger")
        return None
    source_path = job.input_odb or job.input_gbr
    input_exists = bool(source_path and Path(source_path).exists())
    dxf_exists = bool(job.output_dxf and Path(job.output_dxf).exists())
    dxf_bottom_exists = bool(job.output_dxf_bottom and Path(job.output_dxf_bottom).exists())
    gerber_exists = bool(job.output_gerber and Path(job.output_gerber).exists())
    odb_exists = bool(job.output_odb and Path(job.output_odb).exists())
    return {
        "job": job,
        "job_dict": asdict(job),
        "xml_path": xml_path,
        "input_exists": input_exists,
        "dxf_exists": dxf_exists,
        "dxf_bottom_exists": dxf_bottom_exists,
        "gerber_exists": gerber_exists,
        "odb_exists": odb_exists,
        "input_name": Path(source_path).name if source_path else "",
        "dxf_name": Path(job.output_dxf).name if job.output_dxf else "",
        "dxf_bottom_name": Path(job.output_dxf_bottom).name if job.output_dxf_bottom else "",
        "gerber_name": Path(job.output_gerber).name if job.output_gerber else "",
        "odb_name": Path(job.output_odb).name if job.output_odb else "",
        "warnings_count": len(job.warnings),
    }


def process_and_redirect(job_id: str):
    xml_path = job_xml_path(job_id)
    try:
        done = run_job_xml(str(xml_path))
        if done.input_odb:
            flash("Traitement terminé : ODB++ et DXF ecStencil Top/Bottom générés.", "success")
        else:
            flash("Traitement termine : XML mis a jour, contours verifies, DXF genere.", "success")
    except Exception as exc:
        try:
            job = read_job_xml(str(xml_path))
            if job.ecstencil_enabled:
                if job.output_dxf:
                    Path(job.output_dxf).unlink(missing_ok=True)
                if job.output_dxf_bottom:
                    Path(job.output_dxf_bottom).unlink(missing_ok=True)
                if job.output_gerber:
                    Path(job.output_gerber).unlink(missing_ok=True)
                if job.output_odb:
                    Path(job.output_odb).unlink(missing_ok=True)
                job.report = {"ecstencil_compatible": False, "ecstencil_error": str(exc)}
                job.warnings = [str(exc)]
                job.preview_svg = ""
                write_job_xml(str(xml_path), job)
                flash(str(exc), "ecstencil-danger")
            else:
                flash(f"Traitement incomplet : {exc}", "danger")
        except Exception:
            flash(f"Traitement incomplet : {exc}", "danger")
    return redirect(url_for("index", job=job_id))


def job_xml_path(job_id: str) -> Path:
    return JOB_DIR / f"{secure_filename(job_id)}.xml"


def new_job_id() -> str:
    return uuid.uuid4().hex[:12]


def parse_float(value: str | None, default: float) -> float:
    if value is None or value == "":
        return default
    return float(value.replace(",", "."))


def save_job_upload(file, job_id: str, role: str, allowed_extensions: set[str]) -> tuple[str, str]:
    safe_name = secure_filename(file.filename) or f"{role}_{job_id}.gbr"
    if Path(safe_name).suffix.lower() not in allowed_extensions:
        allowed = ", ".join(sorted(allowed_extensions))
        raise ValueError(f"Extension invalide pour {role} (formats acceptés : {allowed})")
    path = UPLOAD_DIR / f"{job_id}_{role}_{safe_name}"
    file.save(path)
    return str(path), safe_name


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Gerber solder paste vers DXF Kapton UV")
    parser.add_argument("--xml", help="Execute un job XML sans lancer l'IHM Flask")
    parser.add_argument("--create-xml", help="Cree un XML de job")
    parser.add_argument("--input-gerber", help="Gerber source pour --create-xml")
    parser.add_argument("--output-dxf", help="DXF cible pour --create-xml")
    parser.add_argument("--offset", type=float, default=0.0, help="Offset en mm pour --create-xml")
    parser.add_argument("--host", default="127.0.0.1", help="Adresse d'ecoute Flask")
    parser.add_argument("--port", type=int, default=8080, help="Port d'ecoute Flask")
    parser.add_argument("--debug", action="store_true", help="Mode debug Flask")
    parser.add_argument("--self-test", action="store_true", help=argparse.SUPPRESS)
    return parser


def find_available_port(host: str, preferred: int) -> int:
    for port in [preferred, 8081, 8090, 5000, 5001, 5050]:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind((host, port))
            except OSError:
                continue
            return port
    return preferred


def main() -> None:
    args = build_parser().parse_args()
    if args.create_xml:
        if not args.input_gerber:
            raise SystemExit("--input-gerber est obligatoire avec --create-xml")
        create_job_xml(args.create_xml, args.input_gerber, args.output_dxf, args.offset)
        print(f"XML cree : {args.create_xml}")
        return
    if args.xml:
        job = run_job_xml(args.xml)
        print(f"ODB++ cree : {job.output_odb}" if job.input_odb else f"DXF cree : {job.output_dxf}")
        print(f"Contours : {job.report.get('count', 0)} ; surface totale : {job.report.get('total_area_mm2', 0)} mm2")
        for warning in job.warnings:
            print(f"Warning: {warning}")
        return
    if args.self_test:
        test_app = create_app()
        with test_app.test_client() as client:
            page = client.get("/")
            css = client.get("/static/css/style.css")
        if page.status_code != 200 or css.status_code != 200 or b"ODB++" not in page.data:
            raise SystemExit(2)
        return

    port = find_available_port(args.host, args.port)
    app = create_app()
    url = f"http://{args.host}:{port}/"
    print(f"Interface Flask locale : {url}")
    print("Ctrl+C pour arreter")
    if FROZEN and os.environ.get("ECSTENCIL_NO_BROWSER") != "1":
        threading.Timer(1.25, lambda: webbrowser.open(url)).start()
    app.run(host=args.host, port=port, debug=args.debug)


if __name__ == "__main__":
    main()
