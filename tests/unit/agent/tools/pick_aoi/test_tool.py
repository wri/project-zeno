from unittest.mock import MagicMock

import pandas as pd
import pytest
from google.genai.errors import ServerError

from src.agent.config import AgentSettings
from src.agent.subagents.pick_aoi import Geocoder, pick_aoi
from src.agent.subagents.pick_aoi.tool import (
    AOIIndex,
    ExtractedPlace,
    PlaceQuery,
    _resolve_effective_subregion,
)
from src.agent.subagents.pick_aoi.types import AreaOfInterestType
from src.shared import geocoding_helpers
from src.shared.aoi_search import EXACT_TIER
from src.shared.decisions import Answer as DecisionAnswer
from src.shared.decisions import DecisionError
from src.shared.geocoding_helpers import (
    fetch_aoi_bbox,
    fetch_aoi_bbox_or_none,
)
from tests.unit.agent.tools.pick_aoi.conftest import (
    _lookup,
    _patch_search,
    _row,
    _SmallModelStub,
    _use_small_model,
    tool_module,
)

# ---------------------------------------------------------------------------
# _resolve_effective_subregion - per-country GADM depth override
# ---------------------------------------------------------------------------


def _aoi(src_id, source="gadm"):
    return AOIIndex(src_id=src_id, name=src_id, subtype="x", source=source)


def test_spain_provinces_override_to_district():
    """Spain's "provinces" are GADM's ADM2 (district), not ADM1 (state) - the
    LLM's naive "state" default must be corrected for this specific country."""
    result = _resolve_effective_subregion("state", "Province", _aoi("ESP"))
    assert result == ("district", True)


def test_canada_provinces_stay_state():
    result = _resolve_effective_subregion("state", "Province", _aoi("CAN"))
    assert result == ("state", True)


def test_no_admin_term_keeps_llm_guess():
    result = _resolve_effective_subregion("state", None, _aoi("ESP"))
    assert result == ("state", False)


def test_non_gadm_parent_keeps_llm_guess():
    """kba/wdpa/landmark parents have no GADM depth ambiguity to resolve."""
    result = _resolve_effective_subregion(
        "state", "Province", _aoi("P1", source="wdpa")
    )
    assert result == ("state", False)


def test_non_admin_subregion_unaffected():
    """country/kba/wdpa/landmark subregions are never depth-ambiguous."""
    result = _resolve_effective_subregion("kba", "Province", _aoi("ESP"))
    assert result == ("kba", False)


def test_unresolvable_term_keeps_llm_guess():
    """When the term doesn't resolve for this country, the resolved flag
    must be False - so the caller knows it's not safe to display the user's
    admin_term as the label for what is actually the LLM's generic guess."""
    result = _resolve_effective_subregion("state", "Xyzzyplonk", _aoi("ESP"))
    assert result == ("state", False)


def _fake_conn_context(captured, row):
    """A substitute for a pooled connection. It records the SQL and returns *row*."""

    class _FakeConn:
        async def execute(self, query, params=None):
            captured["sql"] = str(query)
            captured["params"] = params
            result = MagicMock()
            result.fetchone.return_value = row
            return result

    class _FakeConnContext:
        async def __aenter__(self):
            return _FakeConn()

        async def __aexit__(self, exc_type, exc, tb):
            return None

    return _FakeConnContext()


@pytest.mark.asyncio
async def test_fetch_aoi_bbox_unknown_source_returns_default():
    result = await fetch_aoi_bbox("unknown_source", "some_id")
    assert result == [-180.0, -90.0, 180.0, 90.0]


@pytest.mark.asyncio
async def test_fetch_aoi_bbox_reads_precomputed_bbox_for_every_source(
    monkeypatch,
):
    """One query reads aois for every source. No per-source bbox SQL remains."""
    captured = {}

    def fake_pool():
        return _fake_conn_context(captured, ([1.0, 2.0, 3.0, 4.0],))

    monkeypatch.setattr(
        geocoding_helpers, "get_connection_from_pool", fake_pool
    )

    for source in ("custom", "gadm", "kba"):
        assert await fetch_aoi_bbox(source, "some-id") == [
            1.0,
            2.0,
            3.0,
            4.0,
        ]
        assert "FROM aois" in captured["sql"]
        assert captured["params"]["source"] == source
        assert "some-id" in captured["params"]["src_ids"]
        # The antimeridian CASE ran for each row before. The build now computes
        # the bbox.
        assert "ST_ClipByBox2D" not in captured["sql"]


@pytest.mark.asyncio
async def test_fetch_aoi_bbox_no_row_returns_default(monkeypatch):
    def fake_pool():
        return _fake_conn_context({}, None)

    monkeypatch.setattr(
        geocoding_helpers, "get_connection_from_pool", fake_pool
    )

    result = await fetch_aoi_bbox("gadm", "NONEXISTENT")

    assert result == [-180.0, -90.0, 180.0, 90.0]


@pytest.mark.asyncio
async def test_fetch_aoi_bbox_null_bbox_returns_default(monkeypatch):
    """aois.bbox accepts a null. A null must not reach the bbox of the AOI."""

    def fake_pool():
        return _fake_conn_context({}, (None,))

    monkeypatch.setattr(
        geocoding_helpers, "get_connection_from_pool", fake_pool
    )

    assert await fetch_aoi_bbox("gadm", "BRA") == [-180.0, -90.0, 180.0, 90.0]


@pytest.mark.asyncio
@pytest.mark.parametrize("row", [None, (None,)], ids=["no_row", "null_bbox"])
async def test_fetch_aoi_bbox_or_none_returns_none_for_a_missing_bbox(
    monkeypatch, row
):
    """The imagery area check must not measure the world bbox."""

    def fake_pool():
        return _fake_conn_context({}, row)

    monkeypatch.setattr(
        geocoding_helpers, "get_connection_from_pool", fake_pool
    )

    assert await fetch_aoi_bbox_or_none("gadm", "BRA") is None


