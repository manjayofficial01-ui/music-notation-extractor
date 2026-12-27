from __future__ import annotations

import mido
import pytest

from sc_engine import score_ops
from sc_engine.score_doc import build_timeline, spell_midi, write_score_doc_midi


def _notes_on_part(doc, part_id):
    return sorted(
        [n for n in build_timeline(doc)["notes"] if n["part"] == part_id],
        key=lambda n: (n["q_on"], n["pitch"]),
    )


def _solo_doc(measures=2, bpm=120, meter="4/4"):
    doc = score_ops.template_doc("solo_melody", measures=measures, title="Playback test")
    doc["tempo"] = bpm
    if meter != "4/4":
        doc = score_ops.apply_op(doc, {"op": "set_time_signature", "measure": 1, "meter": meter})
    return doc


def _clear_and_fill(doc, part_idx, measure_idx, pitches):
    part = doc["parts"][part_idx]
    m = part["measures"][measure_idx]
    voice = m["voices"][0]
    voice["notes"] = []
    step = m["length_q"] / len(pitches)
    for i, p in enumerate(pitches):
        voice["notes"].append({
            "id": f"t-p{part_idx}-m{measure_idx}-{i}",
            "rest": False,
            "onset_q": round(i * step, 4),
            "dur_q": round(step, 4),
            "pitch": p,
            "spelled": spell_midi(p),
            "accidental": None,
            "tie": None,
            "articulations": [],
            "lyric": "",
            "velocity": None,
            "source": "user",
            "source_event_id": None,
            "edited": True,
        })
    return score_ops.apply_op(doc, {"op": "set_metadata", "title": doc.get("title") or "Playback test"})


# ---------------------------------------------------------------------------
# Fermata clock holds
# ---------------------------------------------------------------------------

def test_fermata_hold_shifts_following_clock_without_overlap():
    doc = _solo_doc(measures=2, bpm=120)
    doc = _clear_and_fill(doc, 0, 0, [60, 62, 64, 65])
    doc = _clear_and_fill(doc, 0, 1, [67, 69, 71, 72])
    first_id = doc["parts"][0]["measures"][0]["voices"][0]["notes"][0]["id"]
    doc = score_ops.apply_op(doc, {"op": "toggle_articulation", "note_id": first_id, "articulation": "fermata"})

    plain = _solo_doc(measures=2, bpm=120)
    plain = _clear_and_fill(plain, 0, 0, [60, 62, 64, 65])
    plain = _clear_and_fill(plain, 0, 1, [67, 69, 71, 72])

    t_plain = build_timeline(plain)
    t = build_timeline(doc)
    assert len(t["fermata_holds"]) == 1
    hold_sec = t["fermata_holds"][0]["sec"]
    assert hold_sec > 0.5  # longer than an unheld quarter beat at 120 BPM

    ns = _notes_on_part(doc, doc["parts"][0]["id"])
    fermata = next(n for n in ns if "fermata" in n["articulations"])
    later = [n for n in ns if n["q_on"] > fermata["q_on"] + 1e-4]
    next_note = min(later, key=lambda n: n["q_on"])
    assert fermata["offset_sec"] < next_note["onset_sec"], "held fermata must release before next attack"
    assert next_note["onset_sec"] - fermata["offset_sec"] == pytest.approx(0.05, abs=1e-4)

    # Every later note and measure boundary shifts by exactly the hold duration.
    for n_plain in t_plain["notes"]:
        match = next(n for n in ns if n["measure_number"] == n_plain["measure_number"] and abs(n["q_on"] - n_plain["q_on"]) < 1e-4 and n["pitch"] == n_plain["pitch"])
        expected_shift = hold_sec if n_plain["q_on"] >= t["fermata_holds"][0]["q"] - 1e-4 else 0.0
        assert match["onset_sec"] - n_plain["onset_sec"] == pytest.approx(expected_shift, abs=1e-3)
    assert t["measures"][1]["start_sec"] - t_plain["measures"][1]["start_sec"] == pytest.approx(hold_sec, abs=1e-3)
    assert t["measures"][0]["end_sec"] - t_plain["measures"][0]["end_sec"] == pytest.approx(hold_sec, abs=1e-3)
    assert t["duration_sec"] - t_plain["duration_sec"] == pytest.approx(hold_sec, abs=1e-3)


