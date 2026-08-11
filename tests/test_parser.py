from pathlib import Path
import sys
from types import SimpleNamespace
import zipfile
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dxf_export import export_dxf
from gerber_export import export_stencil_gerber
import pytest
from gerber_core import (
    EcStencilCompatibilityError,
    apply_offset,
    make_ecstencil_geometry,
    parse_gerber,
    validation_report,
)
from processor import run_job_xml
from xml_job import create_job_xml, read_job_xml, write_job_xml
import app as web_app
import dashboard_common as dashboard


def test_sample_parse_offset_export():
    text = Path(__file__).with_name('sample_solderpaste_top.gbr').read_text()
    parsed = parse_gerber(text)
    assert len(parsed.polygons) == 4
    reduced = apply_offset(parsed.polygons, -0.1)
    report = validation_report(reduced)
    assert report['all_closed']
    assert report['count'] == 4
    dxf = export_dxf(reduced)
    assert 'POLYLINE' in dxf
    assert '$INSUNITS' in dxf


def test_xml_roundtrip_and_batch(tmp_path):
    gbr = Path(__file__).with_name('sample_solderpaste_top.gbr')
    xml = tmp_path / 'job.xml'
    dxf = tmp_path / 'out.dxf'
    create_job_xml(str(xml), str(gbr), str(dxf), offset_mm=-0.1)
    job = read_job_xml(str(xml))
    assert job.offset_mm == -0.1
    done = run_job_xml(str(xml))
    assert Path(done.output_dxf).exists()
    assert done.report['all_closed']


def test_uploaded_fusion_solderpaste_pattern():
    gbr = Path(__file__).with_name('fusion_solderpaste_top.gbr')
    parsed = parse_gerber(gbr.read_text(encoding='utf-8', errors='replace'))
    assert len(parsed.polygons) >= 40
    reduced = apply_offset(parsed.polygons, -0.1)
    report = validation_report(reduced)
    assert report['all_closed']
    assert report['count'] == 44


def _write_ecstencil_board(tmp_path, drill_y2=60.0, drill_x=5.0, diameter=3.0):
    outline = tmp_path / 'outline.gbr'
    outline.write_text(
        'G04 PCB outline represented as filled board*\n'
        '%FSLAX24Y24*%\n%MOMM*%\n%ADD10R,100.000X80.000*%\n'
        'D10*\nX0500000Y0400000D03*\nM02*\n'
    )
    drill = tmp_path / 'holes.drl'
    drill.write_text(
        f'M48\nMETRIC,TZ\nT01C{diameter:.3f}\n%\nT01\n'
        f'X{drill_x:.3f}Y3.000\nX{drill_x:.3f}Y{drill_y2:.3f}\nM30\n'
    )
    return outline, drill


def test_ecstencil_adds_recommended_outline_and_d5_holes(tmp_path):
    outline, drill = _write_ecstencil_board(tmp_path)
    paste = parse_gerber(Path(__file__).with_name('sample_solderpaste_top.gbr').read_text()).polygons
    geometry, report = make_ecstencil_geometry(paste, str(outline), str(drill))

    assert report['ecstencil_compatible'] is True
    assert report['pcb_width_mm'] == 100.0
    assert report['pcb_height_mm'] == 80.0
    assert report['ecstencil_outline_width_mm'] == 197.5
    assert report['ecstencil_outline_height_mm'] == 120.0
    assert len(geometry) == len(paste) + 3
    assert geometry[0].bounds == pytest.approx((-49.0, -20.0, 148.5, 100.0))
    assert geometry[-2].centroid.x == pytest.approx(-30.0, abs=1e-3)
    assert geometry[-2].centroid.y == pytest.approx(3.0, abs=1e-3)
    assert geometry[-2].bounds[2] - geometry[-2].bounds[0] == pytest.approx(5.0, abs=1e-3)


def test_ecstencil_accepts_free_vertical_hole_positions(tmp_path):
    outline, drill = _write_ecstencil_board(tmp_path, drill_y2=77.0)
    _, report = make_ecstencil_geometry([], str(outline), str(drill))
    assert report['ecstencil_compatible'] is True


def test_ecstencil_accepts_diameter_3_1_inclusive(tmp_path):
    outline, drill = _write_ecstencil_board(tmp_path, diameter=3.1)
    _, report = make_ecstencil_geometry([], str(outline), str(drill))
    assert report['ecstencil_compatible'] is True


def test_ecstencil_rejects_diameter_above_3_1(tmp_path):
    outline, drill = _write_ecstencil_board(tmp_path, diameter=3.101)
    with pytest.raises(EcStencilCompatibilityError, match='Ø3,00–3,10'):
        make_ecstencil_geometry([], str(outline), str(drill))


