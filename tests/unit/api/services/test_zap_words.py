"""Tests for the code rules on the words of a zap request: the calendar
rules, the time options, the word spans, the canopy snap, the place names
and the names in quotes."""

from datetime import date

import pytest

from src.api.services.zap import words as x

TODAY = date(2026, 11, 12)


@pytest.mark.parametrize(
    ("words", "expected"),
    [
        # Whole years.
        ("in 2025", ("2025-01-01", "2025-12-31")),
        ("2022年", ("2022-01-01", "2022-12-31")),
        ("between 2001 and 2024", ("2001-01-01", "2024-12-31")),
        ("2015-2020", ("2015-01-01", "2020-12-31")),
        ("from 2017 to 2022", ("2017-01-01", "2022-12-31")),
        ("since 2015", ("2015-01-01", "2026-11-12")),
        ("after 2015", ("2016-01-01", "2026-11-12")),
        ("until 2010", (None, "2010-12-31")),
        ("before 2010", (None, "2009-12-31")),
        # Months.
        ("March 2026", ("2026-03-01", "2026-03-31")),
        ("only March 2026", ("2026-03-01", "2026-03-31")),
        ("from January to April 2025", ("2025-01-01", "2025-04-30")),
        ("February 2024", ("2024-02-01", "2024-02-29")),
        ("December", ("2025-12-01", "2025-12-31")),
        ("November to February", ("2025-11-01", "2026-02-28")),
        ("since May", ("2026-05-01", "2026-11-12")),
        ("from March 2025", ("2025-03-01", "2026-11-12")),
        # A range of months over two years.
        (
            "between December 2024 and February 2025",
            ("2024-12-01", "2025-02-28"),
        ),
        ("December 2024 to February 2025", ("2024-12-01", "2025-02-28")),
        ("from Nov 2023 to Mar 2024", ("2023-11-01", "2024-03-31")),
        ("June 2022 - May 2024", ("2022-06-01", "2024-05-31")),
        # The calendar month before today, not a part of it.
        ("last month", ("2026-10-01", "2026-10-31")),
        ("the last month", ("2026-10-01", "2026-10-31")),
        ("the previous month", ("2026-10-01", "2026-10-31")),
        ("in the last month", ("2026-10-01", "2026-10-31")),
        # Seasons, quarters and halves.
        ("winter 2024", ("2023-12-01", "2024-02-29")),
        ("last summer", ("2026-06-01", "2026-08-31")),
        ("Q3 2021", ("2021-07-01", "2021-09-30")),
        ("the second quarter of 2022", ("2022-04-01", "2022-06-30")),
        ("Q4", ("2026-10-01", "2026-12-31")),
        ("the second half of 2024", ("2024-07-01", "2024-12-31")),
        # Back from today.
        ("the last 3 months", ("2026-08-12", "2026-11-12")),
        ("past week", ("2026-11-05", "2026-11-12")),
        ("the last two years", ("2024-11-12", "2026-11-12")),
        ("recent", ("2025-11-12", "2026-11-12")),
        # The whole record.
        ("all years", (None, None)),
        ("the full record", (None, None)),
    ],
)
def test_calendar_rules(words, expected):
    assert x.calendar_range(words, TODAY) == expected


@pytest.mark.parametrize(
    "words",
    [
        "marzo de 2022",  # not English
        "the past month",  # a period back from today: the period options
        "February 2025 to December 2024",  # the end is before the start
        "5-year period",
    ],
)
def test_other_words_have_no_calendar_range(words):
    assert x.calendar_range(words, TODAY) is None


def test_last_month_in_january_is_december():
    assert x.calendar_range("last month", date(2027, 1, 5)) == (
        "2026-12-01",
        "2026-12-31",
    )


def test_last_month_in_march_ends_on_the_last_day_of_february():
    assert x.calendar_range("last month", date(2024, 3, 31)) == (
        "2024-02-01",
        "2024-02-29",
    )


@pytest.mark.parametrize(
    ("words", "expected"),
    [
        ("this year", ("2026-01-01", "2026-11-12")),
        ("last year", ("2025-01-01", "2025-12-31")),
        ("in the previous year", ("2025-01-01", "2025-12-31")),
    ],
)
def test_calendar_years(words, expected):
    assert x.calendar_range(words, TODAY) == expected


def test_a_month_range_with_a_year_before_the_months_has_no_range():
    assert x.month_range("2024 December to February 2025", TODAY) is None


@pytest.mark.parametrize(
    ("prompt", "expected"),
    [
        ('rename the section to "Fire season"', "Fire season"),
        ("rename the section to 'Fire season'.", "Fire season"),
        ("call it “Fire season.”", "Fire season"),
        ("Brazil's loss and Bolivia's loss", None),  # apostrophes
        ("rename the section to Fire season", None),
        ('call it "' + "x" * 101 + '"', None),
    ],
)
def test_quoted_title(prompt, expected):
    assert x.quoted_title(prompt) == expected


