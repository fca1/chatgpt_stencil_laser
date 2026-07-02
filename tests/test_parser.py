from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dxf_export import export_dxf
from gerber_core import apply_offset, parse_gerber, validation_report
from processor import run_job_xml
from xml_job import create_job_xml, read_job_xml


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