@pytest.mark.asyncio
async def test_fetch_aoi_bbox_or_none_unknown_source_returns_none():
    assert await fetch_aoi_bbox_or_none("unknown_source", "some_id") is None


# ---------------------------------------------------------------------------
# pick_aoi tool / Geocoder wiring — the thin tool delegates to the geocoding
# subagent, which extracts place(s) from the question then looks them up.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_pick_aoi_tool_resolves_via_geocoder(monkeypatch):
    """The tool takes only `question`: the subagent extracts the place,
    then runs the DB lookup. No places/subregion args from the caller."""

    async def fake_extract(self, question, aoi_type):
        return PlaceQuery(
            places=[ExtractedPlace(place="Para, Brazil")], subregion=None
        )

    async def fake_query_aoi_database(place_name, aoi_type, result_limit=10):
        return pd.DataFrame(
            [_row("BRA.14_1", "Para, Brazil", subtype="state-province")]
        )

    monkeypatch.setattr(Geocoder, "extract", fake_extract)
    monkeypatch.setattr(
        tool_module, "query_aoi_database", fake_query_aoi_database
    )

    command = await pick_aoi.ainvoke(
        {
            "args": {
                "question": "tree cover loss in Para, Brazil",
                "area_of_interest": "administrative area (country, state/region, country/subregion)",
                "state": {},
            },
            "id": "tc-1",
            "type": "tool_call",
        }
    )

    selection = command.update["aoi_selection"]
    assert selection["name"] == "Para, Brazil"
    assert selection["aois"][0]["src_id"] == "BRA.14_1"


@pytest.mark.asyncio
async def test_pick_aoi_tool_asks_for_clarification_when_no_place(
    monkeypatch,
):
    async def fake_extract(self, question, aoi_type):
        return PlaceQuery(places=[], subregion=None)

    monkeypatch.setattr(Geocoder, "extract", fake_extract)

    command = await pick_aoi.ainvoke(
        {
            "args": {
                "question": "show me tree cover loss",
                "area_of_interest": None,
                "state": {},
            },
            "id": "tc-2",
            "type": "tool_call",
        }
    )

    assert "aoi_selection" not in command.update
    assert "couldn't identify a place" in str(
        command.update["messages"][0].content
    )


@pytest.mark.asyncio
async def test_pick_aoi_does_not_search_a_named_concession(monkeypatch):
    async def fake_extract(self, question, aoi_type):
        return PlaceQuery(
            places=[ExtractedPlace(place="Riau")],
            subregion="oil_palm",
            named_concession=True,
        )

    async def fail_lookup(self, *args, **kwargs):
        raise AssertionError("a named concession must not be looked up")

    monkeypatch.setattr(Geocoder, "extract", fake_extract)
    monkeypatch.setattr(Geocoder, "lookup", fail_lookup)

    command = await pick_aoi.ainvoke(
        {
            "args": {
                "question": "Analyse the PT Example concession in Riau",
                "area_of_interest": None,
                "state": {},
            },
            "id": "tc-named",
            "type": "tool_call",
        }
    )

    assert "aoi_selection" not in command.update
    message = command.update["messages"][0]
    assert message.response_metadata["msg_type"] == "human_feedback"
    assert "click the concession" in message.content


@pytest.mark.asyncio
async def test_pick_aoi_logs_geocoding_miss_when_no_place_extracted(
    monkeypatch, captured_logs
):
    """A total extraction miss must be logged even though the tool message
    itself reports status="success" (it's a clarification, not an error)."""

    async def fake_extract(self, question, aoi_type):
        return PlaceQuery(places=[], subregion=None)

    monkeypatch.setattr(Geocoder, "extract", fake_extract)

    await pick_aoi.ainvoke(
        {
            "args": {
                "question": "show me tree cover loss",
                "area_of_interest": None,
                "state": {},
            },
            "id": "tc-2b",
            "type": "tool_call",
        }
    )

    assert {
        "event": "geocoding_miss",
        "log_level": "warning",
        "reason": "no_place_extracted",
        "question": "show me tree cover loss",
    } in captured_logs


@pytest.mark.asyncio
async def test_select_best_aoi_empty_candidates_returns_none():
    """The model-selection path, still reachable via AOI_NORMALIZER_ENABLED.

    When DB search returns zero rows, select_best_aoi should return None
    instead of crashing with 'single positional indexer is out-of-bounds'."""
    from src.agent.subagents.pick_aoi.tool import select_best_aoi

    result = await select_best_aoi("some question", pd.DataFrame())
    assert result is None


def _decision_fails(monkeypatch):
    """Make the Decisions API call fail, so the selection model picks."""

    async def failing_decide(*_args, **_kwargs):
        raise DecisionError("decisions call failed (503)")

    monkeypatch.setattr(tool_module, "decide", failing_decide)


def _decision_picks(monkeypatch, option, probability=0.9):
    """Make the decision model pick `option` ("source:src_id")."""
    asked = []

    async def fake_decide(input_text, questions, client=None):
        asked.append((input_text, questions))
        return {
            "area": DecisionAnswer(
                choice=option,
                probability=probability,
                probabilities={option: probability},
            )
        }

    monkeypatch.setattr(tool_module, "decide", fake_decide)
    return asked


_TWO_PARAS = pd.DataFrame(
    [
        _row("BRA.14_1", "Para, Brazil", subtype="state-province"),
        _row("SUR.1_1", "Para, Suriname", subtype="state-province"),
    ]
)


