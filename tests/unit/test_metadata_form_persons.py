import json
from pathlib import Path

from psi_export_rebuilder.reporting.metadata_form import write_metadata_helper_page


def test_metadata_helper_uses_structured_person_cards_and_multivalue_arrays(tmp_path: Path):
    payload = {
        'bundle': {}, 'investigation': {}, 'study': {},
        'persons': [{
            'personName': {'value': 'A', 'label': 'Person name', 'definition': '', 'example': '', 'format': 'Name', 'cardinality': '1'},
            'personEmail': {'value': '', 'label': 'Person email', 'definition': '', 'example': '', 'format': 'Email', 'cardinality': '0-1'},
            'personId': {'value': '', 'label': 'Person ID', 'definition': '', 'example': '', 'format': 'ID', 'cardinality': '0-1'},
            'personRole': {'value': ['author', 'data submitter'], 'label': 'Person role', 'definition': '', 'example': '', 'format': 'text', 'cardinality': '1+'},
            'personAffiliation': {'value': ['Institute A'], 'label': 'Person affiliation', 'definition': '', 'example': '', 'format': 'text', 'cardinality': '1+'},
        }],
    }
    source = tmp_path / 'dataset_metadata_template.json'
    source.write_text(json.dumps(payload), encoding='utf-8')
    html = write_metadata_helper_page(dataset_template_json=source).read_text(encoding='utf-8')
    assert 'one card per person' in html
    assert 'one value per line' in html
    assert 'parallel semicolon lists' in html
    assert 'splitSemicolon' not in html
