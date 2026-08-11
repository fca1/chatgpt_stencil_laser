"""Onglet 2 — options d'offset et de compatibilité ecStencil."""
from pathlib import Path

from flask import flash, redirect, request, url_for

import dashboard_common as common
from tab_results import process_and_redirect
from xml_job import read_job_xml


def register_options_tab(app) -> None:
    @app.post("/job/<job_id>/update")
    def update_job(job_id: str):
        xml_path = common.job_xml_path(job_id)
        if not xml_path.exists():
            flash("Projet introuvable.", "danger")
            return redirect(url_for("index"))
        try:
            job = read_job_xml(str(xml_path))
            action = request.form.get("action", "apply")
            step = common.parse_float(request.form.get("step_mm"), job.step_mm)
            offset = common.parse_float(request.form.get("offset_mm"), job.offset_mm)
            if action == "minus_step":
                offset -= step
            elif action == "plus_step":
                offset += step
            job.offset_mm, job.step_mm = round(offset, 6), step
            job.ecstencil_enabled = request.form.get("ecstencil_enabled") == "on"
            job.odb_paste_gerber_only = request.form.get("odb_paste_gerber_only") == "on"
            outline = request.files.get("pcb_outline_gbr")
            drill = request.files.get("pcb_drill_file")
            if outline and outline.filename:
                job.pcb_outline_gbr, job.pcb_outline_name = common.save_job_upload(
                    outline, job_id, "outline", common.ALLOWED_GERBER_EXT
                )
            if drill and drill.filename:
                job.pcb_drill_file, job.pcb_drill_name = common.save_job_upload(
                    drill, job_id, "drill", common.ALLOWED_DRILL_EXT
                )
            common.save_job_state(xml_path, job)
        except Exception as exc:
            flash(f"Mise à jour impossible : {exc}", "danger")
            return redirect(url_for("index", job=job_id, tab="options"))
        return process_and_redirect(job_id)
