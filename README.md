# research-command-center-dashboard
Research Command Center for Bipsync Asset Owner: one static dashboard showing research activity, manager coverage and what needs attention, built from `searchResearch` notes. Adapted from the cash-management / Transaction Overview pipeline.

- `config.json`: search filters, coverage thresholds (Cooling / Stale), which review statuses count as open, build and publish settings
- `build_dashboard.py`: turns saved `searchResearch` pages into one static HTML file (Python standard library only)
- `template.html`: the dashboard (inline SVG, no network or CDN; edit this, never the output)
- `publish_to_app_engine.py`: optional publish to Bipsync App Engine (`publish.enabled`; credentials come from environment variables)
- `sample/sample.json`: synthetic demo data (fictional managers) for trying the build offline

## What it shows
- KPI cards: notes in view, last 30 days, managers covered (and how many are stale), open reviews, untagged notes. The last three double as one-click filters.
- Research activity: stacked bars by note type, grouped by Week, Month or Quarter.
- Manager coverage: last note date, note count and Active / Cooling / Stale status per manager (click a name to filter).
- Attention queue: notes with a pending review or no manager, fund or asset class tag.
- Breakdowns by asset class and author, plus a sortable, paged notes table with CSV export.
- Filters (Note type, Sub type, Manager, Fund, Asset class, Author, Review, dates, title search) narrow each other.

## Refresh
Pull one year of notes, from 365 days ago through today, with the Asset Owner MCP `searchResearch` tool (the `search` block of `config.json` holds the settings):

1. Set `type` to `{"in": ["NOTE"]}` (`equals` does not exclude imported Files), `createdAt.greaterThan` to today minus 365 days (for example `2025-12-03T00:00:00Z`), `sortBy` to `CREATED_AT` descending, `selectedFields` to the list in `config.json`, and `includeNoteContent` to `true` (the bodies feed the content themes and keep every page large enough to be saved to a file).
2. Use `pageSize` 50 (the tool maximum; drop that page to 25 if it returns Bad Gateway). Pass each response's `endCursor` as `cursor` and repeat until `hasNextPage` is false. A year is about 29 pages (bulk imports put many notes on one day).
3. Save each page, unchanged, as `pages/p01.json`, `pages/p02.json`, and so on (git-ignored). Large responses are saved to a file by the tool; copy that file instead of retyping it. Only the final, small page comes back inline: write it unchanged as JSON (the expiring `fileDownloadUrl` may be dropped), then check it parses, has the same item count as the response, and repeats no id from earlier pages.
4. Build and, optionally, publish:

```bash
python3 build_dashboard.py "pages/*.json"     # writes output/research-command-center.html
python3 build_dashboard.py "sample/*.json" -o output/demo.html   # demo
python3 publish_to_app_engine.py --preview-merge   # check only, nothing is posted
python3 publish_to_app_engine.py                   # publish (publish.enabled, credentials in env vars)
```

The build keeps notes whose own date falls within `build.window_days` (365) before today; upcoming (future-dated) notes are kept but not counted as recent or as volume. Pulling by created date can include notes whose effective date is older or newer, so the window is applied again at build time. Change `search.since_days` and `build.window_days` together to use a different window.

Open the HTML from disk. Note content is never requested, only titles, tags, authors and dates. Credentials for publishing come from environment variables, never from files.

## Content-based themes

The Themes panel and the Theme filter are derived from the **body text** of each note or file, not from the Topics field.

1. Pull items and bodies in ONE pass: the same search (`type {"in":["NOTE"]}`, `createdAt.greaterThan` = today minus 365 days, cursor paging, `pageSize 50`, 25 on Bad Gateway) with `includeNoteContent: true` and the metadata `selectedFields`, saving each page as `pages/pNN.json`. Including bodies makes every page large enough for the tool to save it to disk (small pages come back inline and cannot be copied reliably). Bodies stay local: `pages/` and `content/` are git-ignored and only the resulting theme names reach the dashboard.
2. `python3 build_dashboard.py "pages/*.json"` reads the bodies from `pages/*.json` (and any older `content/*.json`), strips HTML and Bipsync boilerplate, and scores each body against the keyword taxonomy in `config.json` (`themes.taxonomy`). A theme is assigned when at least `min_terms` distinct terms match (`min_terms_short` for short bodies), keeping the top `max_per_item`.
3. Tune the taxonomy in `config.json`. `python3 themes.py "pages/*.json"` prints theme counts; add `--suggest` to list frequent terms the taxonomy does not cover yet.

Items with no matching body (or no saved bodies) simply have no theme.
