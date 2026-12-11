"""Speaker framing (media/speakers.py): who the camera follows, and the crop path it draws."""
from app.media.speakers import CUT_DISTANCE, MIN_HOLD, speaker_path, speaker_runs


def _act(spans, end, step=0.125):
    """Lip activity: 1.0 inside the given spans, 0.05 elsewhere."""
    out, t = [], 0.0
    while t < end:
        out.append((t, 1.0 if any(a <= t < b for a, b in spans) else 0.05))
        t += step
    return out


def test_camera_follows_whoever_talks():
    activity = {"left": _act([(0, 4)], 10), "right": _act([(4, 10)], 10)}
    runs = speaker_runs(activity, [(0, 10)], 0, 10)
    assert [r[2] for r in runs] == ["left", "right"]
    assert runs[0][0] == 0 and runs[-1][1] == 10
    assert 3.5 <= runs[1][0] <= 4.6  # switches near when they started talking, not after the hold


def test_short_interjections_dont_move_the_camera():
    activity = {"a": _act([(0, 10)], 10), "b": _act([(5, 5 + MIN_HOLD * 0.5)], 10)}
    runs = speaker_runs(activity, [(0, 10)], 0, 10)
    assert [r[2] for r in runs] == ["a"]


def test_silence_keeps_the_last_speaker():
    activity = {"a": _act([(0, 3)], 10), "b": _act([(6, 7)], 10)}  # b's lips move, but nobody speaks then
    runs = speaker_runs(activity, [(0, 3)], 0, 10)
    assert [r[2] for r in runs] == ["a"]


def test_path_cuts_between_far_speakers_and_pans_between_close_ones():
    runs = [(0.0, 4.0, "l"), (4.0, 8.0, "r")]
    far = {"l": [[t / 2, 0.25, .4, .1, .1] for t in range(0, 17)], "r": [[t / 2, 0.75, .4, .1, .1] for t in range(0, 17)]}
    path = speaker_path(runs, far, 0.0, 1.0)
    ts = [t for t, _ in path]
    assert ts == sorted(ts) and len(set(ts)) == len(ts)  # strictly increasing for ffmpeg
    before = [x for t, x in path if t < 3.99]
    after = [x for t, x in path if t >= 4.0]
    assert all(abs(x - 0.25) < 0.05 for x in before) and all(abs(x - 0.75) < 0.05 for x in after)
    jump = [b[0] - a[0] for a, b in zip(path, path[1:]) if abs(b[1] - a[1]) > CUT_DISTANCE]
    assert jump and max(jump) <= 0.0011  # a hard cut, not a slow slide across the room

    near = {"l": [[t / 2, 0.45, .4, .1, .1] for t in range(0, 17)], "r": [[t / 2, 0.55, .4, .1, .1] for t in range(0, 17)]}
    p2 = speaker_path(runs, near, 0.0, 1.0)
    first_new = min(t for t, x in p2 if abs(x - 0.55) < 0.02)
    assert first_new >= 4.4  # eased into over ~0.5 s, not cut
    assert all(abs(x - 0.45) < 0.02 for t, x in p2 if t <= 4.0)


def test_path_respects_segment_start_and_speed():
    heads = {"a": [[t, 0.3, .4, .1, .1] for t in range(10, 21)]}
    path = speaker_path([(10.0, 20.0, "a")], heads, 10.0, 2.0)
    assert path[0][0] >= 0 and path[-1][0] <= 5.001
