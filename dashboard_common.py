"""Services partagés par les quatre onglets du dashboard Flask."""
from __future__ import annotations

import os
import subprocess
import sys
import uuid
import zipfile
from dataclasses import asdict
from pathlib import Path, PurePosixPath

from flask import flash
from werkzeug.utils import secure_filename

from xml_job import GerberJob, read_job_xml, write_job_xml

APP_ROOT = Path(__file__).resolve().parent
FROZEN = bool(getattr(sys, "frozen", False))
RESOURCE_ROOT = Path(getattr(sys, "_MEIPASS", APP_ROOT))
WORKSPACE = (
    Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ecStencil" / "workspace"
    if FROZEN else APP_ROOT / "workspace"
)
UPLOAD_DIR = WORKSPACE / "uploads"
JOB_DIR = WORKSPACE / "jobs"
EXPORT_DIR = WORKSPACE / "exports"
ALLOWED_GERBER_EXT = {".gbr", ".ger", ".gtp", ".gts", ".pho", ".gko", ".gm1"}
ALLOWED_DRILL_EXT = {".gbr", ".ger", ".drl", ".xln", ".txt"}
ALLOWED_ODB_SUFFIXES = (".zip", ".tgz", ".tar.gz")


def ensure_workspace() -> None:
    for folder in (UPLOAD_DIR, JOB_DIR, EXPORT_DIR):
        folder.mkdir(parents=True, exist_ok=True)


def job_xml_path(job_id: str) -> Path:
    return JOB_DIR / f"{secure_filename(job_id)}.xml"


def new_job_id() -> str:
    return uuid.uuid4().hex[:12]


def parse_float(value: str | None, default: float) -> float:
    return default if value in (None, "") else float(value.replace(",", "."))


def project_xml_path(job: GerberJob) -> Path | None:
    if not job.project_name or not job.project_dir:
        return None
    safe_name = safe_project_filename(job.project_name)
    return Path(job.project_dir).expanduser().resolve() / f"{safe_name}.xml"


def safe_project_filename(name: str) -> str:
    """Conserve le nom lisible tout en retirant les caractères Windows interdits."""
    forbidden = '<>:"/\\|?*'
    cleaned = "".join("_" if char in forbidden or ord(char) < 32 else char for char in name)
    return cleaned.strip().rstrip(".") or "stencil_project"


def save_job_state(xml_path: Path | str, job: GerberJob) -> None:
    """Sauvegarde le XML de travail et sa copie projet, toujours synchronisés."""
    internal = Path(xml_path)
    internal.parent.mkdir(parents=True, exist_ok=True)
    write_job_xml(str(internal), job)
    project_xml = project_xml_path(job)
    if project_xml and project_xml.resolve() != internal.resolve():
        project_xml.parent.mkdir(parents=True, exist_ok=True)
        write_job_xml(str(project_xml), job)


def build_job_context(job_id: str) -> dict | None:
    xml_path = job_xml_path(job_id)
    if not xml_path.exists():
        flash("Projet introuvable.", "warning")
        return None
    try:
        job = read_job_xml(str(xml_path))
    except Exception as exc:
        flash(f"Lecture XML impossible : {exc}", "danger")
        return None
    source_path = job.input_odb or job.input_gbr
    return {
        "job": job,
        "job_dict": asdict(job),
        "xml_path": xml_path,
        "project_xml": project_xml_path(job),
        "input_exists": bool(source_path and Path(source_path).exists()),
        "bottom_input_exists": bool(job.input_gbr_bottom and Path(job.input_gbr_bottom).exists()),
        "dxf_exists": _is_file(job.output_dxf),
        "dxf_bottom_exists": _is_file(job.output_dxf_bottom),
        "gerber_exists": _is_file(job.output_gerber),
        "gerber_bottom_exists": _is_file(job.output_gerber_bottom),
        "odb_exists": _is_file(job.output_odb),
        "input_name": job.source_name or (Path(source_path).name if source_path else ""),
        "bottom_input_name": job.source_bottom_name,
        "dxf_name": friendly_output_name(job.output_dxf, job_id),
        "dxf_bottom_name": friendly_output_name(job.output_dxf_bottom, job_id),
        "gerber_name": friendly_output_name(job.output_gerber, job_id),
        "gerber_bottom_name": friendly_output_name(job.output_gerber_bottom, job_id),
        "odb_name": friendly_output_name(job.output_odb, job_id),
        "warnings_count": len(job.warnings),
    }


def _is_file(value: str) -> bool:
    return bool(value and Path(value).is_file())


def friendly_output_name(value: str, job_id: str) -> str:
    if not value:
        return ""
    name, prefix = Path(value).name, f"{job_id}_"
    return name[len(prefix):] if name.startswith(prefix) else name


def save_job_upload(file, job_id: str, role: str, allowed: set[str]) -> tuple[str, str]:
    safe_name = secure_filename(file.filename) or f"{role}_{job_id}.gbr"
    if Path(safe_name).suffix.lower() not in allowed:
        raise ValueError(f"Extension invalide pour {role} : {', '.join(sorted(allowed))}")
    path = UPLOAD_DIR / f"{job_id}_{role}_{safe_name}"
    file.save(path)
    return str(path), safe_name