def test_chord_mate_fermatas_create_single_hold_and_repeats_shift_per_pass():
    doc = score_ops.template_doc("blank_piano", measures=1, title="Fermata repeat")
    doc["tempo"] = 100
    doc = score_ops.apply_op(doc, {"op": "set_repeat", "measure": 1, "repeat_end": 2})
    doc = score_ops.apply_op(doc, {"op": "add_note", "measure": 1, "staff": 0, "onset_q": 0, "dur_q": 2, "pitch": 60})
    doc = score_ops.apply_op(doc, {"op": "add_note", "measure": 1, "staff": 0, "onset_q": 0, "dur_q": 2, "pitch": 64, "chord": True})
    doc = score_ops.apply_op(doc, {"op": "add_note", "measure": 1, "staff": 0, "onset_q": 2, "dur_q": 2, "pitch": 67})
    m = doc["parts"][0]["measures"][0]
    for v in m["voices"]:
        for n in v["notes"]:
            if not n.get("rest") and n["onset_q"] == 0:
                n["articulations"] = ["fermata"]
    t = build_timeline(doc, expand_repeats=True)
    # Two passes x one beat-position (chord mates deduped) = 2 holds, not 4.
    assert len(t["fermata_holds"]) == 2
    ns = t["notes"]
    pass0_end = max(n["offset_sec"] for n in ns if n["pass"] == 0 and "fermata" in n["articulations"])
    pass1_start = min(n["onset_sec"] for n in ns if n["pass"] == 1)
    assert pass1_start >= pass0_end


# ---------------------------------------------------------------------------
# Articulations, dynamics ramps, slurs, metric accent
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "art,dur_ratio,vel_delta",
    [
        ("staccato", 0.5, 0),
        ("tenuto", 0.98, 4),
        ("marcato", 0.82, 16),
        ("accent", 1.0, 14),
    ],
)
def test_articulation_duration_and_velocity(art, dur_ratio, vel_delta):
    doc = _solo_doc(measures=1, bpm=120)
    doc = _clear_and_fill(doc, 0, 0, [60, 62, 64, 65])
    nid = doc["parts"][0]["measures"][0]["voices"][0]["notes"][0]["id"]
    doc = score_ops.apply_op(doc, {"op": "toggle_articulation", "note_id": nid, "articulation": art})
    ns = _notes_on_part(doc, doc["parts"][0]["id"])
    a, b = ns[0], ns[1]
    assert b["dur_sec"] == pytest.approx(0.5, abs=1e-3)
    assert a["dur_sec"] == pytest.approx(0.5 * dur_ratio, abs=1e-3)
    assert a["velocity"] - b["velocity"] == vel_delta


def test_slur_flags_and_continuation_velocity_softening():
    doc = _solo_doc(measures=1, bpm=120)
    doc = _clear_and_fill(doc, 0, 0, [60, 64, 67, 72])
    v = doc["parts"][0]["measures"][0]["voices"][0]
    id0, id1, id3 = v["notes"][0]["id"], v["notes"][1]["id"], v["notes"][3]["id"]
    doc = score_ops.apply_op(doc, {"op": "add_slur", "part": doc["parts"][0]["id"], "from": id0, "to": id1})
    doc = score_ops.apply_op(doc, {"op": "add_slur", "part": doc["parts"][0]["id"], "from": id1, "to": id3})
    ns = _notes_on_part(doc, doc["parts"][0]["id"])
    assert ns[0]["slur_to_next"] is True and ns[0]["slur_from_prev"] is False
    assert ns[1]["slur_from_prev"] is True and ns[1]["slur_to_next"] is True  # chained slur starts here, target has a gap
    assert ns[1]["velocity"] < ns[0]["velocity"]
    # Slur to non-adjacent note sets slur_to_next on source, not slur_from_prev on target.
    assert ns[3]["slur_from_prev"] is False


