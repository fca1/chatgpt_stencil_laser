"""Onglet 1 — création du projet et chargement des sources."""
from __future__ import annotations

from pathlib import Path

from flask import flash, redirect, request, session, url_for
from werkzeug.utils import secure_filename

import dashboard_common as common
from xml_job import GerberJob, read_job_xml


def register_sources_tab(app) -> None:
    @app.post("/project/browse-directory")
    def browse_project_directory():
        session["project_name_draft"] = request.form.get("project_name", "").strip()
        current = request.form.get("project_dir", "").strip()
        try:
            selected = common.choose_project_directory(current)
            if selected:
                session["project_dir_draft"] = selected
            else:
                flash("Choix du répertoire annulé.", "info")
        except Exception as exc:
            flash(f"Ouverture du sélecteur impossible : {exc}", "danger")
        return redirect(url_for("index", tab="sources"))

    @app.post("/upload-gerber")
    def upload_gerber():
        source = request.files.get("gerber_file")
        if not source or not source.filename:
            flash("Sélectionne un Gerber Paste ou un ZIP Gerber.", "warning")
            return redirect(url_for("index", tab="sources"))
        try:
            project_name, project_dir = _project_details()
            job_id = common.new_job_id()
            top, top_name, bottom, bottom_name = common.save_gerber_sources(
                source, request.files.get("gerber_bottom_file"), job_id
            )
            stem = secure_filename(project_name) or "stencil"
            job = GerberJob(
                input_gbr=top, input_gbr_bottom=bottom,
                output_dxf=str(common.EXPORT_DIR / f"{job_id}_{stem}_Top.dxf"),
                output_dxf_bottom=str(common.EXPORT_DIR / f"{job_id}_{stem}_Bottom.dxf") if bottom else "",
                output_gerber=str(common.EXPORT_DIR / f"{job_id}_{stem}_PasteTop.gbr"),
                output_gerber_bottom=str(common.EXPORT_DIR / f"{job_id}_{stem}_PasteBottom.gbr") if bottom else "",
                source_name=top_name, source_bottom_name=bottom_name,
                project_name=project_name, project_dir=project_dir,
            )
            common.save_job_state(common.job_xml_path(job_id), job)
            _clear_draft()
            flash("Sources Gerber chargées. Le XML du projet a été créé automatiquement.", "success")
            return redirect(url_for("index", job=job_id, tab="options"))
        except Exception as exc:
            flash(f"Chargement Gerber impossible : {exc}", "danger")
            return redirect(url_for("index", tab="sources"))

    @app.post("/upload-odb")
    def upload_odb():
        source = request.files.get("odb_file")
        if not source or not source.filename:
            flash("Sélectionne une archive ODB++.", "warning")
            return redirect(url_for("index", tab="sources"))
        if not source.filename.lower().endswith(common.ALLOWED_ODB_SUFFIXES):
            flash("L’ODB++ doit être une archive .zip, .tgz ou .tar.gz.", "danger")
            return redirect(url_for("index", tab="sources"))
        try:
            project_name, project_dir = _project_details()
            job_id = common.new_job_id()
            safe_name = secure_filename(source.filename) or f"odb_{job_id}.zip"
            input_path = common.UPLOAD_DIR / f"{job_id}_{safe_name}"
            source.save(input_path)
            stem = secure_filename(project_name) or "stencil"
            job = GerberJob(
                input_odb=str(input_path),
                output_dxf=str(common.EXPORT_DIR / f"{job_id}_{stem}_Top.dxf"),
                output_dxf_bottom=str(common.EXPORT_DIR / f"{job_id}_{stem}_Bottom.dxf"),
                output_gerber=str(common.EXPORT_DIR / f"{job_id}_{stem}_PasteTop.gbr"),
                output_gerber_bottom=str(common.EXPORT_DIR / f"{job_id}_{stem}_PasteBottom.gbr"),
                output_odb=str(common.EXPORT_DIR / f"{job_id}_{stem}_ecStencil_ODB.zip"),
                source_name=safe_name, project_name=project_name, project_dir=project_dir,
            )
            common.save_job_state(common.job_xml_path(job_id), job)
            _clear_draft()
            flash("Archive ODB++ chargée. Le XML du projet a été créé automatiquement.", "success")
            return redirect(url_for("index", job=job_id, tab="options"))
        except Exception as exc:
            flash(f"Chargement ODB++ impossible : {exc}", "danger")
            return redirect(url_for("index", tab="sources"))

    @app.post("/upload-xml")
    def upload_xml():
        source = request.files.get("xml_file")
        if not source or not source.filename or Path(source.filename).suffix.lower() != ".xml":
            flash("Sélectionne un XML GerberKaptonJob.", "warning")
            return redirect(url_for("index", tab="sources"))
        job_id = common.new_job_id()
        xml_path = common.job_xml_path(job_id)
        source.save(xml_path)
        try:
            job = read_job_xml(str(xml_path))
            form_name = request.form.get("project_name", "").strip()
            form_dir = request.form.get("project_dir", "").strip()
            if form_name:
                job.project_name = form_name
            if form_dir:
                job.project_dir = form_dir
            if not job.project_name:
                job.project_name = Path(source.filename).stem
            common.save_job_state(xml_path, job)
            _clear_draft()
            flash("Projet XML rechargé. Vérifie les sources et les options.", "success")
            tab = "options" if (job.input_odb or job.input_gbr) else "sources"
            return redirect(url_for("index", job=job_id, tab=tab))
        except Exception as exc:
            xml_path.unlink(missing_ok=True)
            flash(f"XML invalide : {exc}", "danger")
            return redirect(url_for("index", tab="sources"))

    @app.post("/job/<job_id>/reset")
    def reset_job(job_id: str):
        xml_path = common.job_xml_path(job_id)
        if xml_path.exists():
            try:
                job = read_job_xml(str(xml_path))
                for value in (
                    job.input_gbr, job.input_gbr_bottom, job.input_odb,
                    job.pcb_outline_gbr, job.pcb_drill_file, job.output_dxf,
                    job.output_dxf_bottom, job.output_gerber, job.output_gerber_bottom,
                    job.output_odb,
                ):
                    common.remove_workspace_file(value)
            except Exception:
                pass
            xml_path.unlink(missing_ok=True)
        flash("Session réinitialisée. Le XML déjà sauvegardé dans le projet est conservé.", "info")
        return redirect(url_for("index", tab="sources"))


def _project_details() -> tuple[str, str]:
    name = request.form.get("project_name", "").strip() or session.get("project_name_draft", "")
    directory = request.form.get("project_dir", "").strip() or session.get("project_dir_draft", "")
    if not name:
        raise ValueError("le nom du projet est obligatoire")
    if not directory:
        raise ValueError("le répertoire du projet est obligatoire")
    target = Path(directory).expanduser().resolve()
    target.mkdir(parents=True, exist_ok=True)
    return name, str(target)


def _clear_draft() -> None:
    session.pop("project_name_draft", None)
    session.pop("project_dir_draft", None)