@pytest.mark.asyncio
async def test_select_best_aoi_uses_the_decision_model(monkeypatch):
    """The model-selection path, still reachable via AOI_NORMALIZER_ENABLED:
    the decision model chooses among the candidates, keyed by source and
    src_id, and no LLM is called."""
    _use_small_model(monkeypatch, _SmallModelStub())
    asked = _decision_picks(monkeypatch, "gadm:SUR.1_1")

    result = await tool_module.select_best_aoi("forest in Para", _TWO_PARAS)

    assert result.src_id == "SUR.1_1"
    ((input_text, questions),) = asked
    assert "forest in Para" in input_text
    assert questions["area"].options == {
        "gadm:BRA.14_1": "Para, Brazil (state-province, gadm)",
        "gadm:SUR.1_1": "Para, Suriname (state-province, gadm)",
    }


@pytest.mark.asyncio
async def test_select_best_aoi_one_candidate_needs_no_call(monkeypatch):
    """A choice question needs two options: one candidate is the answer."""
    _use_small_model(monkeypatch, _SmallModelStub())
    _decision_fails(monkeypatch)

    result = await tool_module.select_best_aoi(
        "some question", _TWO_PARAS.head(1)
    )

    assert result.src_id == "BRA.14_1"


@pytest.mark.asyncio
async def test_select_best_aoi_bad_src_id_returns_none(monkeypatch):
    """The selection model is the fallback when the decision call fails.

    When the LLM picks a src_id that isn't among the candidates,
    select_best_aoi should return None instead of crashing on .iloc[0]."""

    _use_small_model(monkeypatch, _SmallModelStub("does-not-exist"))
    _decision_fails(monkeypatch)

    candidates = _TWO_PARAS
    result = await tool_module.select_best_aoi("some question", candidates)
    assert result is None


@pytest.mark.asyncio
async def test_select_best_aoi_survives_a_transient_503(monkeypatch):
    """The fallback selection model: Gemini answers 503 UNAVAILABLE under high demand. One such answer
    must not fail the whole pick_aoi call: the selection is retried."""
    unavailable = ServerError(
        503, {"error": {"code": 503, "status": "UNAVAILABLE"}}
    )
    model = _SmallModelStub("BRA.14_1", failures=[unavailable])
    _use_small_model(monkeypatch, model)
    _decision_fails(monkeypatch)

    candidates = _TWO_PARAS
    result = await tool_module.select_best_aoi("some question", candidates)

    assert result.src_id == "BRA.14_1"
    assert model.calls == 2


@pytest.mark.asyncio
async def test_pick_aoi_returns_no_match_when_db_search_empty(
    monkeypatch, captured_logs
):
    """When the DB returns no candidates, pick_aoi should return a helpful
    message instead of crashing."""

    async def fake_extract(self, question, aoi_type):
        return PlaceQuery(
            places=[ExtractedPlace(place="Nonexistent Place")], subregion=None
        )

    async def fake_query_aoi_database(place_name, aoi_type, result_limit=10):
        return pd.DataFrame()  # empty results

    monkeypatch.setattr(Geocoder, "extract", fake_extract)
    monkeypatch.setattr(
        tool_module, "query_aoi_database", fake_query_aoi_database
    )

    command = await pick_aoi.ainvoke(
        {
            "args": {
                "question": "trees around Nonexistent Place",
                "area_of_interest": None,
                "state": {},
            },
            "id": "tc-3",
            "type": "tool_call",
        }
    )

    assert "aoi_selection" not in command.update
    assert (
        "no matching location"
        in str(command.update["messages"][0].content).lower()
    )
    assert {
        "event": "geocoding_miss",
        "log_level": "warning",
        "reason": "no_candidates",
        "question": "trees around Nonexistent Place",
        "unmatched_places": ["Nonexistent Place"],
    } in captured_logs


@pytest.mark.asyncio
async def test_pick_aoi_reports_unmatched_places_alongside_matches(
    monkeypatch, captured_logs
):
    """When some places match and others don't, pick_aoi should still return
    the matches but name the place(s) it couldn't find rather than silently
    dropping them."""

    async def fake_extract(self, question, aoi_type):
        return PlaceQuery(
            places=[
                ExtractedPlace(place="Para, Brazil"),
                ExtractedPlace(place="Nonexistent Place"),
            ],
            subregion=None,
        )

    async def fake_query_aoi_database(place_name, aoi_type, result_limit=10):
        if place_name == "Para, Brazil":
            return pd.DataFrame(
                [_row("BRA.14_1", "Para, Brazil", subtype="state-province")]
            )
        return pd.DataFrame()

    monkeypatch.setattr(Geocoder, "extract", fake_extract)
    monkeypatch.setattr(
        tool_module, "query_aoi_database", fake_query_aoi_database
    )

    command = await pick_aoi.ainvoke(
        {
            "args": {
                "question": (
                    "tree cover loss in Para, Brazil and Nonexistent Place"
                ),
                "area_of_interest": None,
                "state": {},
            },
            "id": "tc-4",
            "type": "tool_call",
        }
    )

    selection = command.update["aoi_selection"]
    assert selection["aois"][0]["src_id"] == "BRA.14_1"
    assert "Nonexistent Place" in str(command.update["messages"][0].content)
    assert {
        "event": "geocoding_partial_miss",
        "log_level": "warning",
        "question": "tree cover loss in Para, Brazil and Nonexistent Place",
        "unmatched_places": ["Nonexistent Place"],
        "matched_places": ["Para, Brazil"],
    } in captured_logs


# ---------------------------------------------------------------------------
# Extraction shape (PZB-1272) — normalisation rides on the extract call.
# ---------------------------------------------------------------------------


def test_an_extracted_place_needs_only_a_place_name():
    """Every normalisation field is additive, so an un-normalised place is
    still a valid one — that is what makes the kill switch a no-op."""
    place = ExtractedPlace(place="Brazil")

    assert place.place == "Brazil"
    assert place.canonical == ""
    assert place.alternatives == []
    assert place.area_type is None


