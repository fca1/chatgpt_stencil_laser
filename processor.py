#!/usr/bin/env python3
"""Moteur batch: execute un Job XML et produit DXF + XML mis a jour."""
from __future__ import annotations

from pathlib import Path

from dxf_export import write_dxf
from gerber_export import write_stencil_gerber
from gerber_core import make_ecstencil_geometry, make_svg, process_gerber_file, validation_report
from odbpp import process_odb_archive
from xml_job import GerberJob, read_job_xml, write_job_xml


def run_job(job: GerberJob, save_xml: str | None = None) -> GerberJob:
    if job.input_odb:
        return run_odb_job(job, save_xml)
    if not job.input_gbr:
        raise ValueError("InputGerber manquant dans le XML")
    polygons, report, warnings = process_gerber_file(job.input_gbr, job.offset_mm)
    if job.ecstencil_enabled:
        if not job.pcb_outline_gbr:
            raise ValueError("Mode ecStencil impossible : fichier Gerber de contour PCB manquant")
        if not job.pcb_drill_file:
            raise ValueError("Mode ecStencil impossible : fichier de perçage PCB manquant")
        polygons, ecstencil_report = make_ecstencil_geometry(polygons, job.pcb_outline_gbr, job.pcb_drill_file)
        report = validation_report(polygons)
        report.update(ecstencil_report)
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
    if job.ecstencil_enabled:
        gerber_out = Path(job.output_gerber) if job.output_gerber else out.with_suffix(".gbr")
        if not gerber_out.is_absolute():
            base = Path(save_xml).parent if save_xml else Path.cwd()
            gerber_out = base / gerber_out
        write_stencil_gerber(
            str(gerber_out),
            polygons,
            outline_index=0,
            circle_indices=(len(polygons) - 2, len(polygons) - 1),
            comment=f"ecStencil offset {job.offset_mm:.3f} mm ; {report.get('count', 0)} contours",
            side="Bottom" if "bottom" in (job.source_name or job.input_gbr).lower() else "Top",
        )
        job.output_gerber = str(gerber_out)
    if save_xml:
        write_job_xml(save_xml, job)
    return job


def run_odb_job(job: GerberJob, save_xml: str | None = None) -> GerberJob:
    out = Path(job.output_odb or "ecStencil_ODB.zip")
    if not out.is_absolute():
        base = Path(save_xml).parent if save_xml else Path.cwd()
        out = base / out
    reports, previews, nested_member = process_odb_archive(
        job.input_odb, str(out), job.offset_mm, job.ecstencil_enabled
    )
    top = reports.get("top", next(iter(reports.values())))
    bottom = reports.get("bottom", {})
    job.output_odb = str(out)
    top_dxf = Path(job.output_dxf) if job.output_dxf else out.with_name(f"{out.stem}_Top.dxf")
    if not top_dxf.is_absolute():
        base = Path(save_xml).parent if save_xml else Path.cwd()
        top_dxf = base / top_dxf
    top_dxf.parent.mkdir(parents=True, exist_ok=True)
    write_dxf(
        str(top_dxf), previews.get("top", next(iter(previews.values()))),
        f"ecStencil ODB++ Top ; offset {job.offset_mm:.3f} mm",
    )
    job.output_dxf = str(top_dxf)
    if "bottom" in previews:
        bottom_dxf = Path(job.output_dxf_bottom) if job.output_dxf_bottom else out.with_name(f"{out.stem}_Bottom.dxf")
        if not bottom_dxf.is_absolute():
            base = Path(save_xml).parent if save_xml else Path.cwd()
            bottom_dxf = base / bottom_dxf
        bottom_dxf.parent.mkdir(parents=True, exist_ok=True)
        write_dxf(
            str(bottom_dxf), previews["bottom"],
            f"ecStencil ODB++ Bottom ; offset {job.offset_mm:.3f} mm",
        )
        job.output_dxf_bottom = str(bottom_dxf)
    else:
        job.output_dxf_bottom = ""
    job.output_gerber = ""
    job.report = {
        "source_type": "ODB++",
        "count": top.get("paste_count", 0),
        "top_paste_count": top.get("paste_count", 0),
        "bottom_paste_count": bottom.get("paste_count", 0),
        "all_closed": True,
        "odb_nested_source": nested_member,
    }
    if job.ecstencil_enabled:
        job.report.update({key: value for key, value in top.items() if key not in ("paste_count", "layer")})
    job.preview_svg = make_svg(previews.get("top", next(iter(previews.values()))))
    job.warnings = []
    if save_xml:
        write_job_xml(save_xml, job)
    return job


def run_job_xml(path: str) -> GerberJob:
    job = read_job_xml(path)
    return run_job(job, save_xml=path)
