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
    top_polygons, top_report, top_warnings, top_dxf, top_gerber = _process_gerber_side(
        job, job.input_gbr, job.output_dxf, job.output_gerber, "Top", save_xml
    )
    job.output_dxf = str(top_dxf)
    job.output_gerber = str(top_gerber)
    job.report = dict(top_report)
    job.report["source_type"] = "Gerber Paste"
    job.report["top_paste_count"] = top_report.get("count", 0)
    job.warnings = list(top_warnings)
    job.preview_svg = make_svg(top_polygons)
    if job.input_gbr_bottom:
        _, bottom_report, bottom_warnings, bottom_dxf, bottom_gerber = _process_gerber_side(
            job, job.input_gbr_bottom, job.output_dxf_bottom, job.output_gerber_bottom,
            "Bottom", save_xml,
        )
        job.output_dxf_bottom = str(bottom_dxf)
        job.output_gerber_bottom = str(bottom_gerber)
        job.report["bottom_paste_count"] = bottom_report.get("count", 0)
        job.warnings.extend(bottom_warnings)
    else:
        job.output_dxf_bottom = ""
        job.output_gerber_bottom = ""
    if save_xml:
        write_job_xml(save_xml, job)
    return job


def _process_gerber_side(
    job: GerberJob,
    input_path: str,
    output_dxf: str,
    output_gerber: str,
    side: str,
    save_xml: str | None,
):
    polygons, report, warnings = process_gerber_file(input_path, job.offset_mm)
    if job.ecstencil_enabled:
        if not job.pcb_outline_gbr:
            raise ValueError("Mode ecStencil impossible : fichier Gerber de contour PCB manquant")
        if not job.pcb_drill_file:
            raise ValueError("Mode ecStencil impossible : fichier de perçage PCB manquant")
        polygons, ecstencil_report = make_ecstencil_geometry(
            polygons, job.pcb_outline_gbr, job.pcb_drill_file
        )
        report = validation_report(polygons)
        report.update(ecstencil_report)
    if not report.get("all_closed", False):
        raise ValueError(f"Export {side} refusé : contours non fermés ou invalides")
    base = Path(save_xml).parent if save_xml else Path.cwd()
    dxf_out = Path(output_dxf) if output_dxf else base / f"stencil_{side.lower()}.dxf"
    if not dxf_out.is_absolute():
        dxf_out = base / dxf_out
    dxf_out.parent.mkdir(parents=True, exist_ok=True)
    write_dxf(
        str(dxf_out), polygons,
        f"Paste {side} ; offset {job.offset_mm:.3f} mm ; {report.get('count', 0)} contours",
    )
    gerber_out = Path(output_gerber) if output_gerber else dxf_out.with_suffix(".gbr")
    if not gerber_out.is_absolute():
        gerber_out = base / gerber_out
    write_stencil_gerber(
        str(gerber_out), polygons,
        outline_index=0 if job.ecstencil_enabled else None,
        circle_indices=(len(polygons) - 2, len(polygons) - 1) if job.ecstencil_enabled else (),
        comment=f"{'ecStencil ' if job.ecstencil_enabled else ''}Paste {side} offset {job.offset_mm:.3f} mm",
        side=side,
    )
    return polygons, report, warnings, dxf_out, gerber_out


def run_odb_job(job: GerberJob, save_xml: str | None = None) -> GerberJob:
    if job.odb_paste_gerber_only and not job.ecstencil_enabled:
        raise ValueError("Le mode Gerber Paste uniquement nécessite l'option Compatible ecStencil")
    out = Path(job.output_odb or "ecStencil_ODB.zip")
    if not out.is_absolute():
        base = Path(save_xml).parent if save_xml else Path.cwd()
        out = base / out
    reports, previews, nested_member = process_odb_archive(
        job.input_odb, str(out), job.offset_mm, job.ecstencil_enabled,
        write_output=not job.odb_paste_gerber_only,
    )
    top = reports.get("top", next(iter(reports.values())))
    bottom = reports.get("bottom", {})
    job.output_odb = str(out)
    if job.odb_paste_gerber_only:
        out.unlink(missing_ok=True)
        if job.output_dxf:
            Path(job.output_dxf).unlink(missing_ok=True)
        if job.output_dxf_bottom:
            Path(job.output_dxf_bottom).unlink(missing_ok=True)
    else:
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
    top_gerber = Path(job.output_gerber) if job.output_gerber else out.with_name(f"{out.stem}_PasteTop.gbr")
    bottom_gerber = Path(job.output_gerber_bottom) if job.output_gerber_bottom else out.with_name(f"{out.stem}_PasteBottom.gbr")
    if previews:
        if not top_gerber.is_absolute() or not bottom_gerber.is_absolute():
            base = Path(save_xml).parent if save_xml else Path.cwd()
            if not top_gerber.is_absolute():
                top_gerber = base / top_gerber
            if not bottom_gerber.is_absolute():
                bottom_gerber = base / bottom_gerber
        top_gerber.parent.mkdir(parents=True, exist_ok=True)
        top_polygons = previews.get("top", next(iter(previews.values())))
        write_stencil_gerber(
            str(top_gerber), top_polygons,
            outline_index=0 if job.ecstencil_enabled else None,
            circle_indices=(len(top_polygons) - 2, len(top_polygons) - 1) if job.ecstencil_enabled else (),
            side="Top", comment=f"ODB++ Paste Top offset {job.offset_mm:.3f} mm",
        )
        job.output_gerber = str(top_gerber)
        if "bottom" in previews:
            bottom_gerber.parent.mkdir(parents=True, exist_ok=True)
            bottom_polygons = previews["bottom"]
            write_stencil_gerber(
                str(bottom_gerber), bottom_polygons,
                outline_index=0 if job.ecstencil_enabled else None,
                circle_indices=(len(bottom_polygons) - 2, len(bottom_polygons) - 1) if job.ecstencil_enabled else (),
                side="Bottom", comment=f"ODB++ Paste Bottom offset {job.offset_mm:.3f} mm",
            )
            job.output_gerber_bottom = str(bottom_gerber)
        else:
            job.output_gerber_bottom = ""
    job.report = {
        "source_type": "ODB++ (Gerber Paste uniquement)" if job.odb_paste_gerber_only else "ODB++",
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
