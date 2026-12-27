"""Deterministic synthetic artifact text for the generator personas.

All text is invented. No real logs, names, colleges or personal data appear.
Genuine artifacts draw from varied sentence pools so different events share
few 5-word shingles; padded and scripted_fake artifacts come from fixed
templates with a single changing slot, so they are near-duplicates by design
(spec section 14).
"""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass
from typing import Any


def artifact_sha256(text: str) -> str:
    """Hex SHA-256 of the UTF-8 artifact text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def make_artifact(kind: str, text: str) -> dict[str, Any]:
    """Build the signed artifact object: kind, sha256, byte size and text."""
    return {
        "kind": kind,
        "sha256": artifact_sha256(text),
        "size_bytes": len(text.encode("utf-8")),
        "text": text,
    }


@dataclass(frozen=True)
class StepPool:
    """Sentence pools for one skill domain."""

    steps: tuple[str, ...]
    checks: tuple[str, ...]
    outcomes: tuple[str, ...]


STEP_POOLS: dict[str, StepPool] = {
    "python": StepPool(
        steps=(
            "Wrote a small parser that reads the supplier manifest and groups rows by "
            "warehouse code",
            "Split the report builder into three functions so each stage can be tested alone",
            "Added retry handling around the upload call and logged every failed attempt "
            "with its row number",
            "Replaced repeated dictionary lookups with a single pass over the records",
            "Added type hints and a docstring to the invoice normaliser",
            "Fixed an off-by-one error in the pagination helper that skipped the final page",
            "Cached the reference table in memory to avoid re-reading it for every row",
            "Wrote a unit test for the date parser using three sample formats",
            "Moved hard-coded column names into a shared settings dictionary",
            "Packaged the cleaning script so a colleague can run it from the command line",
        ),
        checks=(
            "Ran the test suite and confirmed every case passes",
            "Compared the first ten output rows against the input by hand",
            "Checked that an empty input file returns an empty list instead of crashing",
            "Dry-ran the script on a copy of the folder before overwriting anything",
        ),
        outcomes=(
            "Updated the repository README with the new command and a short example",
            "Committed the change with a note explaining the edge case that was fixed",
            "Saved the run log next to the script for the weekly review",
        ),
    ),
    "data-cleaning": StepPool(
        steps=(
            "Removed duplicate order rows where the order number and warehouse matched",
            "Filled missing city values from the postal code lookup table",
            "Normalised date strings from three formats into a single calendar layout",
            "Trimmed stray spaces from customer names and collapsed double spaces in addresses",
            "Replaced inconsistent region labels with the approved list of four zones",
            "Split the combined address column into street, city and postal code",
            "Dropped a test row that had been inserted by the vendor during setup",
            "Converted currency amounts stored as text into integer paise before summing",
            "Flagged rows with negative quantities for a manual check",
            "Merged the returns sheet into the main orders sheet using the order number",
        ),
        checks=(
            "Compared row counts before and after each cleaning step",
            "Spot-checked twenty rows against the source export",
            "Verified that no order number appears twice in the cleaned file",
            "Confirmed the total amount matches the finance summary to the rupee",
        ),
        outcomes=(
            "Exported the cleaned table and a short change list for the reviewer",
            "Saved the cleaning steps as a reusable checklist for next month",
            "Wrote a note listing the four assumptions made about missing values",
        ),
    ),
    "sql": StepPool(
        steps=(
            "Wrote a query that groups monthly sales by region and product category",
            "Added an index hint after checking the query plan for the slow report",
            "Joined the returns table with a left join so orders without returns stay in "
            "the result",
            "Filtered out cancelled orders before the aggregation step",
            "Replaced a correlated subquery with a common table expression for readability",
            "Checked that the date filter uses the first day of the month consistently",
            "Added a having clause to list only regions with more than ten orders",
            "Computed the average delivery delay in whole days using integer division",
            "Broke the report into two views so the finance team can reuse the base totals",
            "Compared the query output with last month's spreadsheet totals",
        ),
        checks=(
            "Ran the query on the staging copy and reviewed the first fifty rows",
            "Checked that the totals match the summary dashboard",
            "Explained the query plan and confirmed the index is used",
            "Verified that the left join does not multiply order rows",
        ),
        outcomes=(
            "Saved the query with comments explaining each filter",
            "Shared the result table with the reviewer for sign-off",
            "Added the query to the reporting folder with a short description",
        ),
    ),
    "pandas": StepPool(
        steps=(
            "Read the CSV in chunks and concatenated the frames into one table",
            "Converted the timestamp column with to_datetime and dropped rows with "
            "unreadable dates",
            "Grouped by skill tag and counted completed tasks for each week",
            "Used merge with indicator enabled to find orders missing from the lookup file",
            "Replaced nested loops with a vectorised string contains check",
            "Pivoted the table so each region became a column for the chart",
            "Filled gaps in the daily series with zero before drawing the trend line",
            "Removed outliers above the ninety-ninth percentile only after "
            "inspecting them",
            "Renamed columns to lowercase snake case for consistency",
            "Exported the summary frame to a CSV and a small markdown table",
        ),
        checks=(
            "Checked the shape and dtypes of the frame after each step",
            "Compared five sampled rows with the original file",
            "Confirmed the weekly totals add up to the monthly total",
            "Previewed the summary table and checked the column names",
        ),
        outcomes=(
            "Saved the notebook with markdown notes for each decision",
            "Wrote a short summary of the three largest changes in the data",
            "Shared the cleaned frame with the analyst who requested it",
        ),
    ),
    "visualization": StepPool(
        steps=(
            "Built a bar chart comparing completed tasks across the four regions",
            "Replaced the rainbow palette with two colours that stay readable in print",
            "Added direct labels to the bars so the chart works without a legend",
            "Sorted the categories by value instead of alphabetically",
            "Moved the axis title next to the tick labels to save space",
            "Added a subtitle stating the date range covered by the data",
            "Chose a dot plot for the second panel to avoid repeating the bar style",
            "Set the y-axis to start at zero so differences are not exaggerated",
            "Labelled the units in the header instead of on every tick",
            "Checked the chart in greyscale to confirm the categories remain distinct",
        ),
        checks=(
            "Reviewed the chart at laptop size and on a projector",
            "Confirmed every number on the chart matches the summary table",
            "Checked that the longest category label is not cut off",
            "Asked a colleague to read the chart without extra explanation",
        ),
        outcomes=(
            "Exported the chart as an SVG and kept the source file for edits",
            "Wrote two sentences under the chart describing the main pattern",
            "Added the chart to the weekly report with a link to the data",
        ),
    ),
    "statistics": StepPool(
        steps=(
            "Computed the median delivery time per region and the interquartile range",
            "Compared the before and after groups with a two-sample test and reported the "
            "effect size",
            "Checked the distribution of task durations before choosing a summary measure",
            "Removed one clearly mistyped duration after confirming it with the source sheet",
            "Grouped the survey answers into four buckets using the agreed cut points",
            "Reported proportions as whole percentages and stated the denominator each time",
            "Added a note that the sample covers one month and may not generalise",
            "Drew a simple histogram to show the long right tail in repair times",
            "Computed the correlation between practice hours and scores as a cautionary check",
            "Re-ran the summary after fixing a duplicated entry in the source list",
        ),
        checks=(
            "Recomputed the totals from the raw rows to confirm the summary",
            "Checked the units of every column before averaging",
            "Compared the result with the earlier report and explained the difference",
            "Reviewed the assumptions list with the reviewer before sharing",
        ),
        outcomes=(
            "Wrote a short methods note describing the sample and the measures used",
            "Saved the calculation sheet next to the report for reference",
            "Shared the findings with two clear caveats about sample size",
        ),
    ),
    "web-scraping": StepPool(
        steps=(
            "Fetched the public catalogue pages one at a time with a two-second pause "
            "between requests",
            "Parsed the listing table with an HTML parser instead of regular expressions",
            "Saved the raw HTML for each page so the extraction can be rerun offline",
            "Skipped the promotional banner and collected only the product rows",
            "Converted prices written as text into integer amounts and dropped the currency symbol",
            "Added a check that the row count on each page matches the pagination total",
            "Retried two failed requests and logged the status codes for the rest",
            "Normalised product names by trimming whitespace and fixing capitalisation",
            "Stopped after the third empty page instead of guessing the total page count",
            "Deduplicated entries that appeared in both the featured and main sections",
        ),
        checks=(
            "Compared ten parsed rows against the saved page source",
            "Confirmed the script respects the site's public rate limits",
            "Checked that no personal details were collected from the pages",
            "Reviewed the output file for missing titles and prices",
        ),
        outcomes=(
            "Saved the results as a CSV with one row per product",
            "Wrote a short note about the collection date and page count",
            "Added the parser to the shared folder with usage instructions",
        ),
    ),
}

SKILL_ARTIFACT_KIND: dict[str, tuple[str, ...]] = {
    "python": ("script", "workflow"),
    "data-cleaning": ("dataset", "report"),
    "sql": ("query",),
    "pandas": ("notebook",),
    "visualization": ("chart",),
    "statistics": ("analysis",),
    "web-scraping": ("dataset", "script"),
}


def genuine_artifact(
    rng: random.Random, skill: str, work_index: int
) -> tuple[str, str]:
    """Return (kind, text) for one genuine work event; varied across events."""
    pool = STEP_POOLS.get(skill, STEP_POOLS["python"])
    steps = rng.sample(pool.steps, k=3)
    check = rng.choice(pool.checks)
    outcome = rng.choice(pool.outcomes)
    kind = rng.choice(SKILL_ARTIFACT_KIND.get(skill, ("report",)))
    body = " ".join(f"{number}) {step}." for number, step in enumerate(steps, start=1))
    text = (
        f"{kind.title()} note {work_index:03d} for {skill}. "
        f"{body} Check: {check}. Outcome: {outcome}. "
        f"Reference: work-item-{work_index:04d}."
    )
    return kind, text


# Three long templates with one changing number slot each. Changing a single
# token keeps 5-gram Jaccard well above 0.8 against other copies of the same
# theme, while different themes stay dissimilar.
PADDED_THEMES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "report",
        (
            "Cleaning pipeline run {n}: loaded the weekly orders export, removed duplicate rows, "
            "filled missing city values from the lookup table, trimmed stray spaces from customer "
            "names, normalised three date formats into one layout, and checked row counts against "
            "the source export. Exported the cleaned table and a short change list for the "
            "reviewer, "
            "then saved the steps as a reusable checklist for the next month and noted the "
            "assumptions made about missing values in the handover document for the "
            "reporting team.",
        ),
    ),
    (
        "query",
        (
            "Report build run {n}: joined the orders table with the returns table using a "
            "left join, "
            "filtered cancelled orders before aggregation, grouped monthly sales by region and "
            "product category, and computed average delivery delay in whole days. Compared totals "
            "with the finance summary and the dashboard, confirmed the left join did not "
            "multiply "
            "order rows, and explained the query plan to the reviewer before saving the "
            "report with "
            "comments describing each filter and a short description for the reporting "
            "folder.",
        ),
    ),
    (
        "chart",
        (
            "Chart review run {n}: built a bar chart comparing completed tasks across four "
            "regions, "
            "sorted categories by value, added direct labels so the chart works without a legend, "
            "labelled units in the header, and set the vertical axis to start at zero. Checked the "
            "chart in greyscale, confirmed every number matches the summary table, reviewed it at "
            "laptop size, and asked a colleague to read it without extra explanation before "
            "exporting the SVG and adding two sentences describing the main pattern to the report.",
        ),
    ),
)

PADDED_THEME_SKILLS: tuple[str, ...] = ("data-cleaning", "sql", "visualization")


def padded_artifact(theme_index: int, variant: int) -> tuple[str, str]:
    """Return (kind, text) for a padded artifact: a themed template, one number changed."""
    kind, (template,) = PADDED_THEMES[theme_index % len(PADDED_THEMES)]
    return kind, template.format(n=variant)


FAKE_TEMPLATE = (
    "Automated task template run {n}: opened the assigned worksheet, copied the weekly figures "
    "into the prepared table, applied the standard filter, filled every highlighted cell with the "
    "default value, saved the workbook under the usual name, checked the row count against the "
    "sample, confirmed the formatting matches the example, noted the batch number in the header, "
    "and submitted the completed file through the regular form. This reproducible routine follows "
    "the same steps each time, uses the same wording in every note, and produces a consistent "
    "output that needs no further edits before the daily review meeting and the weekly "
    "summary email."
)


def fake_artifact(variant: int) -> tuple[str, str]:
    """Return (kind, text) for a scripted_fake artifact: one template, one number changed."""
    return "workflow", FAKE_TEMPLATE.format(n=variant)
