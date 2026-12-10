# Paper-2022 Acquisition Notes

## Author manuscript

- Work: Gausen, Luk, and Guo, “Using Agent-Based Modelling to Evaluate the
  Impact of Algorithmic Curation on Social Media.”
- DOI: <https://doi.org/10.1145/3546915>
- Source: Imperial College London Spiral author manuscript:
  <https://spiral.imperial.ac.uk/server/api/core/bitstreams/f88c1285-e7cd-4a8d-ac9b-fcdc3f412bbc/content>
- Retrieved for verification: 2026-07-29.
- Retrieved byte length: `1,477,621`.
- SHA-256: `eeadac5ff522afffbb431f94b0a32008a300603861db09b89d2ec250d8e94aa6`.
- Repository policy: the PDF is not committed. The citation, acquisition
  record, and checksum are retained instead.

## Code and supplemental-artifact search

On 2026-07-29, public web searches using the exact paper title with “code” and
“GitHub,” the three author names with the title/topic, GitHub-domain searches,
and Imperial-domain searches found the manuscript and bibliographic records,
but no author-maintained source repository or supplemental parameter artifact.
This is an acquisition result, not evidence that no private or unindexed
artifact exists.

The strict ledger therefore keeps omitted model-defining values unresolved.
Author code, archived run configs, seeds, follower metadata, or direct author
clarification should be checksummed and recorded here before their provenance
status is changed.

## Predecessor paper

The 2022 paper extends the model of Gausen, Luk and Guo (2021), "Can We Stop
Fake News? Using Agent-Based Modelling to Evaluate Countermeasures for
Misinformation on Social Media" (reference [17] in the 2022 paper), and takes
its agent states from it.

- Source: ICWSM 2021 Workshop Proceedings (MEDIATE 2021), DOI
  `10.36190/2021.63`, PDF at
  `https://workshop-proceedings.icwsm.org/pdf/2021_63.pdf`.
- Retrieved 2026-12-10: 5 pages, 427,865 bytes, sha256
  `46a885cd4fd10d234e4ad6df1ada73f444951d58fd02f42284196a505856ff76`.
- The Imperial-hosted copy (`www.doc.ic.ac.uk/~cg1710/pub/mt21ag.pdf`)
  returns HTTP 404. The MEDIATE 2021 programme page links the DOI.
- The PDF is not stored in the repository (AAAI copyright).

The [17] model has no newsfeed and no beliefs. Each timestep every believer
tries to convert each susceptible neighbour, and exposed neighbours can become
deniers. Deniers then vaccinate and cure. It settles two things for the best
reading:

- Its spread metric and its initially infected share are percentages of the
  population. That supports reading the 2022 Phi as 100 x N_tweets / N_agents
  and the Table 2 seed values (0.7, 0.5, 0.6) as percentages. At the paper's
  settings these give the same Phi scale (tweets / 10) and seed counts
  (7, 5, 6) as the figure-derived readings, so no result changes.
- Its contagion tests every exposure, which matches the per-item reshare rule
  of the 2022 Fig. 1. Nothing in [17] supports the per-view rule.

It does not settle the network, the newsfeed, the probability distributions,
the Bayesian update or the verified-user effect. It also raises a question:
[17] limits spread through its deny pathway, but the 2022 paper keeps the deny
state without any probability for entering it. The evidence file
(`best_reading_evidence.json`, `predecessor_source`) records the details. A
deny-on-exposure reading was then declared and run as an exploratory block.
It bounds the per-item spread but does not reach the Fig. 2 level (see
`BEST_READING_RESULTS.md`).

## Figure-derived evidence

On 2026-12-10 the embedded raster figures of the checksummed manuscript were
extracted at native resolution with poppler (`pdfimages`) and digitised with a
standard-library script. The script locates the axes and tick marks, maps
pixels to data from the tick labels, and takes marker centroids and grey-band
heights. Neither the extracted images nor the script are committed. The
recovered values, methods, residuals and the ledger items they bear on are
recorded in `experiments/paper2022/best_reading_evidence.json`. Main findings:

- Fig. 2 simulated markers all lie on multiples of 0.1, so simulated Phi
  divides story tweets by N_agents / N_followers = 10.
- The seed-step bands equal Table 2's initially infected values (0.7, 0.5,
  0.6), so those values are seed-step Phi; Helric's value is 0.6.
- Observed markers equal raw hourly tree-record counts (ROOT and duplicates
  included) divided by 99.0 (Tupac), 373.9 (Bieber) and 92.1 (Helric).
- Recomputing RMSE from the paper's own Fig. 2 points at the observed hours
  gives 0.184 to 0.192, against the reported 0.18.

These values are `figure_derived` for the best-reading profile only. They do
not change any strict-ledger status.

## Social-media data

Raw ACL2017/Twitter-derived files remain local and ignored. No hydrated user
profile or restricted cascade data was copied into this repository. The local
cascade material does not contain the case-level mean follower evidence needed
for strict observed-population scaling.
