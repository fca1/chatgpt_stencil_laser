#!/usr/bin/env python3
"""Contrat XML entre l'IHM et le noyau Gerber/DXF.

Le web ne passe pas de structures Python internes au moteur: il cree/modifie un
Job XML. Le batch peut lancer directement le meme Job XML sans IHM.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional
import xml.etree.ElementTree as ET


@dataclass
class GerberJob:
    input_gbr: str = ""
    input_gbr_bottom: str = ""
    input_odb: str = ""
    output_dxf: str = "kapton_stencil_offset.dxf"
    output_dxf_bottom: str = ""
    output_gerber: str = ""
    output_gerber_bottom: str = ""
    output_odb: str = ""
    offset_mm: float = 0.0
    step_mm: float = 0.1
    units: str = "mm"
    source_name: str = ""
    source_bottom_name: str = ""
    project_name: str = ""
    project_dir: str = ""
    ecstencil_enabled: bool = False
    odb_paste_gerber_only: bool = False
    pcb_outline_gbr: str = ""
    pcb_drill_file: str = ""
    pcb_outline_name: str = ""
    pcb_drill_name: str = ""
    preview_svg: str = ""
    warnings: List[str] = field(default_factory=list)
    report: Dict[str, object] = field(default_factory=dict)


def _text(parent: ET.Element, name: str, default: str = "") -> str:
    node = parent.find(name)
    return node.text if node is not None and node.text is not None else default


def read_job_xml(path: str) -> GerberJob:
    root = ET.parse(path).getroot()
    if root.tag != "GerberKaptonJob":
        raise ValueError("XML invalide: racine attendue GerberKaptonJob")
    io = root.find("InputOutput")
    if io is None:
        io = ET.Element("InputOutput")
    params = root.find("Parameters")
    if params is None:
        params = ET.Element("Parameters")
    report_node = root.find("Report")
    warnings = []
    warnings_node = root.find("Warnings")
    if warnings_node is not None:
        warnings = [w.text or "" for w in warnings_node.findall("Warning")]
    report: Dict[str, object] = {}
    if report_node is not None:
        for child in report_node:
            report[child.tag] = child.text or ""
    return GerberJob(
        input_gbr=_text(io, "InputGerber"),
        input_gbr_bottom=_text(io, "InputGerberBottom"),
        input_odb=_text(io, "InputOdb"),
        output_dxf=_text(io, "OutputDxf", "kapton_stencil_offset.dxf"),
        output_dxf_bottom=_text(io, "OutputDxfBottom"),
        output_gerber=_text(io, "OutputGerber"),
        output_gerber_bottom=_text(io, "OutputGerberBottom"),
        output_odb=_text(io, "OutputOdb"),
        offset_mm=float(_text(params, "OffsetMm", "0") or 0),
        step_mm=float(_text(params, "StepMm", "0.1") or 0.1),
        units=_text(params, "Units", "mm"),
        source_name=_text(io, "SourceName"),
        source_bottom_name=_text(io, "SourceBottomName"),
        project_name=_text(io, "ProjectName"),
        project_dir=_text(io, "ProjectDirectory"),
        ecstencil_enabled=_text(params, "EcStencilEnabled", "false").strip().lower() in ("1", "true", "yes", "on"),
        odb_paste_gerber_only=_text(params, "OdbPasteGerberOnly", "false").strip().lower() in ("1", "true", "yes", "on"),
        pcb_outline_gbr=_text(io, "PcbOutlineGerber"),
        pcb_drill_file=_text(io, "PcbDrillFile"),
        pcb_outline_name=_text(io, "PcbOutlineName"),
        pcb_drill_name=_text(io, "PcbDrillName"),
        preview_svg=_text(root, "PreviewSvg"),
        warnings=warnings,
        report=report,
    )


def write_job_xml(path: str, job: GerberJob) -> None:
    root = ET.Element("GerberKaptonJob", {"version": "2"})
    io = ET.SubElement(root, "InputOutput")
    ET.SubElement(io, "InputGerber").text = job.input_gbr
    ET.SubElement(io, "InputGerberBottom").text = job.input_gbr_bottom
    ET.SubElement(io, "InputOdb").text = job.input_odb
    ET.SubElement(io, "OutputDxf").text = job.output_dxf
    ET.SubElement(io, "OutputDxfBottom").text = job.output_dxf_bottom
    ET.SubElement(io, "OutputGerber").text = job.output_gerber
    ET.SubElement(io, "OutputGerberBottom").text = job.output_gerber_bottom
    ET.SubElement(io, "OutputOdb").text = job.output_odb
    ET.SubElement(io, "SourceName").text = job.source_name or Path(job.input_odb or job.input_gbr).name
    ET.SubElement(io, "SourceBottomName").text = job.source_bottom_name or (Path(job.input_gbr_bottom).name if job.input_gbr_bottom else "")
    ET.SubElement(io, "ProjectName").text = job.project_name
    ET.SubElement(io, "ProjectDirectory").text = job.project_dir
    ET.SubElement(io, "PcbOutlineGerber").text = job.pcb_outline_gbr
    ET.SubElement(io, "PcbDrillFile").text = job.pcb_drill_file
    ET.SubElement(io, "PcbOutlineName").text = job.pcb_outline_name or (Path(job.pcb_outline_gbr).name if job.pcb_outline_gbr else "")
    ET.SubElement(io, "PcbDrillName").text = job.pcb_drill_name or (Path(job.pcb_drill_file).name if job.pcb_drill_file else "")
    params = ET.SubElement(root, "Parameters")
    ET.SubElement(params, "OffsetMm").text = f"{job.offset_mm:.6f}".rstrip("0").rstrip(".") or "0"
    ET.SubElement(params, "StepMm").text = f"{job.step_mm:.6f}".rstrip("0").rstrip(".") or "0.1"
    ET.SubElement(params, "Units").text = job.units
    ET.SubElement(params, "EcStencilEnabled").text = "true" if job.ecstencil_enabled else "false"
    ET.SubElement(params, "OdbPasteGerberOnly").text = "true" if job.odb_paste_gerber_only else "false"
    if job.report:
        report = ET.SubElement(root, "Report")
        for k, v in job.report.items():
            ET.SubElement(report, str(k)).text = _xml_value(v)
    if job.warnings:
        warnings = ET.SubElement(root, "Warnings")
        for w in job.warnings:
            ET.SubElement(warnings, "Warning").text = w
    if job.preview_svg:
        ET.SubElement(root, "PreviewSvg").text = job.preview_svg
    tree = ET.ElementTree(root)
    ET.indent(tree, space="  ")
    tree.write(path, encoding="utf-8", xml_declaration=True)


def _xml_value(value: object) -> str:
    if isinstance(value, list):
        return ",".join(str(x) for x in value)
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def create_job_xml(path: str, input_gbr: str, output_dxf: Optional[str] = None, offset_mm: float = 0.0) -> GerberJob:
    job = GerberJob(input_gbr=input_gbr, output_dxf=output_dxf or "kapton_stencil_offset.dxf", offset_mm=offset_mm)
    write_job_xml(path, job)
    return job
