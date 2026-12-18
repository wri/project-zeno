// pick_dataset (ported from list_datasets and get_dataset): the picked
// dataset with its catalog details, and the alternatives of a dataset
// choice as DatasetCards. A click on a card posts the option to the chat.
/* global Bridge, chip, formatRange, h, icon, loading, mountView, note,
   panel, resultText, toAxisLabel */

// The text fields of the catalog entry, as collapsed sections, in the order its
// text gives them.
const DETAIL_SECTIONS = [
  ["description", "Description"],
  ["methodology", "Methodology"],
  ["presentation_instructions", "How to present it"],
  ["code_instructions", "How to chart it"],
  ["citation", "Citation"],
  ["license", "License"],
];

function datasetCard(ds, onOpen) {
  const options = [
    ds.context_layers?.length && `${ds.context_layers.length} context layers`,
    ds.parameters?.length && ds.parameters.map(toAxisLabel).join(", "),
  ].filter(Boolean);
  const card = h(
    "div",
    {
      class: "card tall",
      role: "button",
      tabindex: 0,
      "aria-label": `Show ${ds.dataset_name}`,
      title: ds.card,
    },
    h(
      "div",
      { class: "thumb" },
      h("span", { class: "thumb-id" }, ds.dataset_id)
    ),
    h(
      "div",
      { class: "card-text" },
      h(
        "span",
        { class: "eyebrow data" },
        "Data"
      ),
      h("span", { class: "card-title" }, ds.dataset_name),
      h("span", { class: "card-desc wrap" }, cardSummary(ds)),
      options.length > 0 && h("span", { class: "card-desc" }, options.join(" · "))
    ),
    h("span", { class: "arrow" }, icon("arrowRight", 18))
  );
  const open = () => onOpen(ds, card);
  card.addEventListener("click", open);
  card.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      open();
    }
  });
  return card;
}

/** The card text without the leading "Name (years)." the title repeats. */
function cardSummary(ds) {
  const card = ds.card || "";
  const stop = card.indexOf(". ");
  return stop > 0 && stop < 90 ? card.slice(stop + 2) : card;
}

function fact(label, value) {
  if (!value) return null;
  return h("div", { class: "fact" }, h("span", { class: "eyebrow" }, label), h("span", { class: "value" }, value));
}

function section(title, content, open = false) {
  if (!content) return null;
  return h("details", { class: "section", open }, h("summary", {}, title), content);
}

function colorSwatches(colors) {
  if (!colors) return null;
  const entries = [
    ...(colors.categories || []).map((c) => [c.label_en || c.slug, c.color]),
    colors.series_color && ["Series", colors.series_color],
    colors.divergent_colors?.positive && ["Positive", colors.divergent_colors.positive],
    colors.divergent_colors?.negative && ["Negative", colors.divergent_colors.negative],
  ].filter((entry) => entry && entry[1]);
  if (!entries.length) return null;
  return h(
    "div",
    { class: "swatches" },
    entries.map(([label, color]) =>
      h("span", {}, h("span", { class: "swatch", style: { background: color } }), label, h("span", { class: "mono" }, color))
    )
  );
}

// Cautions longer than this show their start, with a toggle for the rest.
const CAUTION_PREVIEW_CHARS = 280;

function cautionsNote(text) {
  if (text.length <= CAUTION_PREVIEW_CHARS) return note("warning", text);
  const cut = text.lastIndexOf(" ", CAUTION_PREVIEW_CHARS);
  const body = h("span", {}, `${text.slice(0, cut)}… `);
  const toggle = h("button", { class: "link", type: "button", "aria-expanded": "false" }, "Read all cautions");
  let open = false;
  toggle.addEventListener("click", () => {
    open = !open;
    body.textContent = open ? `${text} ` : `${text.slice(0, cut)}… `;
    toggle.textContent = open ? "Show less" : "Read all cautions";
    toggle.setAttribute("aria-expanded", String(open));
  });
  const element = note("warning", "");
  element.lastChild.replaceChildren(h("strong", {}, "Cautions. "), body, toggle);
  return element;
}

function renderDetail(ds) {
  const layers = ds.context_layers || [];
  const params = ds.parameters || [];
  return panel({
    iconName: "database",
    title: ds.dataset_name,
    count: `dataset ${ds.dataset_id}`,
    children: [
      h("div", { class: "muted" }, ds.card),
      h(
        "div",
        { class: "facts" },
        fact("Coverage", formatRange(ds.start_date, ds.end_date || "today")),
        fact("Content", ds.content_date),
        fact("Resolution", ds.resolution),
        fact("Updated", ds.update_frequency),
        fact("Extent", ds.geographic_coverage)
      ),
      ds.cautions && cautionsNote(ds.cautions),
      section(
        "Context layers",
        layers.length &&
          h(
            "ul",
            { class: "option-list" },
            layers.map((layer) => h("li", {}, h("code", {}, layer.value), " ", layer.description))
          ),
        true
      ),
      section(
        "Parameters",
        params.length &&
          h(
            "ul",
            { class: "option-list" },
            params.map((param) =>
              h(
                "li",
                {},
                h("code", {}, param.name),
                " ",
                param.description,
                param.values && h("span", { class: "muted" }, ` One of: ${[].concat(param.values).join(", ")}.`)
              )
            )
          ),
        true
      ),
      section("Colors", colorSwatches(ds.colors)),
      DETAIL_SECTIONS.map(([key, title]) =>
        section(title, ds[key] && h("p", { class: "prose" }, ds[key]))
      ),
    ],
  });
}

/**
 * The alternatives of a dataset choice. A click posts the option to the
 * chat, as a click on a nudge option does in the GNW app.
 */
function renderChoices(choices, title) {
  const datasets = choices.datasets || [];
  const options = choices.options || [];
  const pick = async (ds, card) => {
    if (card.classList.contains("sent")) return;
    const index = datasets.indexOf(ds);
    const text = options[index] || `Use dataset ${ds.dataset_id}, ${ds.dataset_name}.`;
    if (await Bridge.sendMessage(text)) {
      card.classList.add("sent");
      card.querySelector(".arrow").replaceChildren(icon("check", 18));
    }
  };
  return panel({
    iconName: "question",
    title,
    count: `${datasets.length} datasets`,
    children: [
      h("div", { class: "muted" }, "Pick a dataset to tell the chat."),
      h("div", { class: "cards" }, datasets.map((ds) => datasetCard(ds, pick))),
    ],
  });
}

function renderPicked(data) {
  const picked = h(
    "div",
    { class: "meta" },
    data.selected_context_layer &&
      chip("layers", toAxisLabel(data.selected_context_layer), "Context layer"),
    (data.selected_start_date || data.selected_end_date) &&
      chip("calendar", formatRange(data.selected_start_date, data.selected_end_date))
  );
  const detail = renderDetail(data);
  detail.querySelector(".panel-body, .stack")?.prepend(picked);
  return h(
    "div",
    { class: "stack" },
    detail,
    data.choices?.datasets?.length && renderChoices(data.choices, "Other datasets that fit")
  );
}

mountView({
  pending: (args) =>
    loading(args.query ? `Choosing a dataset for “${args.query}”…` : "Choosing a dataset…"),
  render: (data, args, result) => {
    if (data.dataset_id !== undefined && data.dataset_id !== null) return renderPicked(data);
    if (data.datasets?.length) return renderChoices(data, "Which dataset do you mean?");
    // No dataset and nothing to pick from: the tool's text says why.
    return panel({
      iconName: "database",
      title: "No dataset selected",
      children: note("info", resultText(result) || "No dataset was selected."),
    });
  },
});
