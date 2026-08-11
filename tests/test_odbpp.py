import io
import zipfile
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from odbpp import OdbError, _path, _text, parse_features, process_odb_archive, read_odb_archive
from processor import run_odb_job
from xml_job import GerberJob, read_job_xml


MATRIX = """STEP {
COL=1
NAME=PCB
}
LAYER {
ROW=1
CONTEXT=BOARD
TYPE=SOLDER_PASTE
NAME=paste_top
POLARITY=POSITIVE
}
LAYER {
ROW=2
CONTEXT=BOARD
TYPE=SOLDER_PASTE
NAME=paste_bottom
POLARITY=POSITIVE
}
LAYER {
ROW=3
CONTEXT=BOARD
TYPE=DRILL
NAME=through_hole
POLARITY=POSITIVE
}
"""

PROFILE = """UNITS=MM
F 1
S P 0
OB 0 0 I
OS 0 80
OS 100 80
OS 100 0
OS 0 0
OE
SE
"""

TOP = """UNITS=MM
ID=101
F 2
$0 rect2000x1000
P 20 20 0 P 0 0
P 40 40 0 P 0 0
"""

BOTTOM = """UNITS=MM
ID=102
F 1
S P 0
OB 10 10 I
OS 10 12
OS 12 12
OS 12 10
OS 10 10
OE
SE
"""

DRILL = """UNITS=MM
F 2
$0 r3100
P 3 75 0 P 0 0
P 97 75 0 P 0 0
"""


def _odb_payload():
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w', zipfile.ZIP_DEFLATED) as archive:
        directory = zipfile.ZipInfo('demo/')
        directory.create_system = 0
        directory.external_attr = 0x10
        archive.writestr(directory, b'')
        archive.writestr('demo/matrix/matrix', MATRIX)
        archive.writestr('demo/steps/pcb/profile', PROFILE)
        archive.writestr('demo/steps/pcb/layers/paste_top/features', TOP)
        archive.writestr('demo/steps/pcb/layers/paste_bottom/features', BOTTOM)
        archive.writestr('demo/steps/pcb/layers/through_hole/features', DRILL)
        archive.writestr('demo/misc/info', 'UNCHANGED')
        # Les exports KiCad utilisent external_attr=0 pour les fichiers.
        archive.filelist[-1].external_attr = 0
    return stream.getvalue()


def test_odb_ecstencil_replaces_only_paste_features(tmp_path):
    source = tmp_path / 'input.zip'
    output = tmp_path / 'output.zip'
    source.write_bytes(_odb_payload())
    reports, _, nested = process_odb_archive(str(source), str(output), -0.1, True)

    assert nested == ''
    assert reports['top']['ecstencil_compatible'] is True
    assert reports['top']['ecstencil_rotation_deg'] == 90
    result = read_odb_archive(str(output))
    assert _text(result, _path(result, 'misc/info')) == 'UNCHANGED'
    for layer in ('paste_top', 'paste_bottom'):
        features = _text(result, _path(result, f'steps/pcb/layers/{layer}/features'))
        parsed = parse_features(features)
        assert '$1 r5000' in features
        assert f'ID={101 if layer == "paste_top" else 102}' in features
        assert len([pad for pad in parsed.circular_pads if pad[2] == 5.0]) == 2


def test_odb_preserves_zip_entries_and_surface_winding(tmp_path):
    source = tmp_path / 'input.zip'
    output = tmp_path / 'output.zip'
    source.write_bytes(_odb_payload())
    process_odb_archive(str(source), str(output), 0, True)

    with zipfile.ZipFile(source) as original, zipfile.ZipFile(output) as result:
        assert [item.filename for item in result.infolist()] == [item.filename for item in original.infolist()]
        for before, after in zip(original.infolist(), result.infolist()):
            assert after.create_system == before.create_system
            assert after.external_attr == before.external_attr
            assert after.date_time == before.date_time
        assert original.getinfo('demo/misc/info').external_attr == 0
        assert result.getinfo('demo/misc/info').external_attr == 0

    odb = read_odb_archive(str(output))
    features = _text(odb, _path(odb, 'steps/pcb/layers/paste_top/features'))
    current_kind = None
    current_points = []
    for line in features.splitlines():
        parts = line.split()
        if parts[:1] == ['OB']:
            current_points = [(float(parts[1]), float(parts[2]))]
            current_kind = parts[3]
        elif parts[:1] == ['OS']:
            current_points.append((float(parts[1]), float(parts[2])))
        elif parts[:1] == ['OE']:
            area2 = sum(
                x1 * y2 - x2 * y1
                for (x1, y1), (x2, y2) in zip(current_points, current_points[1:] + current_points[:1])
            )
            assert area2 < 0 if current_kind == 'I' else area2 > 0


def test_odb_without_ecstencil_still_applies_pad_offset(tmp_path):
    source = tmp_path / 'input.zip'
    output = tmp_path / 'output.zip'
    source.write_bytes(_odb_payload())
    original_area = sum(polygon.area for polygon in parse_features(TOP).polygons)
    process_odb_archive(str(source), str(output), -0.1, False)
    result = read_odb_archive(str(output))
    features = parse_features(_text(result, _path(result, 'steps/pcb/layers/paste_top/features')))
    assert sum(polygon.area for polygon in features.polygons) < original_area
    assert not features.circular_pads