def test_an_extracted_place_carries_normalisation_and_a_type():
    place = ExtractedPlace(
        place="Botum Sakor National Park",
        canonical="Botum Sakor",
        alternatives=["Parque Nacional Botum Sakor"],
        # The model emits the enum's value as a string.
        area_type="protected area, park, or reserve",
    )
    query = PlaceQuery(places=[place], subregion=None)

    assert query.places[0].area_type == AreaOfInterestType.WDPA
    assert query.places[0].canonical == "Botum Sakor"


# ---------------------------------------------------------------------------
# Multi-term search (PZB-1272) — one query per term, merged and deduplicated.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_single_term_search_is_unchanged(monkeypatch):
    calls = _patch_search(monkeypatch, {"Brazil": [_row("BRA", "Brazil")]})

    merged, primary = await tool_module.query_aoi_database_multiterm(
        ["Brazil"], None
    )

    assert calls == [("Brazil", None, 10)]
    assert list(merged["src_id"]) == ["BRA"]
    assert primary.equals(merged)


@pytest.mark.asyncio
async def test_every_term_is_searched_and_the_results_merged(monkeypatch):
    _patch_search(
        monkeypatch,
        {
            "Ivory Coast": [_row("NZL.12_1", "West Coast, New Zealand")],
            "Cote d'Ivoire": [_row("CIV", "Côte d'Ivoire")],
        },
    )

    merged, primary = await tool_module.query_aoi_database_multiterm(
        ["Ivory Coast", "Cote d'Ivoire"], None
    )

    assert set(merged["src_id"]) == {"NZL.12_1", "CIV"}
    # The ambiguity check must only ever see what the place name itself
    # retrieved, so the primary frame stays the first term's result.
    assert list(primary["src_id"]) == ["NZL.12_1"]


@pytest.mark.asyncio
async def test_a_row_matched_by_two_terms_appears_once_at_its_best_score(
    monkeypatch,
):
    _patch_search(
        monkeypatch,
        {
            "Brazil": [_row("BRA", "Brazil", score=0.6)],
            "Brasil": [_row("BRA", "Brazil", score=0.9)],
        },
    )

    merged, _ = await tool_module.query_aoi_database_multiterm(
        ["Brazil", "Brasil"], None
    )

    assert len(merged) == 1
    assert merged.iloc[0]["similarity_score"] == 0.9


@pytest.mark.asyncio
async def test_a_row_one_term_matched_as_written_is_not_a_guess(monkeypatch):
    # The corrected copy outscores the as-written one (a context hit), so it
    # is the copy the merge keeps; the row must still not count as a guess.
    _patch_search(
        monkeypatch,
        {
            "Victoria": [_row("AUS.10_1", "Victoria, Australia", score=0.5)],
            "Victorria, Australia": [
                _row(
                    "AUS.10_1",
                    "Victoria, Australia",
                    score=0.56,
                    corrected=True,
                    context_hit=True,
                )
            ],
        },
    )

    merged, _ = await tool_module.query_aoi_database_multiterm(
        ["Victoria", "Victorria, Australia"], None
    )

    assert len(merged) == 1
    row = merged.iloc[0]
    assert row["similarity_score"] == 0.56
    assert not row["corrected"]


@pytest.mark.asyncio
async def test_a_row_every_term_corrected_stays_a_guess(monkeypatch):
    _patch_search(
        monkeypatch,
        {
            "Victorria": [
                _row("AUS.10_1", "Victoria, Australia", corrected=True)
            ],
            "Viktorria": [
                _row(
                    "AUS.10_1",
                    "Victoria, Australia",
                    score=0.6,
                    corrected=True,
                )
            ],
        },
    )

    merged, _ = await tool_module.query_aoi_database_multiterm(
        ["Victorria", "Viktorria"], None
    )

    assert len(merged) == 1
    assert merged.iloc[0]["corrected"]


@pytest.mark.asyncio
async def test_terms_matching_different_sources_are_all_returned(monkeypatch):
    _patch_search(
        monkeypatch,
        {
            "Leuser": [_row("IDN.1_1", "Aceh, Indonesia")],
            "Gunung Leuser": [
                _row(
                    "1251",
                    "Gunung Leuser, National Park, IDN",
                    source="wdpa",
                    subtype="protected-area",
                )
            ],
        },
    )

    merged, _ = await tool_module.query_aoi_database_multiterm(
        ["Leuser", "Gunung Leuser"], None
    )

    assert set(merged["source"]) == {"gadm", "wdpa"}


@pytest.mark.asyncio
async def test_no_term_matching_anything_yields_an_empty_frame(monkeypatch):
    _patch_search(monkeypatch, {})

    merged, primary = await tool_module.query_aoi_database_multiterm(
        ["Nowhere", "Nowhere at all"], None
    )

    assert merged.empty
    assert primary.empty


@pytest.mark.asyncio
async def test_searching_without_a_term_is_a_programming_error(monkeypatch):
    _patch_search(monkeypatch, {})

    with pytest.raises(ValueError, match="needs a search term"):
        await tool_module.query_aoi_database_multiterm([], None)


# ---------------------------------------------------------------------------
# Geocoder.lookup wiring (PZB-1272) — normalised terms, per-place source
# narrowing, deterministic selection, and the kill switch.
# ---------------------------------------------------------------------------

_BOTUM_SAKOR = ExtractedPlace(
    place="Botum Sakor National Park",
    canonical="Botum Sakor",
    alternatives=["Parque Nacional Botum Sakor"],
    area_type=AreaOfInterestType.WDPA,
)

_FOREIGN_PARKS = [
    _row("555", "Boma, National Park, SSD", "wdpa", "protected-area"),
    _row("556", "Bako, National Park, MYS", "wdpa", "protected-area"),
]
_BOTUM_SAKOR_ROW = [
    _row(
        "478405",
        "Botum Sakor, ឧទ្យានជាតិ ដើម, KHM",
        "wdpa",
        "protected-area",
    )
]


