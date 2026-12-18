// pick_aoi (ported from resolve_areas): the selected areas as AreaCards, and
// the candidates of an ambiguous name as cards the user can pick from.
/* global Bridge, h, icon, loading, mountView, note, panel, resultText,
   toAxisLabel */

const SOURCE_LABELS = {
  gadm: "Administrative area",
  kba: "Key biodiversity area",
  wdpa: "Protected area",
  landmark: "Indigenous territory",
  oil_palm: "Oil palm concession",
  rspo_oil_palm: "RSPO oil palm concession",
  logging: "Logging concession",
  mining: "Mining concession",
  wood_fiber: "Wood fiber concession",
};

const SUBTYPE_LABELS = {
  country: "Country",
  "state-province": "State / province",
  "district-county": "District / county",
  municipality: "Municipality",
  locality: "Locality",
  neighbourhood: "Neighbourhood",
  "protected-area": "Protected area",
  "key-biodiversity-area": "Key biodiversity area",
  "indigenous-and-community-land": "Indigenous and community land",
};

// Above this many areas, a compact list replaces the cards.
const MAX_CARDS = 6;
const LIST_PREVIEW = 12;

function subtypeLabel(area) {
  return SUBTYPE_LABELS[area.subtype] || toAxisLabel(area.subtype || "");
}

function areaCard(area, { onPick } = {}, index = 0) {
  const text = h(
    "div",
    { class: "card-text" },
    h(
      "span",
      { class: "eyebrow area" },
      SOURCE_LABELS[area.source] || area.source
    ),
    h("span", { class: "card-title", title: area.name }, area.name),
    h(
      "span",
      { class: "card-desc" },
      [subtypeLabel(area), area.aoi_id].filter(Boolean).join(" · ")
    )
  );
  const card = h(
    "div",
    { class: "card", title: `${area.name} · ${area.aoi_id}` },
    h("div", { class: "thumb" }, icon(area.source === "gadm" ? "polygon" : "pin", 28)),
    text
  );
  if (onPick) {
    card.setAttribute("role", "button");
    card.setAttribute("tabindex", "0");
    card.setAttribute("aria-label", `Use ${area.name}`);
    card.append(h("span", { class: "arrow" }, icon("arrowRight", 18)));
    // One message per card: a double click, or a click while the message is
    // on its way or after it went, must not post it again.
    let busy = false;
    let sent = false;
    const pick = async () => {
      if (busy || sent) return;
      busy = true;
      try {
        sent = await onPick(area, index);
      } finally {
        busy = false;
      }
      if (sent) {
        card.classList.add("sent");
        card.setAttribute("aria-disabled", "true");
        card.querySelector(".arrow").replaceChildren(icon("check", 18));
      }
    };
    card.addEventListener("click", pick);
    card.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        pick();
      }
    });
  }
  return card;
}

function areaList(areas) {
  const list = h("div", { class: "rows", role: "list" });
  const fill = (count) =>
    list.replaceChildren(
      ...areas.slice(0, count).map((area) =>
        h(
          "div",
          { class: "row", role: "listitem" },
          h("span", { class: "name", title: area.name }, area.name),
          h("span", { class: "id" }, area.aoi_id)
        )
      )
    );
  fill(LIST_PREVIEW);
  if (areas.length <= LIST_PREVIEW) return list;
  const more = h(
    "button",
    { class: "btn", type: "button" },
    `Show all ${areas.length}`
  );
  more.addEventListener("click", () => {
    fill(areas.length);
    more.remove();
  });
  return h("div", { class: "stack sm start" }, list, more);
}

function areasBlock(areas, options) {
  if (areas.length > MAX_CARDS && !options?.onPick) return areaList(areas);
  return h("div", { class: "cards" }, areas.map((area, index) => areaCard(area, options, index)));
}

// A click posts the option the chat offered for the area, as the GNW app
// does, else a message that names the area and its id.
function picker(options) {
  return (area, index) =>
    Bridge.sendMessage(options?.[index] || `Use ${area.name} (${area.aoi_id}).`);
}

function render(data, args, result) {
  if (data.candidates?.length) {
    return panel({
      iconName: "question",
      title: "Which place do you mean?",
      count: `${data.candidates.length} matches`,
      children: [
        h(
          "div",
          { class: "muted" },
          "The name matches places in more than one country. Pick one to tell the chat."
        ),
        areasBlock(data.candidates, { onPick: picker(data.options) }),
      ],
    });
  }
  if (!data.areas?.length) {
    return panel({
      iconName: "magnifier",
      title: "No areas selected",
      children: note("info", resultText(result) || "No area was selected."),
    });
  }
  return panel({
    iconName: "polygon",
    title: data.selection_name,
    count: data.areas.length === 1 ? "1 area" : `${data.areas.length} areas`,
    children: areasBlock(data.areas),
  });
}

mountView({
  pending: (args) =>
    loading(args.question ? `Finding the areas of “${args.question}”…` : "Finding the areas…"),
  render,
});