def test_word_spans_have_no_edge_words():
    spans = x.word_spans("Fires in the Reserva Biologica do Rio Trombetas")
    assert "Reserva Biologica do Rio Trombetas" in spans
    assert "Fires" in spans
    assert "in the Reserva" not in spans
    assert all(len(s.split()) <= x.MAX_SPAN for s in spans)


def test_word_spans_of_a_long_prompt_are_capped():
    prompt = " ".join(f"w{i}" for i in range(80))
    spans = x.word_spans(prompt)
    assert len(spans) <= x.MAX_SPAN_OPTIONS
    assert "w0 w1" in spans


def test_time_options_give_the_range_of_each_time_word_group():
    options = x.time_options("loss in Pará from 2015 to 2020", TODAY)
    by_range = {rng: label for label, rng in options.values()}
    assert by_range[("2015-01-01", "2020-12-31")] == (
        '2015-01-01 to 2020-12-31 ("2015 to 2020")'
    )
    assert ("2015-01-01", "2026-11-12") in by_range  # "from 2015"
    # No group ends with an edge word, e.g. "from 2015 to".
    assert all('to")' not in label for label in by_range.values())


def test_time_options_use_the_shortest_words():
    options = x.time_options("Brazil's loss in winter 2024", TODAY)
    labels = [label for label, _ in options.values()]
    assert '2023-12-01 to 2024-02-29 ("winter 2024")' in labels


def test_no_time_words_give_no_options():
    assert x.time_options("show deforestation in Pará", TODAY) == {}


@pytest.mark.parametrize(
    ("rng", "label"),
    [
        ((None, None), "The whole record of the dataset"),
        ((None, "2010-12-31"), "Up to 2010-12-31"),
        (("2015-01-01", "2020-12-31"), "2015-01-01 to 2020-12-31"),
    ],
)
def test_range_label(rng, label):
    assert x.range_label(rng) == label


def test_relative_month_keeps_the_month_end():
    assert x.relative_range("last month", date(2026, 3, 31)) is None
    assert x.relative_range("the last 1 month", date(2026, 3, 31)) == (
        "2026-02-28",
        "2026-03-31",
    )


@pytest.mark.parametrize(
    ("value", "expected", "note"),
    [
        (50, 50, False),
        (12, 10, False),
        (40, 50, True),  # a tie: the higher value
        (90, 75, True),
        (3, 10, True),
    ],
)
def test_snap_canopy(value, expected, note):
    snapped, text = x.snap_canopy(value, [10, 15, 20, 25, 30, 50, 75])
    assert snapped == expected
    assert (text is not None) is note


@pytest.mark.parametrize(
    ("words", "map_view"),
    [
        ("here", True),
        ("this area", True),
        ("the map", True),
        ("in this region.", True),
        ("Pará", False),
        ("the map darker", False),
    ],
)
def test_is_map_view(words, map_view):
    assert x.is_map_view(words) is map_view


@pytest.mark.parametrize(
    ("words", "names"),
    [
        ("Sara, Bolivia", ["Sara, Bolivia", "Sara"]),
        (
            "Corona Forestal protected area",
            ["Corona Forestal protected area", "Corona Forestal"],
        ),
        (
            "Pocho in Cordoba",
            ["Pocho in Cordoba", "Pocho, Cordoba", "Pocho"],
        ),
        (
            "Vale do Javari indigenous land, Brazil",
            [
                "Vale do Javari indigenous land, Brazil",
                "Vale do Javari, Brazil",
                "Vale do Javari",
            ],
        ),
        ("Indonesia's", ["Indonesia's", "Indonesia"]),
        ("Cordoba (ARG)", ["Cordoba (ARG)", "Cordoba"]),
        ("Madre de Dios", ["Madre de Dios"]),
    ],
)
def test_place_search_names(words, names):
    assert x.place_search_names(words) == names


@pytest.mark.parametrize(
    ("words", "expected"),
    [
        ("15 June 2025", ("2025-06-15", "2025-06-15")),
        ("on June 15th, 2025", ("2025-06-15", "2025-06-15")),
        ("2025-06-15", ("2025-06-15", "2025-06-15")),
        ("from 15 August 2024", ("2024-08-15", "2026-11-12")),
        ("31 February 2025", None),
    ],
)
def test_day_range(words, expected):
    assert x.day_range(words, TODAY) == expected


def test_word_spans_keep_the_text_of_the_prompt():
    spans = x.word_spans("What was the flux for Las Palmas, Canarias (ESP)?")
    assert "Las Palmas, Canarias (ESP)" in spans
    spans = x.word_spans("How much of Indonesia's loss")
    assert "Indonesia" in spans


@pytest.mark.parametrize(
    ("prompt", "expected"),
    [
        ("Tree cover loss in Kenya, canopy over 60 percent", 60),
        ("loss above 5% canopy in Paraguay", 5),
        ("canopy density above 10%", 10),
        ("imagery under 10% clouds", None),
        ("30% of the loss", None),
    ],
)
def test_canopy_percent(prompt, expected):
    assert x.canopy_percent(prompt) == expected