def save_gerber_sources(file, bottom_file, job_id: str) -> tuple[str, str, str, str]:
    """Accepte un Gerber Top (+ Bottom optionnel) ou un ZIP Top/Bottom."""
    filename = secure_filename(file.filename or "")
    if Path(filename).suffix.lower() == ".zip":
        archive = UPLOAD_DIR / f"{job_id}_{filename or 'paste.zip'}"
        file.save(archive)
        return _extract_paste_gerbers(archive, job_id)
    top_path, top_name = save_job_upload(file, job_id, "paste_top", ALLOWED_GERBER_EXT)
    if bottom_file and bottom_file.filename:
        bottom_path, bottom_name = save_job_upload(
            bottom_file, job_id, "paste_bottom", ALLOWED_GERBER_EXT
        )
    else:
        bottom_path = bottom_name = ""
    return top_path, top_name, bottom_path, bottom_name


def _extract_paste_gerbers(archive: Path, job_id: str) -> tuple[str, str, str, str]:
    with zipfile.ZipFile(archive) as zf:
        members = [
            info for info in zf.infolist()
            if not info.is_dir() and PurePosixPath(info.filename).suffix.lower() in ALLOWED_GERBER_EXT
        ]
        if not members:
            raise ValueError("Le ZIP ne contient aucun fichier Gerber reconnu")
        paste = [m for m in members if any(k in m.filename.lower() for k in ("paste", "cream", "gtp", "gbp"))] or members
        top = next((m for m in paste if any(k in m.filename.lower() for k in ("top", "f_paste", "gtp"))), paste[0])
        bottom = next((m for m in paste if m != top and any(k in m.filename.lower() for k in ("bottom", "b_paste", "gbp"))), None)

        def extract(info, role):
            name = secure_filename(PurePosixPath(info.filename).name) or f"{role}.gbr"
            target = UPLOAD_DIR / f"{job_id}_{role}_{name}"
            target.write_bytes(zf.read(info))
            return str(target), name

        top_path, top_name = extract(top, "paste_top")
        bottom_path, bottom_name = extract(bottom, "paste_bottom") if bottom else ("", "")
        return top_path, top_name, bottom_path, bottom_name


def choose_project_directory(current: str = "") -> str:
    """Affiche un sélecteur de dossier moderne basé sur l'Explorateur Windows."""
    if os.name != "nt":
        raise RuntimeError("la boîte de dialogue native est disponible uniquement sous Windows")
    env = os.environ.copy()
    env["STENCIL_PROJECT_DIR"] = current if current and Path(current).is_dir() else str(Path.home())
    script = (
        "Add-Type -AssemblyName System.Windows.Forms;"
        "$d=New-Object System.Windows.Forms.OpenFileDialog;"
        "$d.Title='Choisir le repertoire du projet stencil';"
        "$d.InitialDirectory=$env:STENCIL_PROJECT_DIR;"
        "$d.Filter='Dossier du projet|*.folder';"
        "$d.FileName='Selectionner ce dossier';"
        "$d.ValidateNames=$false;$d.CheckFileExists=$false;$d.CheckPathExists=$true;"
        "$d.AddExtension=$false;$d.AutoUpgradeEnabled=$true;"
        "if($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK){"
        "$selected=$d.FileName;"
        "if(-not [System.IO.Directory]::Exists($selected)){$selected=[System.IO.Path]::GetDirectoryName($selected)};"
        "[Console]::Write($selected)}"
    )
    return _run_dialog(script, env)


def choose_save_file_path(suggested_name: str, *, title: str, file_filter: str,
                          default_ext: str, initial_dir: str = "") -> str:
    if os.name != "nt":
        raise RuntimeError("la boîte de dialogue native est disponible uniquement sous Windows")
    directory = Path(initial_dir).expanduser() if initial_dir else Path.cwd()
    if not directory.is_dir():
        directory = Path.home()
    env = os.environ.copy()
    env.update({
        "STENCIL_DIALOG_DIR": str(directory.resolve()),
        "STENCIL_DIALOG_FILE": Path(suggested_name).name,
        "STENCIL_DIALOG_TITLE": title,
        "STENCIL_DIALOG_FILTER": file_filter,
        "STENCIL_DIALOG_EXT": default_ext,
    })
    script = (
        "Add-Type -AssemblyName System.Windows.Forms;"
        "$d=New-Object System.Windows.Forms.SaveFileDialog;"
        "$d.Title=$env:STENCIL_DIALOG_TITLE;$d.Filter=$env:STENCIL_DIALOG_FILTER;"
        "$d.DefaultExt=$env:STENCIL_DIALOG_EXT;$d.AddExtension=$true;"
        "$d.InitialDirectory=$env:STENCIL_DIALOG_DIR;$d.FileName=$env:STENCIL_DIALOG_FILE;"
        "if($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK){[Console]::Write($d.FileName)}"
    )
    return _run_dialog(script, env)


def _run_dialog(script: str, env: dict) -> str:
    completed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-STA", "-Command", script],
        capture_output=True, text=True, env=env, timeout=600,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if completed.returncode != 0:
        raise RuntimeError((completed.stderr or "erreur Windows inconnue").strip())
    return completed.stdout.strip()


def remove_workspace_file(value: str) -> None:
    if not value:
        return
    path, workspace = Path(value).resolve(), WORKSPACE.resolve()
    if path.is_relative_to(workspace) and path.is_file():
        path.unlink(missing_ok=True)
