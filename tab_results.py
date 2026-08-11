"""Onglet 3 — exécution du moteur et préparation des statistiques."""
from pathlib import Path

from flask import flash, redirect, url_for

import dashboard_common as common
from processor import run_job_xml
from xml_job import read_job_xml


def process_and_redirect(job_id: str):
    xml_path = common.job_xml_path(job_id)
    try:
        done = run_job_xml(str(xml_path))
        common.save_job_state(xml_path, done)
        flash("Traitement terminé. Contrôle les statistiques et l’aperçu.", "success")
    except Exception as exc:
        try:
            job = read_job_xml(str(xml_path))
            if job.ecstencil_enabled:
                for value in (
                    job.output_dxf, job.output_dxf_bottom, job.output_gerber,
                    job.output_gerber_bottom, job.output_odb,
                ):
                    if value:
                        Path(value).unlink(missing_ok=True)
                job.report = {"ecstencil_compatible": False, "ecstencil_error": str(exc)}
                job.warnings = [str(exc)]
                job.preview_svg = ""
                common.save_job_state(xml_path, job)
                flash(str(exc), "ecstencil-danger")
            else:
                flash(f"Traitement incomplet : {exc}", "danger")
        except Exception:
            flash(f"Traitement incomplet : {exc}", "danger")
    return redirect(url_for("index", job=job_id, tab="results"))


def register_results_tab(app) -> None:
    @app.get("/job/<job_id>/results")
    def show_results(job_id: str):
        return redirect(url_for("index", job=job_id, tab="results"))
