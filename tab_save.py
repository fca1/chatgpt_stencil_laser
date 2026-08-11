"""Onglet 4 — sauvegarde des seules sorties de fabrication."""
from pathlib import Path
import shutil

from flask import flash, redirect, request, url_for

import dashboard_common as common
from xml_job import read_job_xml


def register_save_tab(app) -> None:
    @app.post("/job/<job_id>/save/<kind>")
    def save_output(job_id: str, kind: str):
        xml_path = common.job_xml_path(job_id)
        if not xml_path.exists():
            flash("Projet introuvable.", "danger")
            return redirect(url_for("index"))
        try:
            job = read_job_xml(str(xml_path))
            source, title, file_filter, extension = _output(job, kind)
            if not source.is_file():
                raise FileNotFoundError("cette sortie n’a pas encore été générée")
            suggested = common.friendly_output_name(str(source), job_id)
            selected = common.choose_save_file_path(
                suggested, title=title, file_filter=file_filter,
                default_ext=extension, initial_dir=job.project_dir,
            )
            if selected:
                destination = Path(selected)
                destination.parent.mkdir(parents=True, exist_ok=True)
                if source.resolve() != destination.resolve():
                    shutil.copy2(source, destination)
                flash(f"Fichier enregistré : {destination}", "success")
            else:
                flash("Enregistrement annulé. Le projet reste ouvert.", "info")
        except Exception as exc:
            flash(f"Enregistrement impossible : {exc}", "danger")
        return redirect(url_for("index", job=job_id, tab="save"))


def _output(job, kind):
    outputs = {
        "gerber_top": (Path(job.output_gerber), "Enregistrer le Paste Top", "Gerber Paste (*.gbr)|*.gbr|Tous les fichiers (*.*)|*.*", "gbr"),
        "gerber_bottom": (Path(job.output_gerber_bottom), "Enregistrer le Paste Bottom", "Gerber Paste (*.gbr)|*.gbr|Tous les fichiers (*.*)|*.*", "gbr"),
        "odb": (Path(job.output_odb), "Enregistrer l’archive ODB++", "Archive ODB++ (*.zip)|*.zip|Tous les fichiers (*.*)|*.*", "zip"),
    }
    if kind not in outputs:
        raise ValueError("type de sortie non proposé dans cet onglet")
    return outputs[kind]
