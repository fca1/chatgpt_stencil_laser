#!/usr/bin/env python3
"""Moteur batch: execute un Job XML et produit DXF + XML mis a jour."""
from __future__ import annotations

from pathlib import Path

from dxf_export import write_dxf
from gerber_core import make_svg, process_gerber_file
from xml_job import GerberJob, read_job_xml, write_job_xml


def run_job(job: GerberJob, save_xml: str | None = None) -> GerberJob:
    if not job.input_gbr:
        raise ValueError("InputGerber manquant dans le XML")
    polygons, report, warnings = process_gerber_file(job.input_gbr, job.offset_mm)
    job.report = report
    job.warnings = warnings
    job.preview_svg = make_svg(polygons)
    if not report.get("all_closed", False):
        raise ValueError("Export refuse: contours non fermes ou invalides")
    out = Path(job.output_dxf)
    if not out.is_absolute():
        base = Path(save_xml).parent if save_xml else Path.cwd()
        out = base / out
    out.parent.mkdir(parents=True, exist_ok=True)
    write_dxf(str(out), polygons, f"Offset {job.offset_mm:.3f} mm ; {report.get('count', 0)} contours")
    job.output_dxf = str(out)
    if save_xml:
        write_job_xml(save_xml, job)
    return job


def run_job_xml(path: str) -> GerberJob:
    job = read_job_xml(path)
    return run_job(job, save_xml=path)
