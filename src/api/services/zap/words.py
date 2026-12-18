"""Code rules on the words of a zap request.

The decider (see `decider.py`) selects options; it does not write values.
So code makes options from the words of the request, and code turns the
selected words into values:

- The time: `time_options` gives each group of words of the request that a
  calendar rule knows (a year, a month, a season, a quarter, a half year,
  "the last 3 months", "recent", "all years"), with its date range. The
  decider selects the group that names the time of the request.
- The place: `word_spans` gives the groups of words for the place question,
  and `place_search_names` the names to give to `search_aois`.
- A new name: `quoted_title` reads a name in quotes. With no quotes, the
  decider selects a group of words (`word_spans`).
"""

import re
from datetime import date, timedelta
from typing import Optional

# A date range. `(None, None)` is the whole record of the dataset.
Range = tuple[Optional[str], Optional[str]]

# The longest group of words of a span option, e.g. "between December 2024
# and February 2025" or "Reserva Biologica do Rio Trombetas".
MAX_SPAN = 6
# The most span options of one question. The decider takes at most 255
# options; the other options of the question need space too.
MAX_SPAN_OPTIONS = 200
# A span that starts or ends with one of these words is not an option: the
# span with no such word is an option too.
EDGE_WORDS = {
    "a", "an", "and", "at", "by", "for", "from", "in", "of", "on", "or",
    "the", "to", "with",
}  # fmt: skip


WORD = re.compile(r"[\w'’.-]+")


def _span_text(text: str) -> str:
    """A span with no end mark and no possessive: "Indonesia's" gives
    "Indonesia"."""
    text = re.sub(r"(?<=\w)['’]s$", "", text.strip())
    return text.rstrip(".,;:!?").strip()


def word_spans(prompt: str, edges: bool = False) -> list[str]:
    """The groups of 1 to MAX_SPAN words of the prompt, in their order in
    the prompt, short groups first. A group is the text of the prompt from
    its first word to its last word, with the commas and the brackets
    between them, e.g. "Las Palmas, Canarias (ESP)". With `edges` False, a
    group that starts or ends with a word of EDGE_WORDS is not in the list.
    At most MAX_SPAN_OPTIONS groups: a long prompt gets shorter groups
    only."""
    matches = [m for m in WORD.finditer(prompt) if m.group().strip(".")]
    found: dict[str, None] = {}
    for n in range(1, MAX_SPAN + 1):
        group = []
        for i in range(len(matches) - n + 1):
            first, last = matches[i], matches[i + n - 1]
            if not edges and (
                first.group().strip(".").lower() in EDGE_WORDS
                or last.group().strip(".").lower() in EDGE_WORDS
            ):
                continue
            end = last.end()
            # Keep a closing bracket after the last word.
            if (
                prompt[end : end + 1] == ")"
                and "(" in prompt[first.start() : end]
            ):
                end += 1
            text = _span_text(prompt[first.start() : end])
            if text:
                group.append(text)
        new = [t for t in dict.fromkeys(group) if t not in found]
        if len(found) + len(new) > MAX_SPAN_OPTIONS:
            break
        found.update(dict.fromkeys(new))
    return list(found)


# --- The calendar rules -----------------------------------------------------


