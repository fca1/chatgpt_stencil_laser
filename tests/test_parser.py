from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import parse_gerber, apply_offset, validation_report, export_dxf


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
