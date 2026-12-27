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
            "Rewrote the CSV exporter to stream rows instead of building one large list",
            "Replaced a nested loop over the audit table with a dictionary keyed by request id",
            "Added a command-line flag so the importer can run on a single month",
            "Raised a clear error when the input folder has no matching files",
            "Logged the row count before and after each cleaning stage",
        ),
        checks=(
            "Ran the test suite and confirmed every case passes",
            "Compared the first ten output rows against the input by hand",
            "Checked that an empty input file returns an empty list instead of crashing",
            "Dry-ran the script on a copy of the folder before overwriting anything",
            "Ran the script on last month's files and compared the totals with the archive",
            "Checked that malformed dates are reported with their line numbers",
            "Read through the error paths with a teammate before merging",
        ),
        outcomes=(
            "Updated the repository README with the new command and a short example",
            "Committed the change with a note explaining the edge case that was fixed",
            "Saved the run log next to the script for the weekly review",
            "Opened a short note listing the files touched and why",
            "Added a usage example to the team wiki page",
            "Kept the old script beside the new one until the next release",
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
            "Standardised phone numbers to ten digits and moved country codes to their own column",
            "Removed rows where the order date was later than the dispatch date",
            "Matched city spellings against a list of approved names from the master sheet",
            "Split the order identifier into year, region code and sequence number",
            "Dropped the internal remarks column before sharing the file",
        ),
        checks=(
            "Compared row counts before and after each cleaning step",
            "Spot-checked twenty rows against the source export",
            "Verified that no order number appears twice in the cleaned file",
            "Confirmed the total amount matches the finance summary to the rupee",
            "Counted blank cells in every column and listed the columns affected",
            "Compared five random rows side by side with the original sheet",
            "Confirmed the cleaned file opens without warnings in the reporting tool",
        ),
        outcomes=(
            "Exported the cleaned table and a short change list for the reviewer",
            "Saved the cleaning steps as a reusable checklist for next month",
            "Wrote a note listing the four assumptions made about missing values",
            "Stored the cleaned copy in the shared folder with a dated filename",
            "Left a comment on each changed column explaining the rule used",
            "Sent a one-page summary of the changes to the team lead",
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
            "Added a case expression to group order sizes into small, medium and large",
            "Wrote a ranking query that orders customers by total spending per quarter",
            "Moved the date range into two parameters so the report can be reused monthly",
            "Removed a duplicate join that doubled the sales totals",
            "Joined the warehouse table to show city names instead of codes",
        ),
        checks=(
            "Ran the query on the staging copy and reviewed the first fifty rows",
            "Checked that the totals match the summary dashboard",
            "Explained the query plan and confirmed the index is used",
            "Verified that the left join does not multiply order rows",
            "Compared the row count with the source table before and after each join",
            "Ran the report for two past months and checked the totals by hand",
            "Tested the query with an empty date range to confirm it returns no rows",
        ),
        outcomes=(
            "Saved the query with comments explaining each filter",
            "Shared the result table with the reviewer for sign-off",
            "Added the query to the reporting folder with a short description",
            "Stored the query in the reports folder with a sample output",
            "Wrote two lines above the query describing what each section computes",
            "Shared the revised totals with the finance analyst for approval",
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
            "Replaced a slow apply call with a vectorised calculation on whole columns",
            "Merged the product catalogue to fill missing category names",
            "Resampled the daily records to weekly totals before plotting",
            "Split the full name column into first and last name fields",
            "Dropped exact duplicate rows after sorting by order date and ID",
        ),
        checks=(
            "Checked the shape and dtypes of the frame after each step",
            "Compared five sampled rows with the original file",
            "Confirmed the weekly totals add up to the monthly total",
            "Previewed the summary table and checked the column names",
            "Printed the first and last five rows after every transformation",
            "Compared the sum of the amount column with the ledger total",
            "Checked for missing values in the date columns after the merge",
        ),
        outcomes=(
            "Saved the notebook with markdown notes for each decision",
            "Wrote a short summary of the three largest changes in the data",
            "Shared the cleaned frame with the analyst who requested it",
            "Saved the notebook with the output tables visible under each step",
            "Added a short note explaining which rows were excluded and why",
            "Exported the filtered table as a CSV for the weekly review",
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
            "Grouped small categories together under an others label to reduce clutter",
            "Annotated the peak month with a short note about the festival sale",
            "Switched the stacked bars to small multiples for easier comparison",
            "Aligned the chart title and subtitle to the left edge of the plot area",
            "Adjusted the margins so the legend does not overlap the bars",
        ),
        checks=(
            "Reviewed the chart at laptop size and on a projector",
            "Confirmed every number on the chart matches the summary table",
            "Checked that the longest category label is not cut off",
            "Asked a colleague to read the chart without extra explanation",
            "Viewed the chart on a phone screen and enlarged the labels where needed",
            "Compared the plotted totals with the underlying summary table",
            "Exported the figure at print resolution and checked for clipped text",
        ),
        outcomes=(
            "Exported the chart as an SVG and kept the source file for edits",
            "Wrote two sentences under the chart describing the main pattern",
            "Added the chart to the weekly report with a link to the data",
            "Added the chart to the monthly slide deck with a one-line caption",
            "Saved the plotting script beside the figure so the colours can be reused",
            "Shared a draft with the programme officer and recorded her comments",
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
            "Checked the missing answers in the survey before computing percentages",
            "Computed the average waiting time separately for each district",
            "Tested whether the difference between the two batches was larger than chance",
            "Reported the median and the range because two values were extreme",
            "Recalculated the monthly rate using the population figures from the census",
        ),
        checks=(
            "Recomputed the totals from the raw rows to confirm the summary",
            "Checked the units of every column before averaging",
            "Compared the result with the earlier report and explained the difference",
            "Reviewed the assumptions list with the reviewer before sharing",
            "Checked the formulas by recalculating two districts with a calculator",
            "Confirmed the percentages add up to one hundred within rounding",
            "Compared the summary with the earlier quarter to catch copying errors",
        ),
        outcomes=(
            "Wrote a short methods note describing the sample and the measures used",
            "Saved the calculation sheet next to the report for reference",
            "Shared the findings with two clear caveats about sample size",
            "Added a table of the counts behind every percentage in the report",
            "Wrote three lines on the method so another analyst can repeat it",
            "Sent the draft to the programme team for a sense check",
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
            "Added the search keyword to the request so every page follows the same query",
            "Extracted the product title with the heading tag inside each result card",
            "Stored the page number and fetch time with every scraped row",
            "Skipped listings without a price instead of filling in a zero",
            "Converted the scraped table into a CSV with consistent column names",
        ),
        checks=(
            "Compared ten parsed rows against the saved page source",
            "Confirmed the script respects the site's public rate limits",
            "Checked that no personal details were collected from the pages",
            "Reviewed the output file for missing titles and prices",
            "Fetched three pages and compared each parsed count with the site's pager",
            "Checked the output for duplicate titles and empty prices",
            "Re-ran the script on the saved HTML to confirm it does not need the network",
        ),
        outcomes=(
            "Saved the results as a CSV with one row per product",
            "Wrote a short note about the collection date and page count",
            "Added the parser to the shared folder with usage instructions",
            "Saved the CSV with a header row and one line per listing",
            "Wrote a short note on the pages visited and the date of collection",
            "Added the script to the shared tools folder with the required packages",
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
    steps = rng.sample(pool.steps, k=4)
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
