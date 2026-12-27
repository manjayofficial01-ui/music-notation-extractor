import csv
from xml.etree import ElementTree as ET

import numpy as np
import pytest
import soundfile as sf

from conftest import make_event, base_settings, constant_grid
from sc_engine import theory, timing, transcribe
from sc_engine.export import write_musicxml, write_timing_csv
from sc_engine.notation import build_score, clean_events
from sc_engine.schema import BeatGrid, NoteEvent, ScoreSettings
from sc_engine.score_doc import build_timeline, validate_score_doc_strict
from sc_engine.score_ops import template_doc, doc_from_score_map
from sc_engine.score_xml import doc_to_musicxml


def test_straight_sixteenths_remain_single_notes_in_studio():
    for meter in theory.SUPPORTED_METERS:
        for i in range(int(theory.meter_quarters(meter) * 4)):
            for triplets in [True, False]:
                assert theory.decompose_metric(i/4, .25, meter, allow_triplets=triplets) == [.25]
    build = build_score([make_event('a', 55, .5, .25)], constant_grid(), base_settings())
    assert len(build.score_map['written_notes']) == 1
    validate_score_doc_strict(doc_from_score_map(build.score_map))


def test_legacy_split_chain_recovers_one_sixteenth_without_editing_map():
    positions = [.5, .625, .65625, 2/3, .671875, .6875, .75]
    notes = [dict(measure=1, staff='LH', voice=1, pitch=55, spelled='G3', source_event_id='ev-1',
                  offset_in_measure_q=round(a, 4), q_len=round(b-a, 4),
                  tie='start' if i == 0 else 'stop' if i == 5 else 'continue')
             for i, (a,b) in enumerate(zip(positions, positions[1:]))]
    doc = doc_from_score_map({'written_notes': notes})
    validate_score_doc_strict(doc)
    assert notes[0]['q_len'] == .125
    restored = [n for v in doc['parts'][0]['measures'][0]['voices'] for n in v['notes'] if not n['rest']]
    assert [(n['source_event_id'], n['onset_q'], n['dur_q']) for n in restored] == [('ev-1', .5, .25)]


def test_musicxml_volume_never_exceeds_100_percent():
    doc = template_doc('lead_sheet')
    doc['parts'][0]['volume'] = 1.5
    assert ET.fromstring(doc_to_musicxml(doc)).findtext('.//volume') == '100'


def test_flat_key_chord_spelling_and_explicit_override():
    events = [make_event(str(p), p, 0, 4) for p in [61, 65, 68]]
    result = build_score(events, constant_grid(), base_settings(key='Db major'))
    assert result.score_map['chord_symbols'][0]['symbol'] == 'Db'
    custom = build_score(events, constant_grid(), base_settings(key='Db major', chord_overrides={'1':'C#'}))
    assert custom.score_map['chord_symbols'][0]['symbol'] == 'C#'


def test_all_tertian_stacks_preserve_midi_in_every_key():
    for key in theory.SUPPORTED_KEYS:
        for root in range(60, 72):
            for intervals, _ in theory._TERTIAN_TEMPLATES:
                chord = [root + i for i in intervals]
                for midi in chord:
                    spelled = theory.spell_midi_contextual(midi, key, chord_midis=chord)
                    assert theory.spelled_to_parts(spelled)[3] == midi


@pytest.mark.parametrize('rest_index', [0,1,2])
def test_tuplet_with_rest_keeps_bracket(rest_index):
    doc = template_doc('solo_melody', measures=1)
    voice = doc['parts'][0]['measures'][0]['voices'][0]
    voice['notes'] = [dict(onset_q=i/3, dur_q=1/3, rest=i == rest_index,
                           pitch=None if i == rest_index else 60, spelled='C4') for i in range(3)]
    xml = ET.fromstring(doc_to_musicxml(doc))
    notes = xml.findall('.//note')
    assert len(xml.findall('.//time-modification')) == 3
    assert notes[0].find('notations/tuplet[@type="start"]') is not None
    assert notes[2].find('notations/tuplet[@type="stop"]') is not None


def test_piano_release_uses_evidence_and_preserves_originals(tmp_path):
    sr = 22050
    t = np.arange(sr * 3) / sr
    path = tmp_path / 'notes.wav'
    env = sum((t >= start) * np.exp(-np.maximum(t - end, 0) / .045)
              for start, end in [(.1, .44), (.75, 1.24), (1.65, 2.9)])
    sf.write(path, .5 * np.sin(t * 2 * np.pi * 440) * env, sr)
    src = [NoteEvent(str(i), 69, on, off) for i, (on, off) in enumerate([(.1, .56), (.75, 1.02), (1.65, 2.15)])]
    result = transcribe.refine_piano_offsets(path, src, 58)
    # Sustained-note extension also tracks note 2 (real end 2.9s, model ended early at 2.15s).
    assert [e.offset for e in result] == pytest.approx([.44, 1.24, 2.9], abs=.04)
    assert [e.offset for e in src] == [.56, 1.02, 2.15]
    assert [(e.id, e.onset, e.pitch) for e in src] == [(e.id, e.onset, e.pitch) for e in result]
    sf.write(path, np.zeros(sr * 3), sr)
    assert transcribe.refine_piano_offsets(path, src, 58) == src


