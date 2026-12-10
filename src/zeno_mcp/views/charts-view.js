// generate_insights (ported from curated_charts): each chart as an insight card, with the curated
// caption, the Chart / Table toggle, the generator that drew it and the
// pull it comes from.

function chartCard(chart, data) {
  // The server says when it held the values back; an empty chart is empty.
  const withheld = Boolean(data.withheld);
  const empty = !withheld && !(chart.chart_data || []).length;
  return panel({
    iconName: chart.chart_type === "pie" ? "chartPie" : chart.chart_type === "table" ? "table" : "chartBar",
    title: chart.title,
    children: [
      data.curated && curatedCaption(),
      withheld
        ? note("info", "GNW shows this chart's values in its own app only.")
        : empty
          ? h("div", { class: "empty" }, "No data to chart for these dates and areas.")
          : chartWithTable(chart),
    ],
  });
}

function render(data, args) {
  const charts = data.charts || [];
  const generator = data.generator || {};
  return h(
    "div",
    { class: "stack" },
    h(
      "div",
      { class: "stack xs" },
      h("span", { class: "eyebrow data" }, data.dataset_name),
      pullMeta(data),
      clampNote(data, args),
      data.insight && h("p", { class: "prose" }, data.insight)
    ),
    charts.length
      ? charts.map((chart) => chartCard(chart, data))
      : note("info", "The pull returned no data to chart."),
    reproducePanel(data),
    provenanceFooter(
      data,
      generator.code_url &&
        h(
          "span",
          {},
          "Drawn by ",
          linkButton(generator.name, generator.code_url, "code")
        )
    )
  );
}

mountView({
  pending: (args) =>
    loading("Drawing the charts…"),
  render,
});