def _write_custom_drill(tmp_path, tools_and_holes):
    drill = tmp_path / 'custom_holes.drl'
    lines = ['M48', 'METRIC,TZ']
    for tool, diameter, _ in tools_and_holes:
        lines.append(f'T{tool:02d}C{diameter:.3f}')
    lines.append('%')
    for tool, _, holes in tools_and_holes:
        lines.append(f'T{tool:02d}')
        lines.extend(f'X{x:.3f}Y{y:.3f}' for x, y in holes)
    lines.append('M30')
    drill.write_text('\n'.join(lines) + '\n')
    return drill


def test_ecstencil_prefers_3mm_pair_over_more_distant_3_1mm_pair(tmp_path):
    outline, _ = _write_ecstencil_board(tmp_path)
    drill = _write_custom_drill(tmp_path, [
        (1, 3.1, [(5, 3), (5, 77)]),
        (2, 3.0, [(6, 20), (6, 60)]),
    ])
    _, report = make_ecstencil_geometry([], str(outline), str(drill))
    assert report['ecstencil_source_holes'] == '(6.000, 20.000, Ø3.000); (6.000, 60.000, Ø3.000)'
    assert report['ecstencil_rotation_deg'] == 0


def test_ecstencil_chooses_farthest_pair_for_equal_diameters(tmp_path):
    outline, _ = _write_ecstencil_board(tmp_path)
    drill = _write_custom_drill(tmp_path, [(1, 3.0, [(5, 3), (5, 30), (5, 77)])])
    _, report = make_ecstencil_geometry([], str(outline), str(drill))
    assert report['ecstencil_source_holes'] == '(5.000, 3.000, Ø3.000); (5.000, 77.000, Ø3.000)'


def test_ecstencil_rotates_ccw_for_better_top_horizontal_pair(tmp_path):
    outline, _ = _write_ecstencil_board(tmp_path)
    drill = _write_custom_drill(tmp_path, [(1, 3.0, [
        (5, 10), (5, 60),       # paire verticale, écart 50 mm
        (3, 75), (97, 75),      # paire horizontale, écart 94 mm
    ])])
    geometry, report = make_ecstencil_geometry([], str(outline), str(drill))
    assert report['ecstencil_source_edge'] == 'superieur'
    assert report['ecstencil_rotation_deg'] == 90
    assert report['pcb_width_mm'] == 80.0
    assert report['pcb_height_mm'] == 100.0
    assert report['ecstencil_source_holes'] == '(3.000, 75.000, Ø3.000); (97.000, 75.000, Ø3.000)'
    assert report['ecstencil_pcb_holes'] == '(-75.000, 3.000); (-75.000, 97.000)'
    assert geometry[0].bounds == pytest.approx((-129.0, -20.0, 48.5, 120.0))
    assert geometry[-2].centroid.x == pytest.approx(-110.0, abs=1e-3)
    assert geometry[-2].centroid.y == pytest.approx(3.0, abs=1e-3)


def test_ecstencil_gerber_has_regions_outline_and_native_d5_flashes(tmp_path):
    outline, drill = _write_ecstencil_board(tmp_path)
    paste = parse_gerber(Path(__file__).with_name('sample_solderpaste_top.gbr').read_text()).polygons
    geometry, _ = make_ecstencil_geometry(paste, str(outline), str(drill))
    payload = export_stencil_gerber(
        geometry,
        outline_index=0,
        circle_indices=(len(geometry) - 2, len(geometry) - 1),
        side='Top',
    )
    parsed = parse_gerber(payload)
    assert '%TF.FileFunction,Paste,Top*%' in payload
    assert payload.count('D03*') == 2
    assert len(parsed.circular_flashes) == 2
    assert all(diameter == pytest.approx(5.0) for _, _, diameter in parsed.circular_flashes)
    assert not parsed.warnings


def test_gerber_regions_g36_g37_are_converted_to_polygons():
    parsed = parse_gerber(
        '%FSLAX24Y24*%\n%MOMM*%\nG36*\n'
        'X000000Y000000D02*\nX010000Y000000D01*\n'
        'X010000Y010000D01*\nX000000Y010000D01*\n'
        'X000000Y000000D01*\nG37*\nM02*\n'
    )
    assert len(parsed.polygons) == 1
    assert parsed.polygons[0].area == pytest.approx(1.0)


def test_ecstencil_explains_invalid_horizontal_hole_positions(tmp_path):
    outline, drill = _write_ecstencil_board(tmp_path, drill_x=20.0)
    with pytest.raises(EcStencilCompatibilityError, match='aucune paire.*bord supérieur'):
        make_ecstencil_geometry([], str(outline), str(drill))