def test_manual_correction_survives_duplicate_cleanup():
    user = make_event('edit', 60, .02, 1, edited=True)
    kept, removed = clean_events([make_event('model', 60, 0, 1), user], ScoreSettings())
    assert kept == [user] and removed[0]['event_id'] == 'model'


def test_all_meters_and_fractional_bar_csv(tmp_path):
    beats = [i * .5 for i in range(26)]
    for meter in theory.SUPPORTED_METERS:
        down = timing.bar_starts(beats, meter)
        assert down[1] == pytest.approx(theory.meter_quarters(meter) / 2)
    grid = BeatGrid('audio', 120, beats, [0, 1.25, 2.5, 3.75, 5, 6.25, 7.5, 8.75, 10, 11.25, 12.5], '5/8')
    path = tmp_path / 'timing.csv'
    write_timing_csv(grid, path)
    rows = list(csv.DictReader(path.read_text().splitlines()))
    assert [(row['time_sec'], row['measure'], row['is_downbeat']) for row in rows[3:5]] == [
        ('1.25', '2', 'true'), ('1.5', '2', 'false')]


def test_meter_estimate_flags_competing_accents():
    beats = [i * timing.HOP * 10 / timing.SR for i in range(48)]
    env = np.zeros(480)
    env[::30] += 1
    env[::40] += 1
    assert timing._estimate_meter(env, beats)[2]


def test_bass_pattern_requires_consistent_bar_recurrence():
    beats = [i / 2 for i in range(24)]
    bass = [make_event(str(i), 43, i, 1) for i in range(1, 24, 3)]
    assert timing.bass_meter(bass, beats) == ('3/4', 1)
    assert timing.bass_meter(bass[:2], beats) is None
    assert timing.bass_meter([make_event(str(i), 43, i, 1) for i in range(24)], beats) is None


def test_pickup_beam_and_metronome_are_aligned_at_bar_end():
    doc = template_doc('meter_study', meter='4/4', measures=1, tempo=120)
    m = doc['parts'][0]['measures'][0]
    m.update(pickup=True, length_q=1.5)
    m['voices'][0]['notes'] = m['voices'][0]['notes'][:3]
    timeline = build_timeline(doc)
    assert timeline['measures'][0]['pulse_times'] == [.25]
    assert timeline['notes'][0]['beat_strength'] < timeline['notes'][1]['beat_strength']
    root = ET.fromstring(doc_to_musicxml(doc))
    assert [n.findtext('beam') for n in root.findall('.//note')] == [None,'begin','end']


def test_lead_sheet_chord_roots_follow_key_and_mode():
    doc = template_doc('lead_sheet', key='Eb minor', meter='3/4')
    assert [m['chords'][0]['symbol'] for m in doc['parts'][0]['measures'][:4]] == ['Ebm','Abm','Bb7','Ebm']
    assert doc['engraving_style']['preset'] == 'lead_sheet'
    assert len(ET.fromstring(doc_to_musicxml(doc)).findall('.//harmony')) == 4


@pytest.mark.parametrize('meter,groups', [('5/8', [2, 3]), ('7/8', [2, 2, 3]), ('6/8', [3, 3])])
def test_written_rhythm_and_audio_writer_agree(tmp_path, meter, groups):
    expected = sum((['begin'] + ['continue'] * (n - 2) + ['end'] for n in groups), [])
    doc = template_doc('meter_study', meter=meter, measures=1)
    validate_score_doc_strict(doc)
    xml = ET.fromstring(doc_to_musicxml(doc))
    assert [b.text for b in xml.findall('.//beam')] == expected
    strengths = [e['beat_strength'] for e in build_timeline(doc)['notes']]
    assert strengths[0] > strengths[groups[0]] > strengths[1]
    events = [make_event(f'n{i}', 72+i, .5*i, .5) for i in range(sum(groups))]
    build = build_score(events, constant_grid(meter=meter), base_settings(time_signature=meter, key='A minor'))
    root = ET.parse(write_musicxml(build, tmp_path/'test.musicxml'))
    assert [b.text for b in root.findall('.//beam')] == expected
    assert root.findtext('.//key/mode') == 'minor'


def test_asymmetric_boundaries_are_visible_in_ties_and_rests():
    assert theory.decompose_metric(.5, 1, '5/8') == [.5, .5]
    assert theory.decompose_metric(0, 3.5, '7/8') == [1, 1, 1.5]
    assert theory.decompose_metric(0, 3.5, '7/8', for_rest=True) == [3.5]


@pytest.mark.parametrize('meter', theory.SUPPORTED_METERS)
def test_scale_never_skips_degrees_when_rebarred(meter):
    doc = template_doc('practice_scales', key='Eb minor', meter=meter)
    validate_score_doc_strict(doc)
    asc = [63, 65, 66, 68, 70, 71, 73, 75]
    assert [n['pitch'] for n in build_timeline(doc)['notes']] == asc + asc[::-1]
    assert 'Cb5' in {n.get('spelled') for m in doc['parts'][0]['measures'] for n in m['voices'][0]['notes']}
