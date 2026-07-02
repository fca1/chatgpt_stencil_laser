#!/usr/bin/env python3
"""Point d'entree.

- Sans argument: lance l'IHM web.
- Avec --xml job.xml: execute le traitement sans IHM, uniquement depuis le XML.
- Avec --create-xml: cree un XML de job sans lancer le traitement.
"""
from __future__ import annotations

import argparse
from pathlib import Path

from processor import run_job_xml
from web_app import run_web
from xml_job import create_job_xml


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Gerber solder paste vers DXF Kapton UV")
    p.add_argument("--xml", help="Execute un job XML sans lancer l'IHM web")
    p.add_argument("--create-xml", help="Cree un fichier XML de job")
    p.add_argument("--input-gerber", help="Fichier Gerber source pour --create-xml")
    p.add_argument("--output-dxf", help="Fichier DXF cible pour --create-xml")
    p.add_argument("--offset", type=float, default=0.0, help="Offset en mm pour --create-xml")
    p.add_argument("--host", default="127.0.0.1", help="Adresse d'ecoute de l'IHM")
    p.add_argument("--port", type=int, default=8080, help="Port d'ecoute de l'IHM")
    return p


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
        print(f"DXF cree : {job.output_dxf}")
        print(f"Contours : {job.report.get('count', 0)} ; surface totale : {job.report.get('total_area_mm2', 0)} mm2")
        if job.warnings:
            print("Warnings:")
            for w in job.warnings:
                print(f"- {w}")
        return
    run_web(args.host, args.port)


if __name__ == "__main__":
    main()