@pytest.mark.asyncio
async def test_selection_never_calls_a_model_and_is_repeatable(monkeypatch):
    _patch_search(
        monkeypatch,
        {
            "Botum Sakor National Park": _FOREIGN_PARKS,
            "Botum Sakor": _BOTUM_SAKOR_ROW,
            "Parque Nacional Botum Sakor": _BOTUM_SAKOR_ROW,
        },
    )
    _use_small_model(monkeypatch, _SmallModelStub())

    picks = []
    for _ in range(2):
        command = await _lookup([_BOTUM_SAKOR])
        picks.append(command.update["aoi_selection"]["aois"][0]["src_id"])

    # The canonical leaf name finds the row the user's wording cannot, and
    # the same candidates always yield the same AOI.
    assert picks == ["478405", "478405"]


@pytest.mark.asyncio
async def test_normalisation_searches_the_canonical_and_alternative_names(
    monkeypatch,
):
    calls = _patch_search(monkeypatch, {"Botum Sakor": _BOTUM_SAKOR_ROW})

    await _lookup([_BOTUM_SAKOR])

    assert [call[0] for call in calls] == [
        "Botum Sakor National Park",
        "Botum Sakor",
        "Parque Nacional Botum Sakor",
    ]
    assert {call[1] for call in calls} == {AreaOfInterestType.WDPA}


@pytest.mark.asyncio
async def test_the_kill_switch_restores_the_single_term_model_pick(
    monkeypatch,
):
    calls = _patch_search(
        monkeypatch, {"Botum Sakor National Park": _FOREIGN_PARKS}
    )
    monkeypatch.setattr(AgentSettings, "aoi_normalizer_enabled", False)

    asked = []

    async def fake_select_best_aoi(question, candidate_aois):
        asked.append(question)
        return AOIIndex(**_FOREIGN_PARKS[0])

    monkeypatch.setattr(tool_module, "select_best_aoi", fake_select_best_aoi)

    command = await _lookup(
        [_BOTUM_SAKOR],
        question="tree cover in Botum Sakor National Park",
    )

    # Only the extracted place name is searched, the inferred type is
    # ignored, and the model chooses again.
    assert [call[0] for call in calls] == ["Botum Sakor National Park"]
    assert [call[1] for call in calls] == [None]
    assert asked == ["tree cover in Botum Sakor National Park"]
    assert command.update["aoi_selection"]["aois"][0]["src_id"] == "555"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "aoi_type,searched_type",
    [
        (None, AreaOfInterestType.WDPA),
        (AreaOfInterestType.GADM, AreaOfInterestType.GADM),
    ],
    ids=["inferred", "explicit-wins"],
)
async def test_an_explicit_area_of_interest_beats_the_inferred_type(
    monkeypatch, aoi_type, searched_type
):
    """The caller's type wins; the inferred one only fills a gap."""
    calls = _patch_search(monkeypatch, {"Botum Sakor": _BOTUM_SAKOR_ROW})

    await _lookup([_BOTUM_SAKOR], aoi_type=aoi_type)

    assert {call[1] for call in calls} == {searched_type}


# A child-source row whose name ends in the parent's country code: a search
# for "Ecuador" narrowed to the landmark source finds it, weakly.
_ACHUAR_ROW = _row(
    "ECU201",
    "Achuar, Tierra Comunitaría, ECU",
    "landmark",
    "indigenous-and-community-land",
)
_ECUADOR_ROW = _row("ECU", "Ecuador", tier=EXACT_TIER)


def _patch_subregions(monkeypatch, children):
    """Patch the subregion expansion and record every call it receives.

    Returns the list of `(subregion, parent_source, parent_src_id)` calls.
    """
    calls: list[tuple] = []

    async def fake_query_subregion_database(subregion_name, source, src_id):
        calls.append((subregion_name, source, src_id))
        return pd.DataFrame(children)

    monkeypatch.setattr(
        tool_module,
        "query_subregion_database",
        fake_query_subregion_database,
    )
    return calls


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "aoi_type,subregion",
    [
        (AreaOfInterestType.LANDMARK, "landmark"),
        (AreaOfInterestType.KBA, "kba"),
        (AreaOfInterestType.WDPA, "wdpa"),
    ],
    ids=["landmark", "kba", "wdpa"],
)
async def test_a_subregion_request_does_not_narrow_the_parent_to_the_child_type(
    monkeypatch, aoi_type, subregion
):
    """ "All indigenous lands in Ecuador": the caller passes the landmark type,
    which names the children. The parent must still resolve to the country,
    not to a landmark whose name happens to end in "ECU"."""

    def by_source(place_name, searched_type):
        return [_ACHUAR_ROW] if searched_type is not None else [_ECUADOR_ROW]

    searches = _patch_search(monkeypatch, by_source)
    expansions = _patch_subregions(
        monkeypatch,
        [
            {
                "name": f"Child {i}",
                "subtype": "kba",
                "source": subregion,
                "src_id": str(i),
            }
            for i in range(3)
        ],
    )

    command = await _lookup(
        [ExtractedPlace(place="Ecuador")],
        subregion=subregion,
        aoi_type=aoi_type,
    )

    assert {call[1] for call in searches} == {None}
    assert expansions == [(subregion, "gadm", "ECU")]
    assert len(command.update["aoi_selection"]["aois"]) == 3


@pytest.mark.asyncio
async def test_a_child_shared_by_two_parents_is_selected_once(monkeypatch):
    """A concession that crosses the Ecuador-Peru border overlaps both
    parents. The analytics API rejects duplicate feature ids, so the child
    must be in the selection once only."""
    _patch_search(
        monkeypatch,
        {
            "Ecuador": [_ECUADOR_ROW],
            "Peru": [_row("PER", "Peru", tier=EXACT_TIER)],
        },
    )
    expansions = _patch_subregions(
        monkeypatch,
        [
            {
                "name": "Border concession",
                "subtype": "oil-palm-concession",
                "source": "oil_palm",
                "src_id": "42",
            }
        ],
    )

    command = await _lookup(
        [ExtractedPlace(place="Ecuador"), ExtractedPlace(place="Peru")],
        subregion="oil_palm",
    )

    assert len(expansions) == 2
    aois = command.update["aoi_selection"]["aois"]
    assert [(aoi["source"], aoi["src_id"]) for aoi in aois] == [
        ("oil_palm", "42")
    ]


