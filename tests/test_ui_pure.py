"""The arithmetic behind the UI: lyric layout, cover fitting, panel geometry. No display needed."""

import pytest

pytest.importorskip("gi")

from glass_player.library import window_uris  # noqa: E402
from glass_player.spotify_api import Track  # noqa: E402
from glass_player.ui.backdrop import cover_rect  # noqa: E402
from glass_player.ui.fullscreen import ambient_card_size, bar_geometry, panel_geometry  # noqa: E402
from glass_player.ui.app import bar_visible  # noqa: E402
from glass_player.ui.lyrics_view import (FOCUS, GAP, IDLE_SCALE, css_class_for, edge_fade, hit_line, layout_targets,  # noqa: E402
                                         look_for, sweep_edges, sweep_pieces)
from glass_player.ui.seekbar import fraction_at  # noqa: E402


# -------------------------------------------------------------------------- layout_targets
def test_active_line_sits_at_the_focus_height():
    heights = [30.0] * 10
    ys, scales, _ = layout_targets(heights, 4, 500.0)
    centre = ys[4] + heights[4] * scales[4] / 2
    assert centre == pytest.approx(500.0 * FOCUS)
    assert scales[4] == 1.0
    assert all(s == IDLE_SCALE for i, s in enumerate(scales) if i != 4)


def test_lines_keep_their_order_and_gap():
    heights = [30.0, 60.0, 30.0, 30.0]
    ys, scales, _ = layout_targets(heights, 1, 400.0, scale=1.0)
    for i in range(3):
        assert ys[i + 1] - ys[i] == pytest.approx(heights[i] * scales[i] + GAP)


def test_before_the_first_line_the_first_one_is_the_anchor():
    ys, scales, _ = layout_targets([30.0] * 5, -1, 400.0)
    assert ys[0] + 15.0 * scales[0] == pytest.approx(400.0 * FOCUS)


def test_active_index_past_the_end_is_clamped():
    ys, _s, _ = layout_targets([30.0] * 3, 99, 300.0)
    assert len(ys) == 3


def test_browsing_scroll_overrides_the_anchor():
    heights = [30.0] * 6
    ys, _s, used = layout_targets(heights, 2, 300.0, scroll=100.0)
    assert used == 100.0
    assert ys[0] == pytest.approx(-100.0)


def test_plain_lyrics_all_full_size():
    _ys, scales, _ = layout_targets([20.0] * 4, 0, 300.0, plain=True, scroll=0.0)
    assert scales == [1.0] * 4


def test_empty_layout():
    assert layout_targets([], 0, 300.0) == ([], [], 0.0)


# ------------------------------------------------------------------------------- hit_line
def test_hit_line_inside_a_line():
    ys, heights, scales = [0.0, 50.0, 100.0], [30.0] * 3, [1.0] * 3
    assert hit_line(ys, heights, scales, 60.0) == 1


def test_hit_line_in_a_gap_picks_the_nearest():
    ys, heights, scales = [0.0, 50.0], [30.0, 30.0], [1.0, 1.0]
    assert hit_line(ys, heights, scales, 33.0) == 0
    assert hit_line(ys, heights, scales, 47.0) == 1


def test_hit_line_with_nothing():
    assert hit_line([], [], [], 10.0) == -1


# --------------------------------------------------------------------------- css_class_for
def test_css_classes_by_distance():
    assert css_class_for(5, 5, False) == "d0"
    assert css_class_for(4, 5, False) == "d1"
    assert css_class_for(7, 5, False) == "d2"
    assert css_class_for(40, 5, False) == "d4"
    assert css_class_for(0, 5, True) == ""


# --------------------------------------------------------------------------------- cover_rect
def test_cover_rect_wide_area_crops_top_and_bottom():
    x, y, w, h = cover_rect(100, 100, 200, 100)
    assert (x, w, h) == (0.0, 200.0, 200.0)
    assert y == pytest.approx(-50.0)


def test_cover_rect_tall_area_crops_the_sides():
    x, y, w, h = cover_rect(100, 100, 100, 200)
    assert (y, w, h) == (0.0, 200.0, 200.0)
    assert x == pytest.approx(-50.0)


def test_cover_rect_degenerate_sizes():
    assert cover_rect(0, 0, 100, 50) == (0.0, 0.0, 100.0, 50.0)
    assert cover_rect(10, 10, 0, 0) == (0.0, 0.0, 0.0, 0.0)


# -------------------------------------------------------------------------------- geometry
@pytest.mark.parametrize("w,h", [(1920, 1080), (2560, 1440), (3840, 2160), (1366, 768), (1280, 720)])
def test_panel_and_bar_stay_on_screen_and_apart(w, h):
    px, py, pw, ph = panel_geometry(w, h)
    assert px >= 0 and py >= 0 and px + pw <= w and py + ph <= h
    assert pw <= w * 0.5
    bx, by, bw, bh = bar_geometry(w, h, 56)
    assert bx >= 0 and bx + bw <= w and by + bh <= h
    assert py + ph <= by, "the lyrics panel must not run into the control bar"


def test_panel_is_about_forty_percent_wide_on_a_normal_screen():
    _x, _y, pw, _h = panel_geometry(1920, 1080)
    assert 0.36 <= pw / 1920 <= 0.42


def test_ambient_card_is_square_and_fits():
    size = ambient_card_size(1920, 1080)
    assert size <= 1080 * 0.6 + 1 and size <= 1920 * 0.36 + 1


# ----------------------------------------------------------------------------- window_uris
def _track(i, playable=True, local=False):
    uri = f"spotify:local:{i}" if local else f"spotify:track:{i:022d}"
    return Track(uri=uri, name=f"t{i}", artists="a", album="b", duration_ms=1000, image_url="", playable=playable)


