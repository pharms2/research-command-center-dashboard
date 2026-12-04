#!/usr/bin/env python3
"""
Build the Research Command Center from Bipsync searchResearch results.

Input: one or more JSON files. Each is either a raw searchResearch response
({"results": [...], "hasNextPage": ...}) or a plain list of result items, so
every saved page can be passed as-is. Notes are de-duplicated by id.

    python3 build_dashboard.py "pages/*.json"
    python3 build_dashboard.py "sample/*.json" -o output/demo.html

Output is a single static HTML file (no server, no network, no CDN). Open it
from disk. Standard library only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
PLACEHOLDER = "/*__RESEARCH_DATA__*/null"


def load_items(paths: list[str]) -> list[dict]:
    files: list[str] = []
    for p in paths:
        files.extend(sorted(glob.glob(p)) or [p])
    items: list[dict] = []
    for f in files:
        data = json.loads(Path(f).read_text(encoding="utf-8"))
        items.extend(data["results"] if isinstance(data, dict) else data)
    return items


def refs(value) -> list[dict]:
    return [{"id": x.get("id", ""), "name": x["name"], "url": x.get("webUrl") or ""}
            for x in (value or []) if isinstance(x, dict) and x.get("name")]


def normalize(items: list[dict], cfg: dict, themes: dict[str, list[str]] | None = None) -> tuple[list[dict], dict]:
    themes = themes or {}
    open_reviews = set(cfg.get("review", {}).get("open", ["Pending"]))
    seen: set[str] = set()
    rows: list[dict] = []
    skipped = {"duplicate": 0, "no_date": 0}

    for it in items:
        if it["id"] in seen:
            skipped["duplicate"] += 1
            continue
        seen.add(it["id"])
        date = it.get("noteEffectiveDate") or (it.get("createdAt") or "")[:10]
        if not date:
            skipped["no_date"] += 1
            continue
        author = it.get("author") or {}
        review = it.get("noteReviewStatus")
        review = review[0] if isinstance(review, list) and review else (review or "")
        types = it.get("noteNoteType") or []
        rows.append({
            "id": it["id"],
            "title": it.get("title") or "(untitled)",
            "url": it.get("webUrl") or cfg["note_url"].replace("{id}", it["id"]),
            "date": date[:10],
            "created": (it.get("createdAt") or "")[:10] or date[:10],
            "updated": (it.get("updatedAt") or "")[:10],
            "author": author.get("name") or "Unknown",
            "types": types or ["Untyped"],
            "subTypes": it.get("noteSubType") or [],
            "managers": [m["name"] for m in refs(it.get("noteManagers"))],
            "managerUrls": [m["url"] for m in refs(it.get("noteManagers"))],
            "funds": [f["name"] for f in refs(it.get("noteFunds"))],
            "fundUrls": [f["url"] for f in refs(it.get("noteFunds"))],
            "assetClasses": [a["name"] for a in refs(it.get("noteAssetClasses"))],
            "assetClassUrls": [a["url"] for a in refs(it.get("noteAssetClasses"))],
            "topics": [t["name"] for t in refs(it.get("noteTopics"))],
            "topicUrls": [t["url"] for t in refs(it.get("noteTopics"))],
            "themes": themes.get(it["id"], []),
            "review": review,
            "reviewOpen": review in open_reviews,
            "untagged": not (it.get("noteManagers") or it.get("noteFunds") or it.get("noteAssetClasses")),
        })
    rows.sort(key=lambda r: (r["date"], r["title"]))
    return rows, skipped


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inputs", nargs="+", help="searchResearch result files (globs allowed)")
    ap.add_argument("-o", "--output", default=None, help="default: build.output in config.json")
    ap.add_argument("--config", default=str(HERE / "config.json"))
    ap.add_argument("--days", type=int, default=None, help="only keep notes dated within this many days before --as-of (default: build.window_days in config.json; 0 = all)")
    ap.add_argument("--as-of", default=None, help="YYYY-MM-DD used for recency and staleness (default: today, New York)")
    args = ap.parse_args()

    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    themes: dict[str, list[str]] = {}
    tcfg = cfg.get("themes")
    if tcfg:
        import themes as th
        globs = tcfg["content_glob"]
        globs = [globs] if isinstance(globs, str) else globs
        contents = th.load_content([str(HERE / g) for g in globs])
        themes = th.tag_all(contents, tcfg)
        print(f"  content themes: {len(contents)} bodies read, {sum(1 for v in themes.values() if v)} tagged")
    rows, skipped = normalize(load_items(args.inputs), cfg, themes)
    now = dt.datetime.now(ZoneInfo("America/New_York"))
    as_of = args.as_of or now.strftime("%Y-%m-%d")
    days = cfg["build"].get("window_days", 0) if args.days is None else args.days
    if days:
        cutoff = (dt.date.fromisoformat(as_of) - dt.timedelta(days=days)).isoformat()
        before = len(rows)
        rows = [r for r in rows if r["date"] >= cutoff]  # future-dated notes (upcoming meetings) are kept
        skipped["outside_window"] = before - len(rows)
    if not rows:
        print("No usable notes found in the input.", file=sys.stderr)
        return 1

    data = {
        "generatedAt": dt.datetime.now().isoformat(timespec="seconds"),
        "generatedLabel": now.strftime("Data as of %b %-d, %Y %-I:%M %p %Z"),
        "asOf": as_of,
        "coolingDays": cfg["coverage"]["cooling_days"],
        "staleDays": cfg["coverage"]["stale_days"],
        "recentDays": cfg.get("recent_days", 30),
        "rows": rows,
    }
    bcfg = cfg["build"]
    template = (HERE / bcfg["template"]).read_text(encoding="utf-8")
    if PLACEHOLDER not in template:
        print("Template is missing the data placeholder.", file=sys.stderr)
        return 1
    payload = json.dumps(data, separators=(",", ":")).replace("</", "<\\/")
    out = HERE / (args.output or bcfg["output"])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(template.replace(PLACEHOLDER, payload), encoding="utf-8")

    print(f"Wrote {out}")
    print(f"  {len(rows)} notes, {rows[0]['date']} to {rows[-1]['date']}")
    print(f"  managers {len({m for r in rows for m in r['managers']})}, funds {len({f for r in rows for f in r['funds']})}, authors {len({r['author'] for r in rows})}")
    print(f"  open reviews {sum(r['reviewOpen'] for r in rows)}, untagged {sum(r['untagged'] for r in rows)}")
    print(f"  skipped: {skipped}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