def test_ecstencil_fields_roundtrip_in_xml(tmp_path):
    xml = tmp_path / 'job.xml'
    job = create_job_xml(str(xml), 'paste.gbr', 'out.dxf')
    job.ecstencil_enabled = True
    job.pcb_outline_gbr = 'outline.gbr'
    job.pcb_drill_file = 'holes.drl'
    job.output_gerber = 'ecStencilTop.gbr'
    job.output_gerber_bottom = 'ecStencilBottom.gbr'
    job.input_odb = 'source_odb.zip'
    job.output_odb = 'ecStencil_odb.zip'
    job.odb_paste_gerber_only = True
    job.output_dxf_bottom = 'ecStencilBottom.dxf'
    job.input_gbr_bottom = 'paste_bottom.gbr'
    job.source_bottom_name = 'paste_bottom.gbr'
    job.project_name = 'Stencil Demo'
    job.project_dir = 'C:/projects/stencil_demo'
    write_job_xml(str(xml), job)
    loaded = read_job_xml(str(xml))
    assert loaded.ecstencil_enabled is True
    assert loaded.pcb_outline_gbr == 'outline.gbr'
    assert loaded.pcb_drill_file == 'holes.drl'
    assert loaded.output_gerber == 'ecStencilTop.gbr'
    assert loaded.output_gerber_bottom == 'ecStencilBottom.gbr'
    assert loaded.input_odb == 'source_odb.zip'
    assert loaded.output_odb == 'ecStencil_odb.zip'
    assert loaded.odb_paste_gerber_only is True
    assert loaded.output_dxf_bottom == 'ecStencilBottom.dxf'
    assert loaded.input_gbr_bottom == 'paste_bottom.gbr'
    assert loaded.source_bottom_name == 'paste_bottom.gbr'
    assert loaded.project_name == 'Stencil Demo'
    assert loaded.project_dir == 'C:/projects/stencil_demo'


def test_ecstencil_batch_writes_native_gerber_output(tmp_path):
    outline, drill = _write_ecstencil_board(tmp_path)
    xml = tmp_path / 'job.xml'
    dxf = tmp_path / 'stencil.dxf'
    gerber = tmp_path / 'ecStencilTop.gbr'
    job = create_job_xml(
        str(xml),
        str(Path(__file__).with_name('sample_solderpaste_top.gbr')),
        str(dxf),
    )
    job.ecstencil_enabled = True
    job.pcb_outline_gbr = str(outline)
    job.pcb_drill_file = str(drill)
    job.output_gerber = str(gerber)
    write_job_xml(str(xml), job)
    done = run_job_xml(str(xml))
    assert dxf.exists()
    assert gerber.exists()
    assert read_job_xml(str(xml)).output_gerber == str(gerber)
    assert gerber.read_text(encoding='ascii').count('D03*') == 2
    assert done.report['ecstencil_compatible'] is True


def test_native_odb_output_dialog_returns_selected_zip(tmp_path, monkeypatch):
    selected = tmp_path / 'sortie ecStencil.zip'
    captured = {}

    def fake_run(command, **kwargs):
        captured.update(kwargs)
        return SimpleNamespace(returncode=0, stdout=str(selected), stderr='')

    monkeypatch.setattr(dashboard.subprocess, 'run', fake_run)
    result = web_app.choose_output_odb_path(str(tmp_path / 'initial.zip'))
    assert result == str(selected)
    assert captured['env']['STENCIL_DIALOG_DIR'] == str(tmp_path)
    assert captured['env']['STENCIL_DIALOG_FILE'] == 'initial.zip'


def test_project_directory_uses_modern_explorer_dialog(tmp_path, monkeypatch):
    selected = tmp_path / 'project'
    selected.mkdir()
    captured = {}

    def fake_run(command, **kwargs):
        captured['command'] = command
        captured.update(kwargs)
        return SimpleNamespace(returncode=0, stdout=str(selected), stderr='')

    monkeypatch.setattr(dashboard.subprocess, 'run', fake_run)
    result = dashboard.choose_project_directory(str(tmp_path))

    assert result == str(selected)
    script = captured['command'][-1]
    assert 'OpenFileDialog' in script
    assert 'FolderBrowserDialog' not in script
    assert '$d.AutoUpgradeEnabled=$true' in script
    assert captured['env']['STENCIL_PROJECT_DIR'] == str(tmp_path)