def _month_end(year: int, month: int) -> date:
    first_next = date(year + month // 12, month % 12 + 1, 1)
    return first_next - timedelta(days=1)


def _shift_months(day: date, months: int) -> date:
    """`day` moved back by `months`, on the same day of the month or the
    last day of a shorter month."""
    index = day.year * 12 + day.month - 1 - months
    year, month = divmod(index, 12)
    month += 1
    return date(year, month, min(day.day, _month_end(year, month).day))


SEASONS = {"spring": 3, "summer": 6, "autumn": 9, "fall": 9, "winter": 12}


def season_range(words: str, today: date) -> Optional[Range]:
    """A meteorological season of the northern hemisphere, e.g. "winter
    2024" (December 2023 to February 2024) or "last summer". With no year,
    the most recent season that has started."""
    m = re.search(r"\b(spring|summer|autumn|fall|winter)\b", words, re.I)
    if not m:
        return None
    first_month = SEASONS[m.group(1).lower()]

    def span(year: int) -> tuple[date, date]:
        # Winter of a year starts in December of the year before.
        start_year = year - 1 if first_month == 12 else year
        start = date(start_year, first_month, 1)
        end_month = (first_month + 1) % 12 + 1
        end_year = start_year + (1 if end_month < first_month else 0)
        return start, _month_end(end_year, end_month)

    named = re.search(r"\b(\d{4})\b", words)
    if named:
        start, end = span(int(named.group(1)))
    else:
        start, end = span(today.year)
        if start > today:
            start, end = span(today.year - 1)
    return str(start), str(end)


QUARTERS = {
    "first": 1, "1st": 1, "second": 2, "2nd": 2,
    "third": 3, "3rd": 3, "fourth": 4, "4th": 4,
}  # fmt: skip


def quarter_range(words: str, today: date) -> Optional[Range]:
    """A quarter, e.g. "Q3 2021" or "the second quarter of 2022". With no
    year, the most recent quarter that has started."""
    m = re.search(
        r"\b(?:q([1-4])|(first|second|third|fourth|1st|2nd|3rd|4th)\s+quarter)\b",
        words,
        re.I,
    )
    if not m:
        return None
    q = int(m.group(1)) if m.group(1) else QUARTERS[m.group(2).lower()]
    named = re.search(r"\b(\d{4})\b", words)
    year = int(named.group(1)) if named else today.year
    if not named and date(year, 3 * q - 2, 1) > today:
        year -= 1
    return str(date(year, 3 * q - 2, 1)), str(_month_end(year, 3 * q))


def half_range(words: str, today: date) -> Optional[Range]:
    """A half year, e.g. "the second half of 2024" or "H1 2025". With no
    year, the most recent half that has started."""
    m = re.search(
        r"\b(?:h([12])|(first|second|1st|2nd)\s+half)\b", words, re.I
    )
    if not m:
        return None
    h = int(m.group(1)) if m.group(1) else QUARTERS[m.group(2).lower()]
    named = re.search(r"\b(\d{4})\b", words)
    year = int(named.group(1)) if named else today.year
    if not named and date(year, 6 * h - 5, 1) > today:
        year -= 1
    return str(date(year, 6 * h - 5, 1)), str(_month_end(year, 6 * h))


NUMBERS = {
    "a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
}  # fmt: skip


def relative_range(words: str, today: date) -> Optional[Range]:
    """A period back from today, e.g. "the last 3 months" or "past week".
    A month or a year needs a number, because "last month" and "last year"
    can also mean the calendar month or year before."""
    m = re.search(
        r"\b(?:last|past)\s+(?:(\d+|a|one|two|three|four|five|six|seven|"
        r"eight|nine|ten|eleven|twelve)\s+)?(day|week|month|year)s?\b",
        words,
        re.I,
    )
    if not m:
        return None
    unit = m.group(2).lower()
    if not m.group(1) and unit in ("month", "year"):
        return None
    n = NUMBERS.get(m.group(1).lower(), 0) if m.group(1) else 1
    if m.group(1) and m.group(1).isdigit():
        n = int(m.group(1))
    if unit == "day":
        start = today - timedelta(days=n)
    elif unit == "week":
        start = today - timedelta(days=7 * n)
    elif unit == "month":
        start = _shift_months(today, n)
    else:
        start = _shift_months(today, 12 * n)
    return str(start), str(today)


def recent_range(words: str, today: date) -> Optional[Range]:
    """ "Recent" or "latest": the last 12 months, as the period option of
    the decider path ("Recent: the last 12 months")."""
    if not re.search(r"\b(recent|recently|latest)\b", words, re.I):
        return None
    return str(_shift_months(today, 12)), str(today)


# The words that can stand with years in a range of whole years. A word that
# is not here (a month, a day, a word of another language) gives no range.
YEAR_WORDS = {
    "in", "the", "year", "years", "of", "for", "during", "from", "to",
    "between", "and", "since", "after", "until", "till", "up", "through",
    "before", "starting", "onwards", "on", "a", "period", "only", "just",
    "年", "-", "–",
}  # fmt: skip


def year_range(words: str, today: date) -> Optional[Range]:
    """A range of whole years, e.g. "in 2019", "2015-2020", "between 2001
    and 2024", "since 2015" or "until 2010"."""
    years = [int(y) for y in re.findall(r"(?<!\d)(\d{4})(?!\d)", words)]
    if not years:
        return None
    rest = re.sub(r"(?<!\d)\d{4}(?!\d)", " ", words.lower())
    tokens = re.findall(r"[-–]|[^\W\d_]+|\S", rest)
    if any(t not in YEAR_WORDS for t in tokens):
        return None
    if len(years) >= 2:
        return f"{min(years)}-01-01", f"{max(years)}-12-31"
    year = years[0]
    if re.search(r"\b(since|after|from|starting)\b", rest):
        first = year + 1 if re.search(r"\bafter\b", rest) else year
        return f"{first}-01-01", str(today)
    if re.search(r"\b(until|till|up|through|before)\b", rest):
        last = year - 1 if re.search(r"\bbefore\b", rest) else year
        return None, f"{last}-12-31"
    return f"{year}-01-01", f"{year}-12-31"


MONTHS = {
    name: i + 1
    for i, names in enumerate(
        [
            ("january", "jan"), ("february", "feb"), ("march", "mar"),
            ("april", "apr"), ("may",), ("june", "jun"), ("july", "jul"),
            ("august", "aug"), ("september", "sep", "sept"),
            ("october", "oct"), ("november", "nov"), ("december", "dec"),
        ]
    )
    for name in names
}  # fmt: skip


def _month_years(words: str) -> Optional[list[tuple[int, Optional[int]]]]:
    """The months of the words in their order, each with the year that
    follows it before the next month ("December 2024 to February 2025"),
    or None. A year that comes before all months gives None."""
    found: list[tuple[int, Optional[int]]] = []
    for token in re.findall(r"(?<!\d)\d{4}(?!\d)|[^\W\d_]+", words.lower()):
        if token.isdigit():
            if not found or found[-1][1] is not None:
                return None
            found[-1] = (found[-1][0], int(token))
        elif token in MONTHS:
            found.append((MONTHS[token], None))
    return found


def month_range(words: str, today: date) -> Optional[Range]:
    """A month or a range of months in English, e.g. "March 2026", "in July
    2025", "from January to April 2025" or "between December 2024 and
    February 2025". With no year, the most recent month that has started.
    "since May" runs to today. A day number, or "until" or "before" with a
    month, gives no range."""
    rest = re.sub(r"(?<!\d)\d{4}(?!\d)", " ", words.lower())
    tokens = re.findall(r"[-–]|[^\W\d_]+|\S", rest)
    months = [MONTHS[t] for t in tokens if t in MONTHS]
    if not months or len(months) > 2:
        return None
    if any(t not in YEAR_WORDS and t not in MONTHS for t in tokens):
        return None
    years = [int(y) for y in re.findall(r"(?<!\d)(\d{4})(?!\d)", words)]
    if len(years) > 2:
        return None
    first, last = months[0], months[-1]
    if re.search(r"\b(until|till|up|through|before|after)\b", rest):
        return None
    if len(years) == 2:
        # A range over two years: each month has its own year.
        pairs = _month_years(words)
        if not pairs or len(pairs) != 2 or None in (pairs[0][1], pairs[1][1]):
            return None
        (m1, y1), (m2, y2) = pairs
        start, end = date(y1, m1, 1), _month_end(y2, m2)  # type: ignore[arg-type]
        return (str(start), str(end)) if start <= end else None
    if len(months) == 1 and re.search(r"\b(since|from|starting)\b", rest):
        # "since May": from the 1st of that month to today.
        year = years[0] if years else today.year
        if not years and date(year, first, 1) > today:
            year -= 1
        return str(date(year, first, 1)), str(today)
    if years:
        end_year = years[0]
    else:
        end_year = (
            today.year
            if date(today.year, last, 1) <= today
            else today.year - 1
        )
    start_year = end_year - 1 if first > last else end_year
    return str(date(start_year, first, 1)), str(_month_end(end_year, last))


LAST_MONTH = re.compile(
    r"(?:in |during |for |over )?(?:the )?(?:last|previous|prior) "
    r"(?:calendar )?month",
    re.I,
)


def last_month_range(words: str, today: date) -> Optional[Range]:
    """ "Last month" or "the previous month": the full calendar month
    before the month of today. "The last 2 months" and "the past month" are
    periods back from today (`relative_range`)."""
    if not LAST_MONTH.fullmatch(re.sub(r"[.,!?]+$", "", words.strip())):
        return None
    end = date(today.year, today.month, 1) - timedelta(days=1)
    return str(date(end.year, end.month, 1)), str(end)


DAY = re.compile(
    r"(?:on |from |since )?(?:the )?"
    r"(?:(\d{1,2})(?:st|nd|rd|th)? (?:of )?([a-z]+),? (\d{4})"
    r"|([a-z]+) (\d{1,2})(?:st|nd|rd|th)?,? (\d{4})"
    r"|(\d{4})-(\d{2})-(\d{2}))",
    re.I,
)


def day_range(words: str, today: date) -> Optional[Range]:
    """One day, e.g. "15 June 2025", "on June 15th, 2025" or "2025-06-15".
    "From" or "since" a day runs to today."""
    m = DAY.fullmatch(re.sub(r"[.,!?]+$", "", words.strip()))
    if not m:
        return None
    g = m.groups()
    try:
        if g[0]:
            day = date(int(g[2]), MONTHS[g[1].lower()], int(g[0]))
        elif g[3]:
            day = date(int(g[5]), MONTHS[g[3].lower()], int(g[4]))
        else:
            day = date(int(g[6]), int(g[7]), int(g[8]))
    except (KeyError, ValueError):
        return None
    if re.match(r"\s*(?:from|since)\b", words, re.I):
        return (str(day), str(today)) if day <= today else None
    return str(day), str(day)


THIS_OR_LAST = re.compile(
    r"(?:in |during |for |over )?(?:the )?(this|last|previous|prior) "
    r"(?:calendar )?year",
    re.I,
)


def calendar_year_range(words: str, today: date) -> Optional[Range]:
    """ "This year": from 1 January to today. "Last year" or "the previous
    year": the full calendar year before. "The last 2 years" and "the past
    year" are periods back from today (`relative_range`)."""
    m = THIS_OR_LAST.fullmatch(re.sub(r"[.,!?]+$", "", words.strip()))
    if not m:
        return None
    if m.group(1).lower() == "this":
        return f"{today.year}-01-01", str(today)
    return f"{today.year - 1}-01-01", f"{today.year - 1}-12-31"


def whole_range(words: str, today: date) -> Optional[Range]:
    """The whole record of the dataset, e.g. "all years" or "all time"."""
    if not re.search(
        r"\b(?:all|every)\s+(?:the\s+)?(?:years|time|dates)\b"
        r"|\b(?:whole|full|entire)\s+(?:record|period|time\s*series|range)\b",
        words,
        re.I,
    ):
        return None
    return None, None


RULES = (
    day_range,
    whole_range,
    last_month_range,
    calendar_year_range,
    year_range,
    month_range,
    season_range,
    quarter_range,
    half_range,
    relative_range,
    recent_range,
)


def calendar_range(words: str, today: date) -> Optional[Range]:
    """The range of the first calendar rule that knows the words, or None
    when no rule knows them."""
    for rule in RULES:
        found = rule(words, today)
        if found is not None:
            return found
    return None


# --- The time options -------------------------------------------------------


def range_label(rng: Range) -> str:
    start, end = rng
    if start is None and end is None:
        return "The whole record of the dataset"
    if start is None:
        return f"Up to {end}"
    if end is None:
        return f"From {start}"
    return f"{start} to {end}"


def time_options(prompt: str, today: date) -> dict[str, tuple[str, Range]]:
    """The time options of the request: for each date range that a
    calendar rule makes from a group of words of the prompt, an option key,
    its label and the range. A group that ends with a word of EDGE_WORDS
    ("from 2015 to") is not used. Two groups with the same range give one
    option, with the shortest group in the label ("winter 2024", not "loss
    in winter 2024"). An empty dict when no group names a time that the
    rules know."""
    by_range: dict[Range, str] = {}
    for span in word_spans(prompt, edges=True):
        if span.split()[-1].lower() in EDGE_WORDS:
            continue
        found = calendar_range(span, today)
        if found is None:
            continue
        if found not in by_range or len(span) < len(by_range[found]):
            by_range[found] = span
    return {
        f"t{i + 1}": (f'{range_label(rng)} ("{span}")', rng)
        for i, (rng, span) in enumerate(sorted(by_range.items(), key=str))
    }


# --- A new name -------------------------------------------------------------

TITLE_MAX_LENGTH = 100
QUOTED = re.compile(r"\"([^\"]+)\"|“([^”]+)”|‘([^’]+)’|(?<!\w)'([^']+)'(?!\w)")


def quoted_title(prompt: str) -> Optional[str]:
    """The first text in quotes in the request, e.g. Fire season in 'rename
    the section to "Fire season"', with no end mark. None when the request
    has no text in quotes."""
    m = QUOTED.search(prompt)
    if not m:
        return None
    title = next(g for g in m.groups() if g is not None)
    title = title.strip().strip(".!?,;: ")
    if not title or len(title) > TITLE_MAX_LENGTH:
        return None
    return title


# --- The map view and the canopy cover --------------------------------------


def is_map_view(words: str) -> bool:
    """Whether the place words mean the area the map shows now, e.g. "here",
    "this area" or "the map view"."""
    return bool(
        re.fullmatch(
            r"(?:in |on )?(?:here|there|this (?:area|region|place|view)|"
            r"that (?:area|region|place)|the (?:map|map view|current view|"
            r"same area))",
            re.sub(r"[.,!?]+$", "", words.strip()),
            re.I,
        )
    )


AREA_TYPES = re.compile(
    r"\b(?:protected area|key biodiversity area|biodiversity area|"
    r"nature reserve|forest reserve|reserve|national park|park|"
    r"indigenous (?:land|territory)|region|province|state|district)\s*$",
    re.I,
)


def _clean_name(text: str) -> str:
    text = re.sub(r"^(?:the|in)\s+", "", text.strip(), flags=re.I)
    text = AREA_TYPES.sub("", text).strip(" ,.")
    return re.sub(r"\s+", " ", text)


def place_search_names(words: str) -> list[str]:
    """The names to give to `search_aois`, in order, until one finds an
    area: the words of the decider, then a cleaned form, then the first
    name of the cleaned form. The cleaned form has no type word at the end
    of a name ("Corona Forestal protected area"), no possessive
    ("Indonesia's"), no text in brackets ("Cordoba (ARG)"), and a comma for
    "in" between two names ("Pocho in Cordoba"). The first name is the
    text before the first comma ("Corona Forestal" for "Corona Forestal
    protected area in Tenerife")."""
    cleaned = re.sub(r"\([^)]*\)", " ", words)
    cleaned = re.sub(r"(?<=\w)['’]s\b", "", cleaned)
    cleaned = re.sub(r"\s+in\s+(?=[A-ZÀ-Ý])", ", ", cleaned)
    parts = [_clean_name(part) for part in cleaned.split(",")]
    parts = [part for part in parts if part]
    names = [words, ", ".join(parts)]
    if len(parts) > 1:
        names.append(parts[0])
    return [name for name in dict.fromkeys(names) if name]


PERCENT = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*(?:%|percent\b|per cent\b)", re.I)
CANOPY_WORDS = re.compile(r"\b(?:canopy|density)\b", re.I)


def canopy_percent(prompt: str) -> Optional[float]:
    """The canopy cover that the request writes out: a percent with
    "canopy" or "density" in the 30 characters before or after it, e.g.
    "at 50% canopy" or "canopy over 60 percent". None when the request has
    no such percent. Other percents (clouds, loss) are not the canopy."""
    for m in PERCENT.finditer(prompt):
        near = prompt[max(0, m.start() - 30) : m.end() + 30]
        value = float(m.group(1))
        if CANOPY_WORDS.search(near) and 0 < value <= 100:
            return value
    return None


SNAP_NOTE_DISTANCE = 5


def snap_canopy(
    value: float, permitted: list[int]
) -> tuple[int, Optional[str]]:
    """The permitted canopy cover nearest to `value`, and a note when it is
    more than SNAP_NOTE_DISTANCE points from it. On a tie, the higher value."""
    nearest = min(permitted, key=lambda v: (abs(v - value), -v))
    note = None
    if abs(nearest - value) > SNAP_NOTE_DISTANCE:
        note = (
            f"The dataset has no {value:g}% canopy cover threshold. "
            f"Zap uses {nearest}%."
        )
    return nearest, note