def test_crescendo_and_dim_text_directions_shape_velocity():
    base = _solo_doc(measures=2, bpm=120)
    plain = _clear_and_fill(base, 0, 0, [60, 62, 64, 65])
    plain = _clear_and_fill(plain, 0, 1, [67, 69, 71, 72])

    cresc = score_ops.apply_op(plain, {"op": "add_direction", "part": plain["parts"][0]["id"], "measure": 1, "beat": 0, "text": "cresc."})
    ns_c = _notes_on_part(cresc, cresc["parts"][0]["id"])
    vels = [n["velocity"] for n in ns_c]
    assert vels[0] < vels[3] < vels[-1], f"crescendo velocities should rise, got {vels}"

    dim = score_ops.apply_op(plain, {"op": "add_direction", "part": plain["parts"][0]["id"], "measure": 1, "beat": 0, "text": "dim."})
    vels_d = [n["velocity"] for n in _notes_on_part(dim, dim["parts"][0]["id"])]
    assert vels_d[0] > vels_d[3] > vels_d[-1], f"diminuendo velocities should fall, got {vels_d}"

    # Explicit later dynamic mark overrides the ramp target.
    override = score_ops.apply_op(cresc, {"op": "add_dynamic", "part": cresc["parts"][0]["id"], "measure": 1, "beat": 2, "mark": "pp"})
    vels_o = [n["velocity"] for n in _notes_on_part(override, override["parts"][0]["id"])]
    assert vels_o[-1] == 38  # DYNAMIC_VELOCITY['pp']


def test_tempo_words_rit_accel_a_tempo_shape_measure_durations():
    base = _solo_doc(measures=3, bpm=120)
    plain = base
    for m in range(3):
        plain = _clear_and_fill(plain, 0, m, [60, 62, 64, 65])
    t_plain = build_timeline(plain)
    plain_dur0 = t_plain["measures"][0]["end_sec"] - t_plain["measures"][0]["start_sec"]

    rit = score_ops.apply_op(plain, {"op": "add_direction", "part": plain["parts"][0]["id"], "measure": 1, "beat": 0, "text": "rit."})
    t_rit = build_timeline(rit)
    rit_dur0 = t_rit["measures"][0]["end_sec"] - t_rit["measures"][0]["start_sec"]
    assert rit_dur0 > plain_dur0 + 0.15
    assert t_rit["duration_sec"] > t_plain["duration_sec"] + 0.15

    atempo = score_ops.apply_op(rit, {"op": "add_direction", "part": rit["parts"][0]["id"], "measure": 2, "beat": 0, "text": "a tempo"})
    t_at = build_timeline(atempo)
    m2_dur = t_at["measures"][1]["end_sec"] - t_at["measures"][1]["start_sec"]
    # Measure 2 starts back at default 120 BPM and has no rit trigger of its own.
    assert m2_dur == pytest.approx(plain_dur0, rel=0.02)

    accel = score_ops.apply_op(plain, {"op": "add_direction", "part": plain["parts"][0]["id"], "measure": 1, "beat": 0, "text": "accel."})
    t_ac = build_timeline(accel)
    ac_dur0 = t_ac["measures"][0]["end_sec"] - t_ac["measures"][0]["start_sec"]
    assert ac_dur0 < plain_dur0 - 0.1


def test_metric_beat_strength_and_timeline_fields():
    doc = _solo_doc(measures=1, bpm=120, meter="4/4")
    # Eighth-note grid to inspect offbeats: use direct note construction then normalize.
    m = doc["parts"][0]["measures"][0]
    v = m["voices"][0]
    v["notes"] = []
    for i in range(8):
        v["notes"].append({
            "id": f"e-{i}", "rest": False, "onset_q": i * 0.5, "dur_q": 0.5, "pitch": 60 + i,
            "spelled": spell_midi(60 + i), "accidental": None, "tie": None, "articulations": [], "lyric": "",
            "velocity": None, "source": "user", "source_event_id": None, "edited": True,
        })
    doc = score_ops.apply_op(doc, {"op": "set_part", "part": doc["parts"][0]["id"], "patch": {"pan": -0.4}})
    t = build_timeline(doc)
    ns = sorted(t["notes"], key=lambda n: n["q_on"])
    assert ns[0]["beat_strength"] == pytest.approx(1.0)
    assert ns[1]["beat_strength"] == pytest.approx(0.43)
    assert ns[2]["beat_strength"] == pytest.approx(0.62)
    assert ns[4]["beat_strength"] == pytest.approx(0.74)
    assert ns[0]["pan"] == pytest.approx(-0.4)
    assert ns[0]["program"] == doc["parts"][0]["program"]
    assert "part_index" in ns[0] and "instrument" in ns[0] and "articulations" in ns[0]
    assert t["pedal_suggested"] is True

    six_eight = _solo_doc(measures=1, bpm=120, meter="6/8")
    mm = six_eight["parts"][0]["measures"][0]
    mm["voices"][0]["notes"] = []
    for i in range(6):
        mm["voices"][0]["notes"].append({
            "id": f"s-{i}", "rest": False, "onset_q": i * 0.5, "dur_q": 0.5, "pitch": 60 + i,
            "spelled": spell_midi(60 + i), "accidental": None, "tie": None, "articulations": [], "lyric": "",
            "velocity": None, "source": "user", "source_event_id": None, "edited": True,
        })
    ns68 = sorted(build_timeline(six_eight)["notes"], key=lambda n: n["q_on"])
    assert ns68[0]["beat_strength"] == pytest.approx(1.0)
    assert ns68[3]["beat_strength"] == pytest.approx(0.78)


