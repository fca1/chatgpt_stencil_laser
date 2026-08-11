#!/usr/bin/env python3
"""Point d'entrée Flask et CLI du préparateur Gerber/ecStencil.

La logique du dashboard est séparée par onglet :
- tab_sources.py
- tab_options.py
- tab_results.py
- tab_save.py
"""
from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import webbrowser
from pathlib import Path

from flask import Flask, render_template, request, session

import dashboard_common as common
from processor import run_job_xml
from tab_options import register_options_tab
from tab_results import register_results_tab
from tab_save import register_save_tab
from tab_sources import register_sources_tab
from xml_job import create_job_xml

# Compatibilité API pour les scripts et tests existants.
APP_ROOT = common.APP_ROOT
FROZEN = common.FROZEN
RESOURCE_ROOT = common.RESOURCE_ROOT
WORKSPACE = common.WORKSPACE
UPLOAD_DIR = common.UPLOAD_DIR
JOB_DIR = common.JOB_DIR
EXPORT_DIR = common.EXPORT_DIR
build_job_context = common.build_job_context
job_xml_path = common.job_xml_path
new_job_id = common.new_job_id
parse_float = common.parse_float
choose_save_file_path = common.choose_save_file_path


def choose_output_odb_path(current_path: str) -> str:
    current = Path(current_path or "ecStencil_ODB.zip")
    return common.choose_save_file_path(
        current.name,
        title="Choisir la sortie ODB++",
        file_filter="Archive ODB++ ZIP (*.zip)|*.zip|Tous les fichiers (*.*)|*.*",
        default_ext="zip",
        initial_dir=str(current.parent) if current.parent != Path(".") else "",
    )


def create_app() -> Flask:
    common.ensure_workspace()
    app = Flask(
        __name__, template_folder=str(common.RESOURCE_ROOT / "templates"),
        static_folder=str(common.RESOURCE_ROOT / "static"),
    )
    app.config.update(
        SECRET_KEY="local-dev-gerber-kapton-uv",
        MAX_CONTENT_LENGTH=64 * 1024 * 1024,
    )

    @app.get("/")
    def index():
        job_id = request.args.get("job")
        context = common.build_job_context(job_id) if job_id else None
        active_tab = request.args.get("tab", "options" if context else "sources")
        if active_tab not in {"sources", "options", "results", "save"}:
            active_tab = "options" if context else "sources"
        if not context:
            active_tab = "sources"
        draft = {
            "project_name": session.get("project_name_draft", ""),
            "project_dir": session.get("project_dir_draft", ""),
        }
        return render_template(
            "index.html", context=context, job_id=job_id,
            active_tab=active_tab, project_draft=draft,
        )

    register_sources_tab(app)
    register_options_tab(app)
    register_results_tab(app)
    register_save_tab(app)
    return app


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Gerber Paste / ODB++ vers stencil")
    parser.add_argument("--xml", help="Exécute un job XML sans lancer Flask")
    parser.add_argument("--create-xml", help="Crée un XML de job")
    parser.add_argument("--input-gerber", help="Gerber source pour --create-xml")
    parser.add_argument("--output-dxf", help="DXF cible pour --create-xml")
    parser.add_argument("--offset", type=float, default=0.0)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--debug", action="store_true")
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
        print(f"XML créé : {args.create_xml}")
        return
    if args.xml:
        job = run_job_xml(args.xml)
        print(f"Traitement terminé : {job.project_name or Path(args.xml).stem}")
        return
    if args.self_test:
        with create_app().test_client() as client:
            page = client.get("/")
            css = client.get("/static/css/style.css")
        if page.status_code != 200 or css.status_code != 200 or b"ODB++" not in page.data:
            raise SystemExit(2)
        return

    port = find_available_port(args.host, args.port)
    app = create_app()
    url = f"http://{args.host}:{port}/"
    print(f"Interface Flask locale : {url}")
    if common.FROZEN and os.environ.get("ECSTENCIL_NO_BROWSER") != "1":
        threading.Timer(1.25, lambda: webbrowser.open(url)).start()
    app.run(host=args.host, port=port, debug=args.debug)


if __name__ == "__main__":
    main()