@pytest.mark.asyncio
async def test_a_subregion_parent_keeps_its_inferred_type(monkeypatch):
    """Dropping the caller's type for the parent leaves the type the
    geocoder inferred for the place in force."""
    searches = _patch_search(monkeypatch, {"Ecuador": [_ECUADOR_ROW]})
    _patch_subregions(
        monkeypatch,
        [{"name": "Child", "subtype": "kba", "source": "kba", "src_id": "1"}],
    )

    await _lookup(
        [ExtractedPlace(place="Ecuador", area_type=AreaOfInterestType.GADM)],
        subregion="kba",
        aoi_type=AreaOfInterestType.KBA,
    )

    assert {call[1] for call in searches} == {AreaOfInterestType.GADM}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "area_type,subregion",
    [
        (AreaOfInterestType.LANDMARK, "landmark"),
        (AreaOfInterestType.KBA, "kba"),
        (AreaOfInterestType.WDPA, "wdpa"),
    ],
    ids=["landmark", "kba", "wdpa"],
)
async def test_a_parent_inferred_with_the_child_type_is_searched_untyped(
    monkeypatch, area_type, subregion
):
    """ "Peru's Indigenous territories": the extraction sometimes gives Peru
    the landmark type of its children. The parent must still resolve to the
    country, not to a landmark whose name starts with "Peru"."""

    def by_source(place_name, searched_type):
        return [_ACHUAR_ROW] if searched_type is not None else [_ECUADOR_ROW]

    searches = _patch_search(monkeypatch, by_source)
    expansions = _patch_subregions(
        monkeypatch,
        [
            {
                "name": f"Child {i}",
                "subtype": "kba",
                "source": subregion,
                "src_id": str(i),
            }
            for i in range(3)
        ],
    )

    command = await _lookup(
        [ExtractedPlace(place="Ecuador", area_type=area_type)],
        subregion=subregion,
    )

    # One typed search finds no area named "Ecuador" in the child source,
    # so the parent itself is searched untyped.
    assert [call[1] for call in searches] == [area_type, None]
    assert expansions == [(subregion, "gadm", "ECU")]
    assert len(command.update["aoi_selection"]["aois"]) == 3


@pytest.mark.asyncio
async def test_a_parent_named_in_the_child_source_keeps_its_type(monkeypatch):
    """WDPA areas nest (a biosphere reserve holds national parks), so a WDPA
    parent of WDPA children is real. Untyped, the admin units that share the
    parent's leaf name ("San Rafael") can crowd it out of the results, and
    one of them becomes the parent."""
    reserve = _row("1001", "San Rafael", "wdpa", "protected-area")
    district = _row(
        "ARG.13.17_1",
        "San Rafael, Mendoza, Argentina",
        subtype="district-county",
    )

    def by_source(place_name, searched_type):
        return [reserve] if searched_type is not None else [district]

    _patch_search(monkeypatch, by_source)
    expansions = _patch_subregions(
        monkeypatch,
        [
            {
                "name": f"Park {i}",
                "subtype": "protected-area",
                "source": "wdpa",
                "src_id": str(i),
            }
            for i in range(3)
        ],
    )

    await _lookup(
        [
            ExtractedPlace(
                place="San Rafael Biosphere Reserve",
                canonical="San Rafael",
                area_type=AreaOfInterestType.WDPA,
            )
        ],
        subregion="wdpa",
    )

    assert expansions == [("wdpa", "wdpa", "1001")]


@pytest.mark.asyncio
async def test_without_a_subregion_the_callers_type_still_narrows(
    monkeypatch,
):
    """A single landmark ("deforestation in Achuar") is still searched in
    the source the caller named."""
    searches = _patch_search(monkeypatch, {"Achuar, Ecuador": [_ACHUAR_ROW]})

    command = await _lookup(
        [ExtractedPlace(place="Achuar, Ecuador")],
        aoi_type=AreaOfInterestType.LANDMARK,
    )

    assert {call[1] for call in searches} == {AreaOfInterestType.LANDMARK}
    assert command.update["aoi_selection"]["aois"][0]["src_id"] == "ECU201"


@pytest.mark.asyncio
async def test_a_narrowed_search_that_finds_nothing_retries_every_source(
    monkeypatch,
):
    """A wrong inferred type must not cost recall."""

    def only_unrestricted(place_name, aoi_type):
        if aoi_type is not None:
            return []
        return [
            _row("KHM.4_1", "Koh Kong, Cambodia", subtype="state-province")
        ]

    calls = _patch_search(monkeypatch, only_unrestricted)

    command = await _lookup([_BOTUM_SAKOR])

    narrowed = [call for call in calls if call[1] is not None]
    unrestricted = [call for call in calls if call[1] is None]
    assert len(narrowed) == 3 and len(unrestricted) == 3
    assert command.update["aoi_selection"]["aois"][0]["src_id"] == "KHM.4_1"


