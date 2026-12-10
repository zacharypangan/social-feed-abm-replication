import { readFileSync } from "node:fs";

const data = JSON.parse(readFileSync("data/replication-data.json", "utf8"));
const requiredTopLevel = [
  "project",
  "paper2022",
  "paper2022_best_reading",
  "phases",
  "cases",
  "faithfulness",
  "provenance"
];
const missing = requiredTopLevel.filter((key) => !(key in data));

if (missing.length) {
  throw new Error(`Missing dashboard data keys: ${missing.join(", ")}`);
}

if (!Array.isArray(data.cases) || data.cases.length === 0) {
  throw new Error("Dashboard data must include at least one case.");
}

if (!Array.isArray(data.paper2022.gates) || !data.paper2022.gates.length) {
  throw new Error("Dashboard data must include strict paper2022 gates.");
}

const expectedGatePassingStatuses = new Map([
  ["mechanism", ["mechanism_pass"]],
  ["execution", ["mechanism_pass"]],
  ["direction", ["direction_pass", "magnitude_compatible"]],
  ["magnitude", ["magnitude_compatible"]],
  ["empirical", ["empirical_validation_pass"]]
]);
for (const gate of data.paper2022.gates) {
  const expected = expectedGatePassingStatuses.get(gate.id);
  if (!expected || JSON.stringify(gate.passing_statuses) !== JSON.stringify(expected)) {
    throw new Error(`Strict gate ${gate.id ?? "<missing>"} has unsafe passing-status semantics.`);
  }
}
if (data.paper2022.gates.length !== expectedGatePassingStatuses.size) {
  throw new Error("Dashboard strict gate set is incomplete.");
}

if (!data.paper2022.gates.some((gate) => gate.status === "blocked")) {
  throw new Error("paper_literal must remain blocked while required evidence is unresolved.");
}

const probabilityRows = (data.phase6?.verdict_rows ?? []).filter((row) =>
  row.metric?.startsWith("p_")
);
if (probabilityRows.some((row) => row.verdict !== "configured_from_paper")) {
  throw new Error("Configured paper probabilities must be provenance inputs, not replication matches.");
}

if (data.phases.some((phase) => phase.status === "complete")) {
  throw new Error("Legacy Phase 1–6 stages must not be labelled as completed replication phases.");
}

const best = data.paper2022_best_reading;
const eligibility = best.claim_eligibility ?? {};
if (eligibility.literal_replication !== false || eligibility.author_confirmed !== false) {
  throw new Error("The best-reading profile must not be labelled a literal or author-confirmed replication.");
}
const stages = best.stages ?? [];
const stageOne = stages.find((stage) => stage.stage === 1);
if (!stageOne?.candidates?.length) {
  throw new Error("The best-reading block needs its stage-1 candidates.");
}
const [low, high] = best.figure_2?.ratio_band ?? [];
const stageOneIds = new Set(stageOne.candidates.map((row) => row.variant_id));
for (const stage of stages) {
  if (stage.stage !== 1 && !/exploratory/i.test(stage.status ?? "")) {
    throw new Error(`Best-reading stage ${stage.stage} must be labelled exploratory.`);
  }
  for (const row of stage.candidates ?? []) {
    if (row.consistent !== (row.ratio >= low && row.ratio <= high)) {
      throw new Error(`Fig. 2 consistency flag disagrees with the ratio for ${row.variant_id}.`);
    }
    if (stage.stage !== 1 && stageOneIds.has(row.variant_id)) {
      throw new Error(`Exploratory reading ${row.variant_id} is listed among the stage-1 candidates.`);
    }
  }
}
if (!stageOneIds.has(stageOne.pick)) {
  throw new Error("The best-reading selection must be one of its stage-1 candidates.");
}

console.log(
  `Dashboard data OK: ${data.cases.length} cases, ${data.paper2022.gates.length} strict gates, ` +
    `${data.phases.length} legacy stages, ${stages.length} best-reading stages.`
);