def test_window_starts_at_the_song_and_skips_unplayable():
    tracks = [_track(0), _track(1), _track(2, playable=False), _track(3, local=True), _track(4)]
    assert window_uris(tracks, 1) == [tracks[1].uri, tracks[4].uri]


def test_window_is_capped():
    tracks = [_track(i) for i in range(250)]
    assert len(window_uris(tracks, 10)) == 100
    assert window_uris(tracks, 10)[0] == tracks[10].uri
    assert len(window_uris(tracks, 10, size=5)) == 5


# ------------------------------------------------------------------------------------------- look_for
def test_look_fades_with_distance_and_only_the_current_line_is_hot():
    near = look_for(6, 5, False, False, False)
    far = look_for(30, 5, False, False, False)
    current = look_for(5, 5, False, False, False)
    assert current == (1.0, 0.0, 1.0)
    assert 0 < far[0] < near[0] < 1 and far[1] > near[1] > 0 and near[2] == far[2] == 0


def test_browsing_makes_everything_sharp_and_readable():
    for i in (2, 5, 9):
        opacity, blur, _heat = look_for(i, 5, False, True, False)
        assert blur == 0.0 and opacity >= 0.8


def test_plain_lyrics_are_all_alike_and_gap_rows_hide_until_current():
    assert look_for(0, -1, True, False, False) == look_for(7, -1, True, False, False)
    assert look_for(3, 5, False, False, True)[0] == 0.0
    assert look_for(5, 5, False, False, True)[0] > 0.5


# ------------------------------------------------------------------------------------------ edge_fade
def test_edge_fade_is_full_in_the_middle_and_gone_at_the_edges():
    assert edge_fade(300.0, 340.0, 700.0) == 1.0
    assert edge_fade(-30.0, 0.0, 700.0) == 0.0 and edge_fade(700.0, 730.0, 700.0) == 0.0
    assert 0.0 < edge_fade(40.0, 70.0, 700.0) < 1.0


# --------------------------------------------------------------------------------------- word sweep
def test_sweep_pieces_fill_in_reading_order():
    assert sweep_pieces([100.0, 50.0], 0.0) == [0.0, 0.0]
    assert sweep_pieces([100.0, 50.0], 1.0) == [1.0, 1.0]
    first, second = sweep_pieces([100.0, 50.0], 0.8)          # 120 of 150 px are lit: all of the first, 20/50 of the second
    assert first == 1.0 and second == pytest.approx(0.4)
    assert sweep_pieces([0.0], 0.5) == [1.0]


def test_sweep_edge_starts_outside_the_word_and_ends_outside_it():
    x0, x1, feather = 100.0, 180.0, 14.0
    assert sweep_edges(x0, x1, 0.0, feather) == (x0, x0)       # nothing lit yet, no soft edge showing
    assert sweep_edges(x0, x1, 1.0, feather) == (x1, x1)       # all lit, no soft edge left over
    solid, ramp = sweep_edges(x0, x1, 0.5, feather)
    assert x0 < solid < ramp <= x1
    last = 0.0
    for f in (0.1, 0.3, 0.6, 0.9):                              # the lit part only ever grows
        now = sweep_edges(x0, x1, f, feather)[0]
        assert now >= last
        last = now


# -------------------------------------------------------------------------------- bar and seek bar
def test_bottom_bar_setting():
    assert bar_visible("auto", "now") is False and bar_visible("auto", "liked") is True
    assert bar_visible("always", "now") is True and bar_visible("never", "liked") is False


def test_seek_fraction_clamps_and_ignores_knob_padding():
    assert fraction_at(-50, 400.0) == 0.0 and fraction_at(999, 400.0) == 1.0
    assert fraction_at(200.0, 400.0) == pytest.approx(0.5)
    assert fraction_at(5, 0.0) == 0.0


# ------------------------------------------------------- lines that never change size (the default)
def test_without_growing_no_line_ever_changes_size_or_spacing():
    heights = [30.0, 52.0, 40.0, 30.0, 64.0]
    for active in range(len(heights)):
        _ys, scales, _ = layout_targets(heights, active, 400.0, idle=1.0)
        assert scales == [1.0] * len(heights)
    pitches = []
    for active in range(len(heights)):
        ys, _s, _ = layout_targets(heights, active, 400.0, idle=1.0)
        pitches.append([round(ys[i + 1] - ys[i], 6) for i in range(len(heights) - 1)])
    assert all(p == pitches[0] for p in pitches)                 # the lines only slide: their distances never move
    assert pitches[0] == [h + GAP for h in heights[:-1]]


def test_without_growing_the_scroll_moves_by_exactly_the_distance_to_the_next_line():
    heights = [30.0, 52.0, 40.0, 30.0]
    _a, _b, s1 = layout_targets(heights, 1, 400.0, idle=1.0)
    _a, _b, s2 = layout_targets(heights, 2, 400.0, idle=1.0)
    assert s2 - s1 == pytest.approx((heights[1] + heights[2]) / 2 + GAP)


def test_with_growing_lines_do_change_size():
    _ys, scales, _ = layout_targets([30.0] * 3, 1, 400.0)
    assert scales == [IDLE_SCALE, 1.0, IDLE_SCALE]


def test_the_size_steps_do_nothing_when_nothing_grows():
    from glass_player.ui.lyrics_view import quantize_scale
    for s in (0.5, 0.84, 0.9, 0.97, 1.0, 1.3):
        assert quantize_scale(s, idle=1.0) == 1.0