@pytest.mark.asyncio
async def test_an_ambiguity_nudge_ignores_rows_an_alternative_found(
    monkeypatch,
):
    """The aoi_choice round-trip must stay finite.

    Clicking an option resubmits its display string, which is re-resolved by
    the same search. If a choice could be offered over rows that only an
    invented alternative spelling retrieved, the same choice would come back
    forever.
    """
    _patch_search(
        monkeypatch,
        {
            "Puri, India": [
                _row(
                    "IND.26.26_1",
                    "Puri, Odisha, India",
                    subtype="district-county",
                )
            ],
            "Puri Town": [
                _row(
                    "SLE.1.2_1",
                    "Puri, Sierra Leone",
                    subtype="district-county",
                )
            ],
        },
    )

    command = await _lookup(
        [
            ExtractedPlace(
                place="Puri, India",
                canonical="Puri, India",
                alternatives=["Puri Town"],
            )
        ],
        question="deforestation in Puri, India",
    )

    assert "nudge" not in command.update
    assert (
        command.update["aoi_selection"]["aois"][0]["src_id"] == "IND.26.26_1"
    )


@pytest.mark.asyncio
async def test_an_ambiguity_nudge_still_fires_for_the_place_name_itself(
    monkeypatch,
):
    _patch_search(
        monkeypatch,
        {
            "Puri": [
                _row(
                    "IND.26.26_1",
                    "Puri, Odisha, India",
                    subtype="district-county",
                ),
                _row(
                    "SLE.1.2_1",
                    "Puri, Sierra Leone",
                    subtype="district-county",
                ),
            ]
        },
    )

    command = await _lookup(
        [ExtractedPlace(place="Puri")],
        question="deforestation in Puri",
    )

    assert command.update["nudge"]["type"] == "aoi_choice"
    assert len(command.update["nudge"]["options"]) == 2


@pytest.mark.asyncio
async def test_a_place_given_with_its_parent_raises_no_nudge(monkeypatch):
    """ "Puri, India" is already disambiguated by the user.

    The search ranks the parent's match first and still returns the other
    countries' Puris below it, which is not a question to put back.
    """
    _patch_search(
        monkeypatch,
        {
            "Puri, India": [
                _row(
                    "IND.26.26_1",
                    "Puri, Odisha, India",
                    subtype="district-county",
                ),
                _row(
                    "SLE.1.2_1",
                    "Puri, Sierra Leone",
                    subtype="district-county",
                ),
            ]
        },
    )

    command = await _lookup(
        [ExtractedPlace(place="Puri, India")],
        question="deforestation in Puri, India",
    )

    assert "nudge" not in command.update
    assert (
        command.update["aoi_selection"]["aois"][0]["src_id"] == "IND.26.26_1"
    )


@pytest.mark.asyncio
async def test_each_place_is_searched_with_its_own_terms(monkeypatch):
    calls = _patch_search(
        monkeypatch,
        {
            "Ivory Coast": [],
            "Côte d'Ivoire": [_row("CIV", "Côte d'Ivoire")],
            "Ghana": [_row("GHA", "Ghana")],
        },
    )

    command = await _lookup(
        [
            ExtractedPlace(
                place="Ivory Coast",
                canonical="Côte d'Ivoire",
                alternatives=["Ivory Coast"],
            ),
            ExtractedPlace(place="Ghana", canonical="Ghana"),
        ],
        question="compare forest loss in Ivory Coast and Ghana",
    )

    # "Ivory Coast" is not repeated as an alternative of itself.
    assert [call[0] for call in calls] == [
        "Ivory Coast",
        "Côte d'Ivoire",
        "Ghana",
    ]
    assert {
        aoi["src_id"] for aoi in command.update["aoi_selection"]["aois"]
    } == {"CIV", "GHA"}


@pytest.mark.asyncio
async def test_a_place_resolved_only_by_an_alternative_raises_no_nudge(
    monkeypatch,
):
    """A new state: the place name matched nothing, an alternative did.

    Before multi-term search an empty candidate frame always meant no
    selection, so the ambiguity check never ran against one.
    """
    _patch_search(
        monkeypatch,
        {
            "United States of America": [
                _row(
                    "USA.6_1",
                    "Colorado, United States",
                    subtype="state-province",
                )
            ]
        },
    )

    command = await _lookup(
        [
            ExtractedPlace(
                place="Colorado, USA",
                canonical="United States of America",
            )
        ],
        question="forest loss in Colorado",
    )

    assert "nudge" not in command.update
    assert command.update["aoi_selection"]["aois"][0]["src_id"] == "USA.6_1"


@pytest.mark.asyncio
async def test_a_less_prominent_namesake_raises_no_nudge(monkeypatch):
    """Scotland is a state; the US districts called Scotland are not a
    question to ask back. The search now returns every namesake, so the
    nudge weighs prominence."""
    _patch_search(
        monkeypatch,
        {
            "Scotland": [
                _row(
                    "GBR.3_1",
                    "Scotland, United Kingdom",
                    subtype="state-province",
                ),
                _row(
                    "USA.7.8_1",
                    "Scotland, Windham, Connecticut, United States",
                    subtype="district-county",
                ),
            ]
        },
    )

    command = await _lookup(
        [ExtractedPlace(place="Scotland")], question="peatland in Scotland"
    )

    assert "nudge" not in command.update
    assert command.update["aoi_selection"]["aois"][0]["src_id"] == "GBR.3_1"


@pytest.mark.asyncio
async def test_namesakes_of_the_same_prominence_still_nudge(monkeypatch):
    _patch_search(
        monkeypatch,
        {
            "Amazonas": [
                _row("BRA.4_1", "Amazonas, Brazil", subtype="state-province"),
                _row("PER.1_1", "Amazonas, Peru", subtype="state-province"),
            ]
        },
    )

    command = await _lookup(
        [ExtractedPlace(place="Amazonas")], question="forest loss in Amazonas"
    )

    assert command.update["nudge"]["type"] == "aoi_choice"
    assert len(command.update["nudge"]["options"]) == 2