# ---------------------------------------------------------------------------
# MIDI serialization: channels, percussion, mutes, program/pan
# ---------------------------------------------------------------------------

def test_midi_multichannel_drum_channel_and_mute_cc7(tmp_path):
    doc = score_ops.template_doc("string_quartet", measures=1, title="MIDI channels")
    # Ensure at least 2 melodic parts plus add percussion.
    if len(doc["parts"]) < 2:
        doc = score_ops.apply_op(doc, {"op": "add_part", "instrument": "violin"})
    doc = score_ops.apply_op(doc, {"op": "add_part", "instrument": "percussion"})
    parts = doc["parts"]
    # Give every part a note in measure 1.
    for pi, part in enumerate(parts):
        m = part["measures"][0]
        m["voices"][0]["notes"] = [{
            "id": f"m-{pi}", "rest": False, "onset_q": 0.0, "dur_q": 1.0,
            "pitch": 36 + pi * 3 if part["instrument"] == "percussion" else 60 + pi,
            "spelled": spell_midi(36 + pi * 3 if part["instrument"] == "percussion" else 60 + pi), "accidental": None, "tie": None, "articulations": [], "lyric": "",
            "velocity": None, "source": "user", "source_event_id": None, "edited": True,
        }]

    # Mute the first melodic part and pan the second right.
    doc = score_ops.apply_op(doc, {"op": "set_part", "part": parts[0]["id"], "patch": {"muted": True}})
    doc = score_ops.apply_op(doc, {"op": "set_part", "part": parts[1]["id"], "patch": {"pan": 0.8, "volume": 0.6}})

    path = tmp_path / "multi.mid"
    write_score_doc_midi(doc, path)
    mf = mido.MidiFile(path)
    assert len(mf.tracks) == 1 + len(parts)

    def track_info(tr):
        ch_notes = set()
        ccs = []
        progs = []
        t = 0
        for msg in tr:
            t += msg.time
            if msg.type == "note_on" and msg.velocity > 0:
                ch_notes.add(msg.channel)
            elif msg.type == "control_change":
                ccs.append((msg.channel, msg.control, msg.value, t))
            elif msg.type == "program_change":
                progs.append((msg.channel, msg.program))
        return ch_notes, ccs, progs

    info0 = track_info(mf.tracks[1])
    info1 = track_info(mf.tracks[2])
    drum_info = track_info(mf.tracks[-1])

    assert info0[0] and info1[0] and info0[0].isdisjoint(info1[0])
    ch0 = next(iter(info0[0]))
    ch1 = next(iter(info1[0]))
    assert ch0 != 9 and ch1 != 9

    # Muted part keeps its notes and program but sets CC7 = 0 on its own channel.
    assert info0[2] and info0[2][0][0] == ch0
    cc7_0 = [v for c, ctrl, v, _t in info0[1] if c == ch0 and ctrl == 7]
    assert cc7_0 and cc7_0[0] == 0

    cc7_1 = [v for c, ctrl, v, _t in info1[1] if c == ch1 and ctrl == 7]
    assert cc7_1 and 0 < cc7_1[0] < 127
    cc10_1 = [v for c, ctrl, v, _t in info1[1] if c == ch1 and ctrl == 10]
    assert cc10_1 and cc10_1[0] > 100

    # Percussion part on channel 9 with notes and no program change.
    assert drum_info[0] == {9}
    assert drum_info[2] == [] or all(ch != 9 for ch, _p in drum_info[2])
