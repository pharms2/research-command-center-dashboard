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
Pull notes with the Asset Owner MCP `searchResearch` using the `search` block of `config.json` (sort by updated, `pageSize` 50, follow `endCursor` until `hasNextPage` is false), save each page to `pages/` (git-ignored), then:

```bash
python3 build_dashboard.py "pages/*.json"     # writes output/research-command-center.html
python3 build_dashboard.py "sample/*.json" -o output/demo.html   # demo
python3 publish_to_app_engine.py --dry-run     # optional; set publish.enabled and credentials env vars first
```

Open the HTML from disk. Note content is never requested, only titles, tags, authors and dates. Credentials for publishing come from environment variables, never from files.