def test_nested_odb_archive_is_detected(tmp_path):
    outer = tmp_path / 'cam_package.zip'
    output = tmp_path / 'cam_package_output.zip'
    with zipfile.ZipFile(outer, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('CAMOutputs/ODBFiles/demo.zip', _odb_payload())
        archive.writestr('CAMOutputs/readme.txt', 'package')
        archive.writestr('CAMOutputs/GerberFiles/solderpaste_top.gbr', 'OLD TOP')
        archive.writestr('CAMOutputs/GerberFiles/solderpaste_bottom.gbr', 'OLD BOTTOM')
    odb = read_odb_archive(str(outer))
    assert odb.root == 'demo'
    assert odb.source_member == 'CAMOutputs/ODBFiles/demo.zip'
    process_odb_archive(str(outer), str(output), 0, True)
    with zipfile.ZipFile(output) as result:
        assert result.read('CAMOutputs/readme.txt') == b'package'
        assert b'%TF.FileFunction,Paste,Top*%' in result.read('CAMOutputs/GerberFiles/solderpaste_top.gbr')
        assert b'%TF.FileFunction,Paste,Bottom*%' in result.read('CAMOutputs/GerberFiles/solderpaste_bottom.gbr')
        with zipfile.ZipFile(io.BytesIO(result.read('CAMOutputs/ODBFiles/demo.zip'))) as inner:
            assert 'demo/matrix/matrix' in inner.namelist()
    regenerated = read_odb_archive(str(output))
    assert regenerated.source_member == 'CAMOutputs/ODBFiles/demo.zip'


def test_odb_job_generates_top_and_bottom_dxf_and_records_them_in_xml(tmp_path):
    source = tmp_path / 'input.zip'
    output = tmp_path / 'output.zip'
    xml = tmp_path / 'job.xml'
    source.write_bytes(_odb_payload())
    job = GerberJob(input_odb=str(source), output_odb=str(output), ecstencil_enabled=True)
    done = run_odb_job(job, str(xml))

    assert Path(done.output_dxf).exists()
    assert Path(done.output_dxf_bottom).exists()
    assert Path(done.output_gerber).exists()
    assert Path(done.output_gerber_bottom).exists()
    assert '%TF.FileFunction,Paste,Top*%' in Path(done.output_gerber).read_text(encoding='ascii')
    assert '%TF.FileFunction,Paste,Bottom*%' in Path(done.output_gerber_bottom).read_text(encoding='ascii')
    assert 'POLYLINE' in Path(done.output_dxf).read_text(encoding='ascii')
    saved = read_job_xml(str(xml))
    assert saved.output_dxf == done.output_dxf
    assert saved.output_dxf_bottom == done.output_dxf_bottom


def test_odb_job_can_generate_only_top_and_bottom_paste_gerbers(tmp_path):
    source = tmp_path / 'input.zip'
    output_odb = tmp_path / 'must_not_exist.zip'
    top_dxf = tmp_path / 'must_not_exist_top.dxf'
    bottom_dxf = tmp_path / 'must_not_exist_bottom.dxf'
    top = tmp_path / 'ecStencilTop.gbr'
    bottom = tmp_path / 'ecStencilBottom.gbr'
    xml = tmp_path / 'job.xml'
    source.write_bytes(_odb_payload())
    job = GerberJob(
        input_odb=str(source), output_odb=str(output_odb),
        output_dxf=str(top_dxf), output_dxf_bottom=str(bottom_dxf),
        output_gerber=str(top), output_gerber_bottom=str(bottom),
        ecstencil_enabled=True, odb_paste_gerber_only=True,
    )
    done = run_odb_job(job, str(xml))

    assert not output_odb.exists()
    assert not top_dxf.exists() and not bottom_dxf.exists()
    assert top.exists() and bottom.exists()
    assert '%TF.FileFunction,Paste,Top*%' in top.read_text(encoding='ascii')
    assert '%TF.FileFunction,Paste,Bottom*%' in bottom.read_text(encoding='ascii')
    assert top.read_text(encoding='ascii').count('D03*') == 2
    assert bottom.read_text(encoding='ascii').count('D03*') == 2
    saved = read_job_xml(str(xml))
    assert saved.odb_paste_gerber_only is True
    assert saved.output_gerber == done.output_gerber
    assert saved.output_gerber_bottom == done.output_gerber_bottom


def test_ecstencil_archive_cannot_be_transformed_twice(tmp_path):
    source = tmp_path / 'input.zip'
    first = tmp_path / 'first.zip'
    second = tmp_path / 'second.zip'
    source.write_bytes(_odb_payload())
    process_odb_archive(str(source), str(first), 0, True)

    with pytest.raises(OdbError, match='déjà un stencil ecStencil.*seconde rotation'):
        process_odb_archive(str(first), str(second), 0, True)
    assert not second.exists()
