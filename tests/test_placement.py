"""Where the bar goes and how far its chips collapse (talos-bar#93)."""

import random

import pytest

from talos_bar.placement import Chip, Level, Result, Span, collapse, fit, place

PAGER = Span(340, 940, "pager")


def chip(name: str, full: float = 100, *, pinned: bool = False) -> Chip:
    return Chip(name, full, min(full, 60), 40, pinned)


def test_the_measured_overlap_moves_the_bar_right_of_the_pager() -> None:
    spot = place(2560, 855, [PAGER], gap=8)
    assert (spot.x, spot.moved, spot.overlaps) == (948, True, ())


def test_centred_without_obstacles_and_with_clear_ones() -> None:
    assert place(2560, 855, []).x == 852.5
    spot = place(2560, 600, [PAGER], gap=8)
    assert (spot.x, spot.moved) == (980, False)


@pytest.mark.parametrize(("align", "x"), [("left", 0), ("center", 852.5), ("right", 1705)])
def test_alignment_is_the_preferred_position(align: str, x: float) -> None:
    assert place(2560, 855, [], align=align).x == x


def test_the_nearest_gap_wins_on_either_side() -> None:
    assert place(1000, 200, [Span(300, 560, "a")], gap=10).x == 570
    assert place(1000, 200, [Span(440, 700, "a")], gap=10).x == 230


def test_nothing_fits_stays_centred_and_names_what_it_covers() -> None:
    obstacles = [Span(0, 450, "left"), Span(550, 1000, "right"), Span(0, 10, "far")]
    spot = place(1000, 300, obstacles, gap=8)
    assert (spot.x, spot.moved) == (350, False)
    assert [s.name for s in spot.overlaps] == ["left", "right"]


def test_a_bar_wider_than_the_screen_starts_at_the_left_edge() -> None:
    assert place(800, 1000, []).x == 0
    assert place(800, 1000, [], align="right").x == 0


def test_obstacles_off_this_screen_or_empty_are_ignored() -> None:
    junk = [Span(-500, -10, "l"), Span(2560, 3000, "r"), Span(1200, 1200, "empty"), Span(1300, 1200, "neg")]
    assert place(2560, 855, junk).x == 852.5


def test_growth_while_moved_does_not_shift_the_bar() -> None:
    spot = place(2560, 855, [PAGER])
    for width in (860, 850, 871, 855):
        spot = place(2560, width, [PAGER], previous=spot)
        assert spot.x == 948


def test_returning_to_the_centre_needs_slack() -> None:
    # Centred and 8 px clear of the pager at exactly 664 wide.
    moved = place(2560, 670, [PAGER])
    assert moved.moved
    assert place(2560, 662, [PAGER], previous=moved).moved
    assert not place(2560, 662, [PAGER]).moved
    assert not place(2560, 600, [PAGER], previous=moved).moved


def test_collapses_from_the_right_one_level_at_a_time() -> None:
    chips = [chip("clock", pinned=True), chip("a"), chip("b")]
    assert fit(chips, 1000).levels == {"clock": Level.FULL, "a": Level.FULL, "b": Level.FULL}
    assert fit(chips, 290).levels == {"clock": Level.FULL, "a": Level.FULL, "b": Level.COMPACT}
    assert fit(chips, 250).levels == {"clock": Level.FULL, "a": Level.COMPACT, "b": Level.COMPACT}
    assert fit(chips, 190).levels == {"clock": Level.FULL, "a": Level.ICON, "b": Level.ICON}


def test_last_resort_is_the_more_chip_and_pinned_chips_stay() -> None:
    chips = [chip("clock", pinned=True), *(chip(c) for c in "abcd"), chip("due", pinned=True)]
    got = fit(chips, 300, more=40)
    assert got.fits
    assert got.levels["clock"] is got.levels["due"] is Level.FULL
    assert Level.HIDDEN in got.levels.values()
    assert got.width <= 300
    tight = fit(chips, 50, more=40)
    assert not tight.fits
    assert tight.levels["due"] is Level.FULL


def test_one_wide_gap_is_used_before_anything_collapses() -> None:
    got = collapse([chip("a", 1500)], 2560, [PAGER])
    assert got.fitted.levels == {"a": Level.FULL}
    assert got.spot.x == 948


def test_expanding_again_needs_slack_and_settles() -> None:
    chips = [chip("a"), chip("b")]
    at = fit(chips, 190)
    assert at.step == 1
    assert fit(chips, 210, previous=at.step, slack=24).step == 1
    assert fit(chips, 230, previous=at.step, slack=24).step == 0


def test_random_layouts_keep_every_promise() -> None:
    rng = random.Random(93)
    for _ in range(4000):
        screen = rng.choice([800, 1280, 1463, 1920, 2560, 5120])
        obstacles: list[Span] = []
        for n in range(rng.randrange(5)):
            left = rng.uniform(-200, screen)
            obstacles.append(Span(left, left + rng.uniform(-20, screen), str(n)))
        chips = [
            chip(str(n), rng.uniform(20, 500), pinned=rng.random() < 0.3) for n in range(rng.randrange(1, 9))
        ]
        previous: Result | None = None
        for _ in range(4):  # the same input must settle after one step
            result = collapse(chips, screen, obstacles, more=40, previous=previous)
            if previous is not None:
                assert result == previous
            previous = result
        assert previous is not None
        spot, width = previous.spot, previous.fitted.width
        assert spot.x >= 0
        hit = [
            s
            for s in obstacles
            if s.right > s.left and s.left < min(screen, spot.x + width) and s.right > max(0, spot.x)
        ]
        assert bool(hit) == bool(spot.overlaps)
        if previous.fitted.fits:
            assert not hit
            assert spot.x + width <= screen + 1e-6
        for c in chips:
            if c.pinned:
                assert previous.fitted.levels[c.id] is Level.FULL


def test_a_ticking_countdown_never_makes_the_layout_flap() -> None:
    """Chip text that wobbles a few px must not move or re-collapse the bar more than once."""
    for screen in range(1000, 2600, 7):
        previous = None
        seen: list[object] = []
        for n in range(20):
            chips = [chip("a", 400 + (n % 2) * 9), chip("b", 300), chip("c", 200)]
            previous = collapse(chips, screen, [Span(0, 500, "p")], previous=previous)
            seen.append((previous.fitted.step, previous.spot.moved))
        assert len(set(seen[2:])) == 1, (screen, seen)