def test_save_dialog_copies_output_without_resetting_job(tmp_path, monkeypatch):
    workspace = tmp_path / 'workspace'
    uploads = workspace / 'uploads'
    jobs = workspace / 'jobs'
    exports = workspace / 'exports'
    for folder in (uploads, jobs, exports):
        folder.mkdir(parents=True)
    monkeypatch.setattr(dashboard, 'WORKSPACE', workspace)
    monkeypatch.setattr(dashboard, 'UPLOAD_DIR', uploads)
    monkeypatch.setattr(dashboard, 'JOB_DIR', jobs)
    monkeypatch.setattr(dashboard, 'EXPORT_DIR', exports)

    job_id = 'abc123'
    source = uploads / f'{job_id}_paste.gbr'
    output = exports / f'{job_id}_PasteTop.gbr'
    destination = tmp_path / 'saved' / 'PasteTop.gbr'
    source.write_text('source', encoding='ascii')
    output.write_text('GERBER DATA', encoding='ascii')
    job = create_job_xml(str(jobs / f'{job_id}.xml'), str(source), str(exports / 'unused.dxf'))
    job.output_gerber = str(output)
    job.source_name = 'paste.gbr'
    job.project_name = 'paste_project'
    job.project_dir = str(tmp_path / 'project')
    write_job_xml(str(jobs / f'{job_id}.xml'), job)
    monkeypatch.setattr(dashboard, 'choose_save_file_path', lambda *args, **kwargs: str(destination))

    client = web_app.create_app().test_client()
    response = client.post(f'/job/{job_id}/save/gerber_top')

    assert response.status_code == 302
    assert response.headers['Location'].endswith(f'?job={job_id}&tab=save')
    assert destination.read_text(encoding='ascii') == 'GERBER DATA'
    assert (jobs / f'{job_id}.xml').exists()
    assert source.exists() and output.exists()

    reset_response = client.post(f'/job/{job_id}/reset')
    assert reset_response.status_code == 302
    assert reset_response.headers['Location'].endswith('/?tab=sources')
    assert not (jobs / f'{job_id}.xml').exists()
    assert not source.exists() and not output.exists()
    assert destination.exists()


def test_project_xml_is_automatically_synchronized(tmp_path):
    internal = tmp_path / 'workspace' / 'job.xml'
    project_dir = tmp_path / 'customer_project'
    internal.parent.mkdir()
    job = create_job_xml(
        str(internal), str(Path(__file__).with_name('sample_solderpaste_top.gbr')),
        str(tmp_path / 'top.dxf'),
    )
    job.project_name = 'My Paste Project'
    job.project_dir = str(project_dir)
    job.offset_mm = -0.075

    dashboard.save_job_state(internal, job)

    project_xml = project_dir / 'My Paste Project.xml'
    assert project_xml.exists()
    loaded = read_job_xml(str(project_xml))
    assert loaded.project_name == 'My Paste Project'
    assert loaded.project_dir == str(project_dir)
    assert loaded.offset_mm == -0.075


def test_gerber_zip_detects_top_and_bottom_paste(tmp_path, monkeypatch):
    uploads = tmp_path / 'uploads'
    uploads.mkdir()
    monkeypatch.setattr(dashboard, 'UPLOAD_DIR', uploads)
    archive = tmp_path / 'paste.zip'
    sample = Path(__file__).with_name('sample_solderpaste_top.gbr').read_bytes()
    with zipfile.ZipFile(archive, 'w') as zf:
        zf.writestr('layers/board-F_Paste.gbr', sample)
        zf.writestr('layers/board-B_Paste.gbr', sample)

    top, top_name, bottom, bottom_name = dashboard._extract_paste_gerbers(archive, 'job42')

    assert Path(top).exists() and Path(bottom).exists()
    assert top_name == 'board-F_Paste.gbr'
    assert bottom_name == 'board-B_Paste.gbr'


def test_gerber_top_and_bottom_generate_two_paste_outputs(tmp_path):
    sample = Path(__file__).with_name('sample_solderpaste_top.gbr')
    xml = tmp_path / 'job.xml'
    job = create_job_xml(str(xml), str(sample), str(tmp_path / 'Top.dxf'))
    job.input_gbr_bottom = str(sample)
    job.output_dxf_bottom = str(tmp_path / 'Bottom.dxf')
    job.output_gerber = str(tmp_path / 'PasteTop.gbr')
    job.output_gerber_bottom = str(tmp_path / 'PasteBottom.gbr')
    write_job_xml(str(xml), job)

    done = run_job_xml(str(xml))

    assert Path(done.output_gerber).exists()
    assert Path(done.output_gerber_bottom).exists()
    assert '%TF.FileFunction,Paste,Top*%' in Path(done.output_gerber).read_text(encoding='ascii')
    assert '%TF.FileFunction,Paste,Bottom*%' in Path(done.output_gerber_bottom).read_text(encoding='ascii')
    assert done.report['top_paste_count'] == 4
    assert done.report['bottom_paste_count'] == 4
