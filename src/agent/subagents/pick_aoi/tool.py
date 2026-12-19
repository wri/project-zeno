import asyncio
import re
from typing import (
    Annotated,
    Any,
    Dict,
    Literal,
    NamedTuple,
    Optional,
    Sequence,
    Tuple,
)

import pandas as pd
from dotenv import load_dotenv
from langchain_core.messages import ToolMessage
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.tools import tool
from langchain_core.tools.base import InjectedToolCallId
from langgraph.prebuilt import InjectedState
from langgraph.types import Command
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from src.agent.config import AgentSettings
from src.agent.i18n import t
from src.agent.language import DEFAULT_LANGUAGE
from src.agent.llms import resilient_output
from src.agent.subagents.pick_aoi.aoi_catalog import (
    analytics_aois,
    aois_from_analytics_api,
)
from src.agent.subagents.pick_aoi.global_queries import (
    handle_global_request,
    is_global_request,
)
from src.agent.subagents.pick_aoi.prompts import GEOCODER_PROMPT
from src.agent.subagents.pick_aoi.scoring import best_candidate_row, leaf_key
from src.agent.subagents.pick_aoi.selection_name_util import (
    build_selection_name,
)
from src.agent.subagents.pick_aoi.types import (
    AreaOfInterestType,
    aoi_to_table,
)
from src.agent.subagents.progress import emit_progress
from src.agent.tool_spec import ToolCategory, ToolSpec
from src.agent.tools.send_nudge import NUDGE_ALREADY_SET_NOTE
from src.shared.aoi_search import (
    MAX_SEARCH_NAME_CHARS,
    parse_search_text,
    search_aois,
)
from src.shared.aoi_search_sql import HIERARCHY_SCORES
from src.shared.database import get_connection_from_pool
from src.shared.decisions import MAX_OPTIONS as MAX_DECISION_OPTIONS
from src.shared.decisions import DecisionError, decide
from src.shared.decisions import Question as DecisionQuestion
from src.shared.gadm_admin_types import GadmAdminTerm, resolve_gadm_admin_level
from src.shared.geocoding_helpers import (
    AOI_SOURCE_ID_COLUMNS,
    CONCESSION_SOURCES,
    SUBREGION_TO_SUBTYPE_MAPPING,
    stored_source_ids,
)
from src.shared.logging_config import get_logger
from src.shared.request_context import current_user_id

RESULT_LIMIT = 10
SUBREGION_LIMIT_ADMIN = 1000
SUBREGION_LIMIT = 50

load_dotenv()
logger = get_logger(__name__)


class AOIId(BaseModel):
    src_id: str = Field(description="`src_id` of the best matched location.")


class AOIIndex(BaseModel):
    """Model for storing the best matched location."""

    model_config = ConfigDict(extra="allow")

    source: str = Field(description="`source` of the best matched location.")
    src_id: str = Field(description="`src_id` of the best matched location.")
    name: str = Field(description="`name` of the best matched location.")
    subtype: str = Field(description="`subtype` of the best matched location.")
    bbox: list[float] = Field(
        description="Bounding box of the best matched location as [minx, miny, maxx, maxy].",
        default=[-180.0, -90.0, 180.0, 90.0],
    )


async def query_aoi_database(
    place_name: str,
    aoi_type: Optional[AreaOfInterestType],
    result_limit: int = 10,
):
    """Find the AOIs whose name matches *place_name*.

    This delegates to ``search_aois``, which is the same search core that
    ``GET /api/aois`` uses. Both therefore rank candidates the same way.

    Args:
        place_name: Name of the place to search for
        aoi_type: One source to restrict the search to, or None for all
        result_limit: Maximum number of results to return

    Returns:
        DataFrame with the columns ``src_id, name, subtype, source, bbox,
        similarity_score, tier, leaf, corrected, context_hit, stage`` (see
        ``search_aois``). Disputed and deprecated AOIs are excluded.
    """
    sources = [aoi_to_table[aoi_type]] if aoi_type is not None else None
    user_id = current_user_id()
    # The model's string is not trusted to be a place name: cut it to what
    # search accepts rather than fail the whole tool call on it.
    place_name = place_name.replace("\x00", "")[:MAX_SEARCH_NAME_CHARS]
    if aois_from_analytics_api():
        source = sources[0] if sources else None
        return await analytics_aois().search(
            place_name, source, user_id, result_limit
        )
    return await search_aois(
        name=place_name,
        sources=sources,
        user_id=user_id,
        limit=result_limit,
        offset=0,
    )


