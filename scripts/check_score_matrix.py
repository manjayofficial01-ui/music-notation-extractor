"""Verify all public template/key/meter combinations against a local MusicXML 4 XSD.

Download musicxml.xsd, xml.xsd and xlink.xsd from the W3C v4.0 schema folder
into one directory. Run with the project venv: python scripts/check_score_matrix.py <directory>
"""
from itertools import product
from pathlib import Path
import sys

from lxml import etree

from sc_engine.score_doc import build_timeline, validate_score_doc_strict
from sc_engine.score_ops import list_templates, template_doc
from sc_engine.score_xml import doc_to_musicxml
from sc_engine.theory import SUPPORTED_KEYS, SUPPORTED_METERS


def main(directory: Path) -> None:
    source = (directory / 'musicxml.xsd').read_bytes()
    # Resolve only the official imports locally, with all network access disabled.
    source = source.replace(b'http://www.musicxml.org/xsd/', b'')
    schema = etree.XMLSchema(etree.fromstring(
        source, etree.XMLParser(no_network=True, resolve_entities=False),
        base_url=(directory / 'musicxml.xsd').resolve().as_uri(),
    ))
    count = 0
    for template, meter, key in product(list_templates(), SUPPORTED_METERS, SUPPORTED_KEYS):
        try:
            doc = template_doc(template['id'], meter=meter, key=key)
            validate_score_doc_strict(doc)
            timeline = build_timeline(doc)
            assert bool(timeline['notes']) == template['has_starter']
            schema.assertValid(etree.fromstring(doc_to_musicxml(doc).encode()))
        except Exception as exc:
            raise RuntimeError(f"{template['id']}, {meter}, {key}: {exc}") from exc
        count += 1
    print(f'{count} valid documents, timelines and MusicXML exports')


if __name__ == '__main__':
    main(Path(sys.argv[1]))