@pytest.mark.asyncio
async def test_a_name_that_merely_starts_with_the_leaf_is_no_namesake(
    monkeypatch,
):
    """ "Parisi" is not a Paris to choose between."""
    _patch_search(
        monkeypatch,
        {
            "Paris": [
                _row(
                    "FRA.8.3_1",
                    "Paris, Île-de-France, France",
                    subtype="district-county",
                ),
                _row(
                    "BRA.25.380_1",
                    "Parisi, São Paulo, Brazil",
                    subtype="district-county",
                ),
            ]
        },
    )

    command = await _lookup(
        [ExtractedPlace(place="Paris")], question="tree cover in Paris"
    )

    assert "nudge" not in command.update
    assert command.update["aoi_selection"]["aois"][0]["src_id"] == "FRA.8.3_1"


@pytest.mark.asyncio
async def test_nudge_options_keep_to_the_prominence_floor(monkeypatch):
    """The Colombian municipality is neither the trigger nor an option."""
    _patch_search(
        monkeypatch,
        {
            "Amazonas": [
                _row("BRA.4_1", "Amazonas, Brazil", subtype="state-province"),
                _row("PER.1_1", "Amazonas, Peru", subtype="state-province"),
                _row(
                    "COL.3.1_1",
                    "Amazonas, Caquetá, Colombia",
                    subtype="municipality",
                ),
            ]
        },
    )

    command = await _lookup(
        [ExtractedPlace(place="Amazonas")], question="forest loss in Amazonas"
    )

    assert [c["src_id"] for c in command.update["nudge"]["data"]] == [
        "BRA.4_1",
        "PER.1_1",
    ]


@pytest.mark.asyncio
async def test_a_countrys_own_rows_are_not_another_country(monkeypatch):
    """São Tomé the district against São Tomé and Príncipe the country is
    not a choice between countries."""
    _patch_search(
        monkeypatch,
        {
            "São Tomé": [
                # As the search reports them: an exact leaf against a token
                # match.
                _row(
                    "STP.1_1",
                    "São Tomé, São Tomé and Príncipe",
                    subtype="state-province",
                    tier=EXACT_TIER,
                ),
                _row("STP", "São Tomé and Príncipe", subtype="country"),
            ]
        },
    )

    command = await _lookup(
        [ExtractedPlace(place="São Tomé")], question="mangroves in São Tomé"
    )

    assert "nudge" not in command.update
    assert command.update["aoi_selection"]["aois"][0]["src_id"] == "STP.1_1"


@pytest.mark.asyncio
async def test_a_country_nudges_against_a_namesake_state_elsewhere(
    monkeypatch,
):
    _patch_search(
        monkeypatch,
        {
            "Georgia": [
                _row("GEO", "Georgia", subtype="country"),
                _row(
                    "USA.11_1",
                    "Georgia, United States",
                    subtype="state-province",
                ),
            ]
        },
    )

    command = await _lookup(
        [ExtractedPlace(place="Georgia")], question="peach orchards in Georgia"
    )

    assert command.update["nudge"]["type"] == "aoi_choice"
    assert len(command.update["nudge"]["options"]) == 2


@pytest.mark.asyncio
async def test_a_pick_reached_only_by_correction_is_offered_not_selected(
    monkeypatch,
):
    """ "Kashmir" is not in the corpus; the search's closest guess is a
    Persian reserve one edit away. A guess is a question, not a map."""
    _patch_search(
        monkeypatch,
        {
            "Kashmir": [
                _row(
                    "555",
                    "Bagh-e-Keshmir, Protected Area, IRN",
                    source="wdpa",
                    subtype="protected-area",
                    score=0.2,
                    corrected=True,
                )
            ]
        },
    )

    command = await _lookup(
        [ExtractedPlace(place="Kashmir")], question="glaciers in Kashmir"
    )

    assert "aoi_selection" not in command.update
    message = str(command.update["messages"][0].content)
    assert message.startswith("No matching location was found for: Kashmir")
    assert "closest stored names: Bagh-e-Keshmir" in message


@pytest.mark.asyncio
async def test_a_guessed_place_is_skipped_beside_a_matched_one(monkeypatch):
    _patch_search(
        monkeypatch,
        {
            "Kenya": [_row("KEN", "Kenya", subtype="country", score=0.8)],
            "Coral Triangle": [
                _row(
                    "AUS.3_1",
                    "Coral Sea Islands Territory, Australia",
                    subtype="state-province",
                    score=0.27,
                    corrected=True,
                ),
                _row(
                    "9",
                    "Coral Sea Islands, Coral Sea Islands, AUS",
                    source="kba",
                    subtype="key-biodiversity-area",
                    score=0.2,
                    corrected=True,
                ),
            ],
        },
    )

    command = await _lookup(
        [
            ExtractedPlace(place="Kenya"),
            ExtractedPlace(place="Coral Triangle"),
        ],
        question="reefs in Kenya and the Coral Triangle",
    )

    aois = command.update["aoi_selection"]["aois"]
    assert [a["src_id"] for a in aois] == ["KEN"]
    message = str(command.update["messages"][0].content)
    assert "No match found for: Coral Triangle" in message
    assert (
        "closest stored names: Coral Sea Islands Territory, Australia; "
        "Coral Sea Islands, Coral Sea Islands, AUS" in message
    )


@pytest.mark.asyncio
async def test_a_resubmitted_nudge_option_is_searched_without_its_decoration(
    monkeypatch,
):
    """An ``aoi_choice`` option comes back verbatim as the next question, and
    the search must see only the name."""
    calls = _patch_search(
        monkeypatch,
        {
            "Paris, Île-de-France, France": [
                _row(
                    "FRA.8.3_1",
                    "Paris, Île-de-France, France",
                    subtype="district-county",
                )
            ]
        },
    )

    command = await _lookup(
        [
            ExtractedPlace(
                place="Paris, Île-de-France, France - (district-county) [FRA]"
            )
        ],
        question="Paris, Île-de-France, France - (district-county) [FRA]",
    )

    assert [call[0] for call in calls] == ["Paris, Île-de-France, France"]
    assert command.update["aoi_selection"]["aois"][0]["src_id"] == "FRA.8.3_1"