async def query_aoi_database_multiterm(
    search_terms: list[str],
    aoi_type: Optional[AreaOfInterestType],
    result_limit: int = RESULT_LIMIT,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Find the AOIs matching any of *search_terms*, merged.

    Each term gets its own query with its own ``result_limit``, so a
    low-similarity alias ("Zaire" for "DR Congo") is not crowded out of a
    shared limit by the main spelling. A row that several terms match is
    deduplicated on ``(source, src_id)``, keeping its highest
    ``similarity_score``; it is ``corrected`` only when every copy was.

    ``query_aoi_database`` stays single-term deliberately: the replay
    fixtures and the agent tests patch it once per term.

    Args:
        search_terms: Terms to search, the extracted place name first.
        aoi_type: One source to restrict every search to, or None for all.
        result_limit: Maximum number of results per term.

    Returns:
        ``(merged, primary)``, where ``primary`` is the first term's own
        result frame. It is returned separately because the ambiguity check
        may only consider rows that the place name itself retrieved: an
        ``aoi_choice`` option is resubmitted as the next question, so
        offering a choice over rows found by an invented alias would re-offer
        the same choice forever (see ``check_duplicate_aois`` and
        ``_format_aoi_candidate``).

    Raises:
        ValueError: If ``search_terms`` is empty.
    """
    if not search_terms:
        raise ValueError("query_aoi_database_multiterm needs a search term")

    frames = await asyncio.gather(
        *[
            query_aoi_database(term, aoi_type, result_limit)
            for term in search_terms
        ]
    )
    primary = frames[0]
    populated = [frame for frame in frames if not frame.empty]
    if not populated:
        # An empty frame is what makes the caller report the place as
        # unmatched, so preserve it rather than inventing columns.
        return primary, primary

    combined = pd.concat(populated, ignore_index=True)
    # This sort is what decides WHICH copy of a row `drop_duplicates` keeps
    # below: the highest-scoring one. Stable, so rows tied on score keep term
    # order and the merge is deterministic for identical inputs.
    combined = combined.sort_values(
        "similarity_score", ascending=False, kind="stable"
    )
    key = ["source", "src_id"]
    merged = combined.drop_duplicates(subset=key, keep="first").reset_index(
        drop=True
    )
    if "corrected" in combined.columns:
        # The kept copy is the best-scoring one, and a corrected copy with a
        # context hit can outscore a copy a term matched as written. A row
        # is a guess only when every term that found it had to correct.
        guessed = (
            combined.assign(
                corrected=combined["corrected"].fillna(False).astype(bool)
            )
            .groupby(key, sort=False)["corrected"]
            .all()
            .rename("corrected")
            .reset_index()
        )
        merged = merged.drop(columns="corrected").merge(
            guessed, on=key, how="left"
        )[list(combined.columns)]
    return merged, primary


# The AOI source that each subregion scope resolves to. GADM holds all six admin
# scopes. Each other scope names its own source.
SUBREGION_SOURCE_MAPPING = {
    "country": "gadm",
    "state": "gadm",
    "district": "gadm",
    "municipality": "gadm",
    "locality": "gadm",
    "neighbourhood": "gadm",
    "kba": "kba",
    "wdpa": "wdpa",
    "landmark": "landmark",
    **{source: source for source in CONCESSION_SOURCES},
}

# The label of a concession subregion in the selection name ("12 Oil Palm
# Concessions in Riau"); the other scopes read well as they are.
SUBREGION_DISPLAY_TERMS = {
    "oil_palm": "Oil Palm Concession",
    "logging": "Logging Concession",
    "mining": "Mining Concession",
    "rspo_oil_palm": "RSPO Oil Palm Concession",
    "wood_fiber": "Wood Fiber Concession",
}


async def query_subregion_database(
    subregion_name: str, source: str, src_id: str
):
    """Find the subregions of a selected AOI. Both come from the unified table.

    Args:
        subregion_name: Scope to expand into (an admin level, or kba/wdpa/landmark)
        source: Source of the selected (parent) AOI
        src_id: id of the selected AOI within its source

    Returns:
        DataFrame of subregions, with the columns ``name, subtype, <source id
        column>, source, src_id, bbox``. The source-specific id column
        (``gadm_id``, ``sitrecid``, ...) repeats ``src_id``. It remains because
        the frontend reads it from the extra fields of ``AOIIndex``.

    A GADM parent selects its children by an id prefix. Any other source
    selects them by a spatial overlap. A non-GADM parent with an admin
    subregion gets no containment filter at all, so the result holds every
    admin unit of that subtype worldwide. ``check_aoi_selection`` then rejects
    it as too many subregions. This is a known defect.

    A concession scope returns at most ``SUBREGION_LIMIT + 1`` rows: a large
    parent overlaps hundreds of thousands of mining claims (Canada), and one
    row past the limit is all ``check_aoi_selection`` needs to reject it.
    """
    if subregion_name not in SUBREGION_SOURCE_MAPPING:
        logger.error(f"Invalid subregion: {subregion_name}")
        raise ValueError(
            f"Subregion: {subregion_name} does not match to any table in PostGIS database."
        )

    subregion_source = SUBREGION_SOURCE_MAPPING[subregion_name]
    if (
        aois_from_analytics_api()
        and subregion_source not in CONCESSION_SOURCES
    ):
        # One past the most the selection accepts, so too many still shows.
        most_rows = SUBREGION_LIMIT_ADMIN + 1
        if subregion_source != "gadm":
            most_rows = SUBREGION_LIMIT + 1
        return await analytics_aois().subregions(
            subregion_name, source, src_id, most_rows
        )
    subtype = SUBREGION_TO_SUBTYPE_MAPPING[subregion_name]
    src_id_field = AOI_SOURCE_ID_COLUMNS[subregion_source]

    logger.info(
        f"Querying subregion: {subregion_name} in source: {subregion_source} "
        f"for source: {source}, src_id: {src_id}"
    )

    params: Dict[str, Any] = {
        "src_ids": stored_source_ids(source, src_id),
        "source": source,
        "subregion_source": subregion_source,
        "subtype": subtype,
    }

    if subregion_source == "gadm":
        # The GADM id holds the hierarchy, so a prefix match gives containment.
        # A spatial test is not necessary.
        if source == "gadm":
            # Match the children of this admin id, one level down. The `_1` or
            # `_2` version suffix is not part of the hierarchy, so the code
            # removes it first. The prefix therefore cannot hold the `_`
            # wildcard of LIKE.
            params["gadm_prefix"] = f"{src_id.split('_')[0]}.%"
            gadm_filter = "AND t.source_id LIKE :gadm_prefix"
        else:
            # A non-GADM parent gets no containment filter, only the exclusion of
            # disputed territories. The query then returns every admin unit of
            # the subtype worldwide, and check_aoi_selection rejects the result
            # as too many subregions. This is a known defect.
            gadm_filter = "AND NOT t.is_disputed"
        spatial_filter = ""
    else:
        gadm_filter = ""
        # Accept an overlap, but reject a shared border alone. The parent
        # geometry is a normalized MultiPolygon, so a repaired boundary can give
        # a slightly different result than the raw source geometry.
        #
        # ST_Touches is the exact test, but GEOS does not prepare it: against
        # a large parent (Canada has 3.9M vertices) it costs seconds per
        # child. A child whose interior point lies in the parent cannot touch
        # it only, and that test reuses the prepared parent, so ST_Touches
        # runs only for the children that straddle the border.
        #
        # The build repairs each part on its own, so a shape whose parts
        # overlap stays invalid, and ST_Touches raises a GEOS
        # TopologyException on it. GADM, KBA and the concessions (repaired
        # whole at ingest) have none; WDPA (125) and LandMark (12) do, as a
        # parent or as a child. An invalid straddler is kept rather than
        # failing the whole expansion. The parent's check is an uncorrelated
        # subquery, which Postgres evaluates once and only when reached.
        spatial_filter = """
      AND ST_Intersects(t.geometry, parent.geom)
      AND CASE
          WHEN ST_Intersects(parent.geom, ST_PointOnSurface(t.geometry))
              THEN true
          WHEN (SELECT ST_IsValid(geom) FROM parent) AND ST_IsValid(t.geometry)
              THEN NOT ST_Touches(t.geometry, parent.geom)
          ELSE true
      END"""

    row_limit = ""
    if subregion_source in CONCESSION_SOURCES:
        row_limit = "LIMIT :row_limit"
        params["row_limit"] = SUBREGION_LIMIT + 1

    # `bbox` is computed at build time. COALESCE replaces a null array with the
    # world bbox, which is the default of AOIIndex.
    sql_query = f"""
    WITH parent AS (
        SELECT geometry AS geom
        FROM aois
        WHERE source = :source
          AND source_id = ANY(:src_ids)
          AND NOT is_deprecated
        LIMIT 1
    )
    SELECT
        t.name,
        t.subtype,
        t.source_id AS {src_id_field},
        t.source AS source,
        t.source_id AS src_id,
        COALESCE(
            t.bbox, ARRAY[-180, -90, 180, 90]::double precision[]
        ) AS bbox
    FROM aois AS t, parent
    WHERE t.source = :subregion_source
      AND t.subtype = :subtype
      AND NOT t.is_deprecated
      {gadm_filter}
      {spatial_filter}
    {row_limit}
    """
    logger.debug(f"Executing subregion query: {sql_query}")

    async with get_connection_from_pool() as conn:

        def _read(sync_conn):
            return pd.read_sql(text(sql_query), sync_conn, params=params)

        results = await conn.run_sync(_read)

    return results


# Columns the search returns for the selection step only. AOIIndex allows
# extra fields, so anything left on the row would leak into aoi_selection.
_SEARCH_ONLY_COLUMNS = {"tier", "stage", "leaf", "corrected", "context_hit"}


def _aoi_from_row(row: dict) -> AOIIndex:
    return AOIIndex(
        **{k: v for k, v in row.items() if k not in _SEARCH_ONLY_COLUMNS}
    )


def _selected_row(aoi: AOIIndex, results: pd.DataFrame) -> Optional[pd.Series]:
    """The row of *results* that *aoi* was built from, if it is there."""
    if results.empty:
        return None
    match = results[
        (results.source == aoi.source) & (results.src_id == aoi.src_id)
    ]
    return None if match.empty else match.iloc[0]


def score_best_aoi(
    candidate_aois: pd.DataFrame, terms: Sequence[str]
) -> Optional[AOIIndex]:
    """Pick the best candidate deterministically, with no model call.

    The scoring itself lives in `scoring.py`; this only turns the winning row
    into the model the rest of the tool passes around. No score comes back
    with it: AOIIndex allows extra fields, so a score written onto the row
    would leak into aoi_selection.
    """
    best_row = best_candidate_row(candidate_aois, terms)
    if best_row is None:
        return None
    return _aoi_from_row(best_row)


AOI_DECISION_INSTRUCTIONS = (
    "Which of these places does the user's request mean? When places tie, "
    "prefer country over state, state over district, district over "
    "municipality and municipality over locality."
)


def _aoi_option(row: dict) -> str:
    return f"{row['source']}:{row['src_id']}"


def _aoi_option_text(row: dict) -> str:
    return f"{row['name']} ({row['subtype']}, {row['source']})"


async def _decide_aoi(
    question: str, candidate_aois: pd.DataFrame
) -> Optional[AOIIndex]:
    """The candidate the decision model (DECISION_PROVIDER) picks.

    Raises:
        DecisionError: When the call fails or returns no answer.
    """
    rows = candidate_aois.head(MAX_DECISION_OPTIONS).to_dict(orient="records")
    if len(rows) == 1:
        return _aoi_from_row(rows[0])
    by_option = {_aoi_option(row): row for row in rows}
    answers = await decide(
        f"User request: {question}",
        {
            "area": DecisionQuestion(
                AOI_DECISION_INSTRUCTIONS,
                {key: _aoi_option_text(row) for key, row in by_option.items()},
            )
        },
    )
    answer = answers.get("area")
    if answer is None:
        raise DecisionError("no answer for the area question")
    logger.debug("AOI decision %s (p=%.3f)", answer.choice, answer.probability)
    return _aoi_from_row(by_option[answer.choice])


async def select_best_aoi(
    question: str, candidate_aois: pd.DataFrame
) -> Optional[AOIIndex]:
    """Select the best AOI based on the user query.

    The decision model picks among the candidates. When that call
    fails, the selection model picks instead.

    Args:
        question: User's question providing context for selecting the most relevant location
        candidate_aois: Candidate AOIs to select from

    Returns:
        Selected AOI: AOIIndex, or None if no candidates or no match found
    """
    if candidate_aois.empty:
        logger.debug("No candidate AOIs to select from")
        return None

    try:
        return await _decide_aoi(question, candidate_aois)
    except DecisionError as exc:
        logger.warning(
            "AOI decision call failed, using the selection model: %s", exc
        )

    # Prompt template for selecting the best location match based on user query
    AOI_SELECTION_PROMPT = ChatPromptTemplate.from_messages(
        [
            (
                "user",
                """
                From the candidate locations below, select the one place that best matches the user's query intention for location.
                Consider the context and purpose mentioned in the user query to determine the most appropriate geographic scope.

                When there is a tie, give preference to country > state > district > municipality > locality.

                Candidate locations:
                {candidate_aois_csv}

                User query:
                {user_query}
                """,
            )
        ]
    )

    # Chain for selecting the best location match and returning the src_id.
    # run_name labels the call in the Langfuse UI. Cost attribution does not
    # use it: derived.cost_by_component credits the spend to the enclosing
    # pick_aoi TOOL span.
    AOI_SELECTION_CHAIN = (
        AOI_SELECTION_PROMPT | resilient_output(AOIId)
    ).with_config(run_name="select_aoi")

    selected_aoi_index = await AOI_SELECTION_CHAIN.ainvoke(
        {
            "candidate_aois_csv": candidate_aois.to_csv(index=False),
            "user_query": question,
        }
    )
    # Get the original data row for the selected AOI
    matched = candidate_aois[
        candidate_aois["src_id"] == selected_aoi_index.src_id
    ]
    if matched.empty:
        logger.warning(
            f"LLM selected src_id '{selected_aoi_index.src_id}' "
            f"not found in candidates. Available: {list(candidate_aois['src_id'])}"
        )
        return None
    selected_aoi = _aoi_from_row(matched.iloc[0].to_dict())

    logger.debug(f"Candidate AOIs: {candidate_aois}")
    logger.debug(f"Selected AOI: {selected_aoi}")

    return selected_aoi


# A same-named place in another country is offered as a choice only when it
# is about as prominent as the selected one: the same subtype, or a state
# when a country was selected (Georgia, Niger). The search returns every
# namesake, and the districts and municipalities called Scotland or
# California are not what someone typing those names is asking about. The
# margin is the country-to-state step of the hierarchy table, which is
# smaller than every step below it, so a state is never put against a
# district.
_NUDGE_PROMINENCE_MARGIN = (
    HIERARCHY_SCORES["country"] - HIERARCHY_SCORES["state-province"]
)


def _selected_leaf(selected: AOIIndex, results: pd.DataFrame) -> str:
    """The stored leaf of *selected*, from the frame it was picked from.

    A row that only an alternative spelling found is not in this frame; its
    first name segment stands in, which for a GADM name is the leaf.
    """
    row = _selected_row(selected, results)
    if row is not None and isinstance(row["leaf"], str):
        return row["leaf"]
    return selected.name.split(",")[0]


async def check_multiple_matches(
    selected: AOIIndex, results: pd.DataFrame
) -> Optional[list[dict]]:
    """The GADM namesakes worth asking about, or None when there are none.

    A namesake is a row whose stored leaf equals the selection's (so
    "Parisi" is not one of Paris's) and whose prominence is within the
    margin of the selection's. The question is only worth asking when one of
    them lies in another country; the selection's own country, including its
    country row, is not a choice. The list returned includes the selection
    itself.
    """
    # A place can now be resolved by a canonical name or an alternative
    # spelling while the place name itself matched nothing, so this can be
    # reached with an empty frame and a valid selection — a state that was
    # impossible when an empty frame always meant no selection.
    if results.empty:
        return None

    leaf = leaf_key(_selected_leaf(selected, results))
    namesakes = results[
        (results.source == "gadm")
        & (results.leaf.fillna("").map(leaf_key) == leaf)
    ]
    if selected.subtype in HIERARCHY_SCORES:
        floor = HIERARCHY_SCORES[selected.subtype] - _NUDGE_PROMINENCE_MARGIN
        namesakes = namesakes[
            namesakes.subtype.map(HIERARCHY_SCORES).fillna(0.0).ge(floor)
        ]

    # A GADM id starts with the country's ISO3: "IND.12.26_1" and "IND".
    selected_country = selected.src_id.split(".")[0]
    elsewhere = namesakes.src_id.str.split(".").str[0] != selected_country
    if not elsewhere.any():
        return None

    # Same columns as AOIIndex, so these candidates match the shape of an
    # already-picked aoi_selection entry.
    return namesakes[["source", "src_id", "name", "subtype", "bbox"]].to_dict(
        orient="records"
    )


# An `aoi_choice` option is resubmitted verbatim as the next question, so a
# place name can arrive with the decoration `_format_aoi_candidate` adds:
# "Paris, Île-de-France, France - (district-county) [FRA]". It is not part of
# any name and is stripped before the name is searched.
_NUDGE_DECORATION_RE = re.compile(r"\s+-\s+\([^)]*\)\s*\[[A-Za-z]{3}\]\s*$")


def _plain_place(place: str) -> str:
    return _NUDGE_DECORATION_RE.sub("", place.strip())


def _format_aoi_candidate(candidate: dict) -> str:
    """Render one aoi_choice option.

    The leading `name` must stay the full comma-joined hierarchy
    ("Paris, Île-de-France, France"), not the bare leaf: clicking an option
    resubmits this string, and pick_aoi re-resolves it as "Place, Parent",
    where the parent narrows the search to the intended row. A bare "Paris"
    would re-match every Paris and re-offer the same choice indefinitely.
    """
    return (
        f"{candidate['name']} - ({candidate['subtype']}) "
        f"[{candidate['src_id'].split('.')[0]}]"
    )


async def check_aoi_selection(
    aois: list[AOIIndex], language: str = DEFAULT_LANGUAGE
) -> Optional[str]:
    if not aois:
        return await t("pick_aoi.no_matching_aois", language)

    aoi_sources = set([aoi.source for aoi in aois])
    if len(aoi_sources) > 1:
        return await t("pick_aoi.multiple_sources", language)

    aoi_source = next(iter(aoi_sources))
    if aoi_source in {"kba", "wdpa", "landmark", *CONCESSION_SOURCES}:
        subregion_limit = SUBREGION_LIMIT
    else:
        subregion_limit = SUBREGION_LIMIT_ADMIN

    if len(aois) > subregion_limit:
        # A concession expansion stops one row past the limit, so its true
        # count is unknown. The message says so, and that no figure across
        # the area is possible, so the agent does not offer one.
        if aoi_source in CONCESSION_SOURCES:
            return await t(
                "pick_aoi.too_many_concessions",
                language,
                limit=subregion_limit,
            )
        return await t(
            "pick_aoi.too_many_subregions",
            language,
            count=len(aois),
            subregion_limit=SUBREGION_LIMIT,
            subregion_limit_admin=SUBREGION_LIMIT_ADMIN,
        )

    return None


async def check_duplicate_aois(
    selected_aois: list[AOIIndex],
    all_results: list[pd.DataFrame],
    language: str = DEFAULT_LANGUAGE,
) -> Optional[tuple[str, list[str], list[dict]]]:
    """Returns (message, options, data) when the same place name matches
    AOIs in different countries — ``options`` are the exact candidate
    strings for the ``aoi_choice`` nudge (clicking one resubmits it as the
    next question); ``data`` are the same candidates as AOIIndex-shaped
    dicts, matching the aoi_selection.aois entries a pick would produce."""
    for selected_aoi, result in zip(selected_aois, all_results):
        if selected_aoi.source != "gadm":
            continue
        candidates = await check_multiple_matches(selected_aoi, result)
        if candidates:
            options = [_format_aoi_candidate(c) for c in candidates]
            message = await t(
                "pick_aoi.duplicate_names",
                language,
                short_name=_selected_leaf(selected_aoi, result),
                candidate_names="\n".join(options),
            )
            return message, options, candidates

    return None


SubregionType = Literal[
    "country",
    "state",
    "district",
    "municipality",
    "locality",
    "neighbourhood",
    "kba",
    "wdpa",
    "landmark",
    "oil_palm",
    "rspo_oil_palm",
    "logging",
    "mining",
    "wood_fiber",
]


# Admin subregion depth -> generic SubregionType label, used to translate a
# country-resolved GADM level (from resolve_gadm_admin_level) back into the
# vocabulary query_subregion_database expects.
LEVEL_TO_SUBREGION: Dict[int, str] = {
    1: "state",
    2: "district",
    3: "municipality",
    4: "locality",
    5: "neighbourhood",
}


def _resolve_effective_subregion(
    subregion: str, admin_term: Optional[str], selected_aoi: AOIIndex
) -> Tuple[str, bool]:
    """Override *subregion* with the country-correct GADM depth, if resolvable.

    The LLM extracts one subregion depth per request, but the correct depth
    for a given admin term is country-specific (Spain's "provinces" are one
    level deeper than Canada's). This resolves it per selected AOI instead,
    which also makes a multi-country request (e.g. "provinces of Spain and
    Canada") resolve correctly for each place independently. Falls back to
    the LLM's original guess when there's no admin_term, the parent isn't a
    GADM place, or the term doesn't resolve for that country.

    Returns the effective subregion together with whether *admin_term* is
    what actually produced it -- the caller uses this to decide whether it's
    safe to display the user's own word instead of the generic subregion
    label (it isn't, when the term didn't resolve for this AOI's country).
    """
    if not admin_term or selected_aoi.source != "gadm":
        return subregion, False
    if subregion not in LEVEL_TO_SUBREGION.values():
        return subregion, False
    iso3 = selected_aoi.src_id.split(".")[0]
    level = resolve_gadm_admin_level(admin_term, iso3)
    if level is None:
        return subregion, False
    return LEVEL_TO_SUBREGION[level], True


class ExtractedPlace(BaseModel):
    """One place the geocoder extracted, normalised for our tables.

    `place` keeps exactly the semantics it had when `PlaceQuery.places` was a
    list of strings: English, de-accented, parent kept in the same string. It
    is always searched, which makes every other field additive — a poor
    canonical name or a wrong alternative can only add candidates, never take
    away the one the place name itself would have found.
    """

    place: str = Field(
        description=(
            "English place name as the user gave it. A place and its parent "
            "stay in one string, e.g. 'Lisbon, Portugal'."
        ),
    )
    canonical: str = Field(
        default="",
        description=(
            "The place's own name as a geographic database stores it: "
            "official spelling with accents, acronyms and exonyms expanded, "
            "words describing the kind of area removed, parent kept."
        ),
    )
    alternatives: list[str] = Field(
        default_factory=list,
        description=(
            "Up to 3 other spellings the database might store instead: the "
            "short form, a native-script name, a historical name."
        ),
    )
    area_type: Optional[AreaOfInterestType] = Field(
        default=None,
        description=(
            "The kind of area, when the request says which — this is where "
            "a designation such as 'National Park' belongs, rather than in "
            "the name. Null for a plain administrative place."
        ),
    )


class PlaceQuery(BaseModel):
    """A place request the geocoder extracts from the user's message."""

    places: list[ExtractedPlace] = Field(
        default_factory=list,
        description="One entry per distinct location.",
    )
    subregion: Optional[SubregionType] = Field(
        default=None,
        description=(
            "Set only to compare or analyze across many administrative units "
            "inside the place(s), or to reach the concessions inside them "
            "(oil_palm/rspo_oil_palm/logging/mining/wood_fiber); otherwise "
            "leave null."
        ),
    )
    admin_term: Optional[GadmAdminTerm] = Field(
        default=None,
        description=(
            "Set together with an administrative subregion (state/district/"
            "municipality/locality/neighbourhood) to the exact local word the "
            "user used for that unit (e.g. 'province', 'canton', 'department'"
            ", 'constituent country'), normalized to this enum's closest "
            "member. Administrative terminology means a different depth in "
            "different countries (Spain's provinces are one level deeper "
            "than Canada's), so this resolves the correct depth per country "
            "instead of guessing one depth globally. Leave null for "
            "subregion=country/kba/wdpa/landmark and the concession types "
            "(oil_palm/rspo_oil_palm/logging/mining/wood_fiber), which are "
            "unambiguous."
        ),
    )
    named_concession: bool = Field(
        default=False,
        description=(
            "True when the user names one specific concession, by its own "
            "name or its company ('the PT Example concession'). False for "
            "concessions of a type inside a place ('oil palm concessions in "
            "Riau')."
        ),
    )


class _PlaceResolution(NamedTuple):
    """What one place resolved to: its plan, its candidates and its pick."""

    place: ExtractedPlace
    terms: list[str]
    merged: pd.DataFrame
    primary: pd.DataFrame
    selection: Optional[AOIIndex]
    # When the best candidate was found only after the search corrected a
    # spelling or dropped a word, the place has no selection; these are the
    # closest stored names, for the agent to offer rather than pick.
    closest: list[str] = []


async def _resolve_place(
    place: ExtractedPlace,
    question: str,
    aoi_type: Optional[AreaOfInterestType],
    normalized: bool,
) -> _PlaceResolution:
    """Search one place and pick its AOI, planned once at the top.

    The plan is the whole of what the kill switch governs, which is why it is
    decided here rather than threaded through the steps below: with the
    normaliser off a place is searched under its extracted name alone, its
    inferred type is ignored, and a model picks the winner — exactly the
    pre-PZB-1272 behaviour.

    The extracted name always leads the term set and is always searched, so
    normalisation can only ADD candidates: it can never remove the row the
    place name alone would have found. Narrowing to a source carries weight
    now that a designation no longer travels in the search term (with the
    whole catalogue in scope, an admin unit sharing a park's leaf name
    outranks the park on the hierarchy term alone), but a wrong type must not
    cost recall — so an empty narrowed result is retried across every source.
    """
    terms = [_plain_place(place.place)]
    # The caller's explicit `area_of_interest` wins; the type the geocoder
    # inferred for this place only fills the gap when the caller gave none.
    effective_type = aoi_type
    if normalized:
        for candidate in [place.canonical, *place.alternatives]:
            plain = _plain_place(candidate) if candidate else ""
            if plain and plain not in terms:
                terms.append(plain)
        if effective_type is None:
            effective_type = place.area_type

    merged, primary = await query_aoi_database_multiterm(terms, effective_type)
    if merged.empty and normalized and effective_type is not None:
        logger.info(
            "GEOCODER: no %s candidates for %r; retrying every source",
            effective_type,
            place.place,
        )
        merged, primary = await query_aoi_database_multiterm(terms, None)

    if normalized:
        # No model chooses among candidates: identical candidates always
        # produce the identical AOI. With the normalizer off, the decision
        # model chooses (select_best_aoi).
        selection = score_best_aoi(merged, terms)
    else:
        selection = await select_best_aoi(question, merged)
    closest: list[str] = []
    if selection is not None:
        row = _selected_row(selection, merged)
        if row is not None and bool(row.get("corrected", False)):
            # A guess is not a selection: hand the names back instead.
            closest = _closest_names(merged, selection.name)
            selection = None
    return _PlaceResolution(place, terms, merged, primary, selection, closest)


async def _without_child_type(
    place: ExtractedPlace, subregion: str
) -> ExtractedPlace:
    """The place with its inferred type removed when that type is the
    source of the subregions asked for, unless an area of that source has
    the place's own name.

    The extraction can give the parent the type of its children ("Peru's
    Indigenous territories" types Peru as a landmark), and the narrowed
    search then finds a weak match ("Peruanito"). But WDPA and LandMark
    areas can contain areas of the same source (a biosphere reserve holds
    national parks), so a parent whose name is a stored leaf of that
    source keeps its type.
    """
    if place.area_type is None or aoi_to_table[place.area_type] != subregion:
        return place
    terms = list(
        dict.fromkeys(
            _plain_place(name)
            for name in (place.place, place.canonical)
            if name
        )
    )
    typed, _ = await query_aoi_database_multiterm(terms, place.area_type)
    own_leaves = {leaf_key(term.split(",")[0]) for term in terms}
    if "leaf" in typed.columns and any(
        isinstance(leaf, str) and leaf_key(leaf) in own_leaves
        for leaf in typed["leaf"]
    ):
        return place
    return place.model_copy(update={"area_type": None})


_CLOSEST_NAMES = 3


def _closest_names(candidates: pd.DataFrame, first: str) -> list[str]:
    """The pick's name, then the next best-ranked distinct names."""
    names = [first]
    ranked = candidates.sort_values(
        "similarity_score", ascending=False, kind="stable"
    )
    for name in ranked["name"]:
        if name not in names:
            names.append(name)
        if len(names) == _CLOSEST_NAMES:
            break
    return names


def _closest_hint(resolutions: Sequence[_PlaceResolution]) -> str:
    """The sentence that offers the closest names for the unmatched places
    the search could only guess at; empty when there are none."""
    parts = [
        f"'{resolution.place.place}' (closest stored names: "
        f"{'; '.join(resolution.closest)})"
        for resolution in resolutions
        if resolution.selection is None and resolution.closest
    ]
    if not parts:
        return ""
    return (
        " No stored name matches " + ", ".join(parts) + " exactly. Ask the "
        "user whether one of these is meant before selecting it."
    )


# Turns a free-text request into structured place(s) + subregion. The rules
# the LLM follows live in GEOCODER_PROMPT (prompts.py).
GEOCODER_EXTRACTION_PROMPT = ChatPromptTemplate.from_messages(
    [("system", GEOCODER_PROMPT), ("user", "{question}")]
)


class Geocoder:
    """Natural-language geocoder: resolves a place request to an AOI.

    Used as a tool by the orchestrator via `pick_aoi`. The orchestrator passes
    the user's request verbatim; this subagent does its own reasoning:

      1. `extract` — an LLM step that turns the request into English place
         name(s) and an optional subregion (GEOCODER_PROMPT holds the rules).
      2. `lookup` — looks each place up in the spatial database, picks the
         best candidate, expands subregions and validates the selection.

    All place / country / subregion logic lives behind this boundary, so the
    tool call itself stays trivial.
    """

    async def resolve(
        self,
        question: str,
        aoi_type: Optional[AreaOfInterestType],
        tool_call_id: Optional[str] = None,
        language: str = DEFAULT_LANGUAGE,
    ) -> Command:
        """Full resolution: extract place(s) from the request, then look up."""
        query = await self.extract(question, aoi_type)
        logger.info(
            "GEOCODER: extracted places=%r subregion=%r",
            [place.model_dump() for place in query.places],
            query.subregion,
        )
        if query.named_concession:
            # Concessions are not searchable by name, and expanding the
            # place around one would select every concession there instead
            # of the one the user named. The map is the way to select it.
            logger.info("GEOCODER: named concession, not searched")
            return Command(
                update={
                    "messages": [
                        ToolMessage(
                            await t("pick_aoi.named_concession", language),
                            tool_call_id=tool_call_id,
                            status="success",
                            response_metadata={"msg_type": "human_feedback"},
                        )
                    ],
                },
            )
        if not query.places:
            logger.warning(
                "geocoding_miss",
                reason="no_place_extracted",
                question=question,
            )
            return Command(
                update={
                    "messages": [
                        ToolMessage(
                            await t("pick_aoi.no_place", language),
                            tool_call_id=tool_call_id,
                            status="success",
                            response_metadata={"msg_type": "human_feedback"},
                        )
                    ],
                },
            )
        return await self.lookup(
            question,
            query.places,
            query.subregion,
            aoi_type,
            tool_call_id,
            language,
            query.admin_term,
        )

    async def extract(
        self, question: str, aoi_type: Optional[AreaOfInterestType]
    ) -> PlaceQuery:
        """LLM step: turn the user's request into place(s) + subregion."""
        chain = (
            GEOCODER_EXTRACTION_PROMPT | resilient_output(PlaceQuery)
        ).with_config(run_name="extract_place_query")
        return await chain.ainvoke({"question": question})

    async def lookup(
        self,
        question: str,
        # Sequence, not list: `resolve` passes a list[ExtractedPlace] and
        # list is invariant.
        places: Sequence[ExtractedPlace],
        subregion: Optional[SubregionType] = None,
        aoi_type: Optional[AreaOfInterestType] = None,
        tool_call_id: Optional[str] = None,
        language: str = DEFAULT_LANGUAGE,
        admin_term: Optional[str] = None,
    ) -> Command:
        """DB step: resolve known place name(s) to AOI geometry."""
        place_names = [place.place for place in places]
        logger.info(
            f"GEOCODER: lookup places: '{place_names}', "
            f"subregion: '{subregion}'"
        )

        if is_global_request(place_names):
            logger.info("GEOCODER: global request detected")
            emit_progress("pick_aoi", "global", "Global (worldwide) request")
            return await handle_global_request(
                subregion, tool_call_id, language
            )

        normalized = AgentSettings.aoi_normalizer_enabled
        # With a subregion, the caller's `area_of_interest` names the kind of
        # the children ("indigenous lands in Ecuador" comes with the landmark
        # type), not the kind of the parent. Narrowing the parent search to it
        # finds a weak name match in the child source (a landmark whose name
        # ends in "ECU") instead of the country, and the selection collapses
        # to that one area. The parent keeps the type the geocoder inferred,
        # unless that type is the kind of the children too: the extraction
        # gives "Peru's Indigenous territories" the landmark type for Peru as
        # well, and the search then selects the landmark "Peruanito".
        parent_type = None if subregion else aoi_type
        if subregion:
            places = await asyncio.gather(
                *[_without_child_type(place, subregion) for place in places]
            )
        resolutions = await asyncio.gather(
            *[
                _resolve_place(place, question, parent_type, normalized)
                for place in places
            ]
        )

        # Progress stays grouped by stage rather than interleaved per place,
        # so the reader sees one block per stage however many places there are.
        for resolution in resolutions:
            if len(resolution.terms) > 1:
                emit_progress(
                    "pick_aoi",
                    "normalize",
                    f"Searching '{resolution.place.place}' as: "
                    f"{'; '.join(resolution.terms)}",
                )
        for resolution in resolutions:
            result = resolution.merged
            count = len(result) if "name" in result.columns else 0
            # Only the names the message shows: the count comes from the frame.
            names = result["name"].head(8).tolist() if count else []
            emit_progress(
                "pick_aoi",
                "candidates",
                f"Searched '{resolution.place.place}': "
                f"{count} candidate(s)"
                + (f" — {'; '.join(names)}" if names else ""),
            )

        unmatched_places = [
            resolution.place.place
            for resolution in resolutions
            if resolution.selection is None
        ]
        # Each selection stays paired with the candidates of ITS OWN place:
        # filtering the selections alone would pair one with another place's
        # candidates as soon as a place matched nothing.
        matched: list[tuple[_PlaceResolution, AOIIndex]] = [
            (resolution, resolution.selection)
            for resolution in resolutions
            if resolution.selection is not None
        ]
        selected_aois = [selection for _, selection in matched]
        if not selected_aois:
            logger.warning(
                "geocoding_miss",
                reason="no_candidates",
                question=question,
                unmatched_places=unmatched_places,
            )
            return Command(
                update={
                    "messages": [
                        ToolMessage(
                            "No matching location was found for: "
                            f"{', '.join(unmatched_places)}. Try a broader "
                            "place name (e.g., the country or region) or "
                            "rephrase the location."
                            + _closest_hint(resolutions),
                            tool_call_id=tool_call_id,
                            status="success",
                            response_metadata={"msg_type": "human_feedback"},
                        )
                    ],
                },
            )

        # A place given with its parent ("Para, Brazil") is already
        # disambiguated: the search ranks the parent's match first, and the
        # other countries' same-named places it also returns are not a
        # question to put back to the user.
        undisambiguated = [
            (resolution, selection)
            for resolution, selection in matched
            if not parse_search_text(resolution.terms[0]).context
        ]
        duplicate_check = await check_duplicate_aois(
            [selection for _, selection in undisambiguated],
            # Only the rows the place name itself retrieved. An aoi_choice
            # option is resubmitted verbatim as the next question, so
            # offering a choice over rows that only an invented alias found
            # would re-offer the same choice indefinitely.
            [resolution.primary for resolution, _ in undisambiguated],
            language,
        )
        if duplicate_check:
            message, options, data = duplicate_check
            return Command(
                update={
                    "nudge": {
                        "type": "aoi_choice",
                        "options": options,
                        "data": data,
                    },
                    "messages": [
                        ToolMessage(
                            message + NUDGE_ALREADY_SET_NOTE,
                            tool_call_id=tool_call_id,
                            status="success",
                            response_metadata={"msg_type": "human_feedback"},
                        )
                    ],
                },
            )

        match_names = [selected_aoi.name for selected_aoi in selected_aois]
        emit_progress(
            "pick_aoi", "matched", f"Picked: {', '.join(match_names)}"
        )

        admin_term_resolved = True
        if subregion:
            effective_subregions = []
            for selected_aoi in selected_aois:
                effective, resolved = _resolve_effective_subregion(
                    subregion, admin_term, selected_aoi
                )
                effective_subregions.append(effective)
                admin_term_resolved = admin_term_resolved and resolved
            subregion_tasks = [
                query_subregion_database(
                    effective, selected_aoi.source, selected_aoi.src_id
                )
                for effective, selected_aoi in zip(
                    effective_subregions, selected_aois
                )
            ]
            subregion_dfs = await asyncio.gather(*subregion_tasks)
            # A child that crosses the border between two parents comes back
            # once per parent. Keep it once: the analytics API rejects a
            # request whose feature ids are not unique.
            final_aois = []
            seen = set()
            for df in subregion_dfs:
                for row in df.to_dict(orient="records"):
                    key = (row["source"], row["src_id"])
                    if key in seen:
                        continue
                    seen.add(key)
                    final_aois.append(AOIIndex(**row))
            emit_progress(
                "pick_aoi",
                "subregion",
                f"Comparing across {len(final_aois)} {subregion} area(s)",
            )
        else:
            final_aois = selected_aois

        logger.info(f"Found {len(final_aois)} AOIs in total")

        check = await check_aoi_selection(final_aois, language)
        if check:
            return Command(
                update={
                    "messages": [
                        ToolMessage(
                            check,
                            tool_call_id=tool_call_id,
                            status="success",
                            response_metadata={"msg_type": "human_feedback"},
                        )
                    ],
                },
            )

        tool_message = "Selected AOIs:"
        for selected_aoi in final_aois:
            tool_message += f"\n- {selected_aoi.name}"
        if unmatched_places:
            logger.warning(
                "geocoding_partial_miss",
                question=question,
                unmatched_places=unmatched_places,
                matched_places=match_names,
            )
            tool_message += (
                "\n\nNo match found for: "
                f"{', '.join(unmatched_places)}. These were skipped."
                + _closest_hint(resolutions)
            )

        logger.debug(f"Pick AOI tool message: {tool_message}")

        selection_name = build_selection_name(
            match_names,
            subregion,
            len(final_aois),
            display_term=(
                admin_term
                if admin_term and admin_term_resolved
                else SUBREGION_DISPLAY_TERMS.get(subregion or "")
            ),
        )

        logger.info(f"AOI selection name: {selection_name}")

        return Command(
            update={
                "aoi_selection": {
                    "name": selection_name,
                    "aois": [aoi.model_dump() for aoi in final_aois],
                },
                "messages": [
                    ToolMessage(tool_message, tool_call_id=tool_call_id)
                ],
            },
        )


@tool("pick_aoi")
async def pick_aoi(
    question: str,
    area_of_interest: Optional[AreaOfInterestType],
    state: Annotated[Dict, InjectedState],
    tool_call_id: Annotated[Optional[str], InjectedToolCallId] = None,
) -> Command:
    """Resolve the place(s) in the user's request to map geometry (the AOI).

    Pass the user's full request about the area to analyze, not only the
    place name, e.g. "tree cover loss in Para, Brazil", "compare
    deforestation across the districts of Odisha", "protected areas in
    Peru", "forest loss worldwide".

    This geocoding subagent does its own reasoning: it extracts place name(s),
    translates them to English, decides whether the user wants a single area
    or a comparison across subregions, and handles global ("worldwide")
    queries. You do NOT need to parse, translate, or classify the place — just
    forward what the user asked.

    Updates the AOI selection in state. If the place is ambiguous or missing,
    it returns a clarifying question for the user instead.
    """
    language = (state or {}).get("language") or DEFAULT_LANGUAGE
    return await Geocoder().resolve(
        question, area_of_interest, tool_call_id, language
    )


SPEC = ToolSpec(
    tool=pick_aoi,
    category=ToolCategory.SUBAGENT,
    prompt_fragment='- pick_aoi(question): natural-language geocoder. Pass the full request about the area, not only the place name ("tree cover loss in Pará, Brazil", "which province of the DRC had the most alerts", "forest loss worldwide"). If there is an obvious type of area of interest, then specify as that well. It extracts, translates and resolves the place — and any subregions — itself. Updates the AOI in state, or returns a clarifying question.',
)
