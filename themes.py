"""Content-based theme tagging (standard library only, deterministic).

Each note/file body is stripped of HTML and Bipsync boilerplate, then scored
against the keyword taxonomy in config.json ("themes.taxonomy"). A theme is
assigned when enough distinct terms match; the top `max_per_item` themes win.
Bodies are read from local, git-ignored files and never leave this machine;
only the resulting theme names are written into the dashboard.
"""
from __future__ import annotations

import html
import json
import re
from collections import Counter
from pathlib import Path

TAG = re.compile(r"<[^>]+>")
BOILER = re.compile(
    r"(Author:.*?Created:\s*\d{1,2} \w{3} \d{4}|Effective Date\s*\d{1,2} \w{3} \d{4}|"
    r"Generated from Bipsync on \d{1,2} \w{3} \d{4})", re.S)
WORD = re.compile(r"[a-z][a-z'\-]{2,}")
STOP = set("""the and for with that this from are was were has have had will would can not but its their our
 you your all any per via into out new one two may more than also been being under over such other these those
 each between within which who whom what when where while about after before during upon only most some
 fund funds partners capital management llc inc corp ltd limited""".split())


def clean(text: str, limit: int) -> str:
    text = TAG.sub(" ", text or "")
    text = BOILER.sub(" ", html.unescape(text))
    return re.sub(r"\s+", " ", text)[:limit]


def load_content(paths: list[str]) -> dict[str, str]:
    import glob
    out: dict[str, str] = {}
    for p in paths:
        for f in sorted(glob.glob(p)):
            data = json.loads(Path(f).read_text(encoding="utf-8"))
            for it in data["results"] if isinstance(data, dict) else data:
                if it.get("content"):
                    out[it["id"]] = it["content"]
    return out


def compile_taxonomy(cfg: dict) -> list[tuple[str, list[re.Pattern]]]:
    return [(name, [re.compile(r"\b" + t + r"\b", re.I) for t in terms])
            for name, terms in cfg["taxonomy"].items()]


def tag(text: str, taxonomy, cfg: dict) -> list[str]:
    """Return theme names for one body of text."""
    short = len(text) < cfg.get("short_text_chars", 1500)
    need = cfg.get("min_terms_short", 1) if short else cfg.get("min_terms", 2)
    scored = []
    for name, pats in taxonomy:
        hits = [p for p in pats if p.search(text)]
        if len(hits) >= need:
            freq = sum(len(p.findall(text)) for p in hits)
            scored.append((len(hits), freq, name))
    scored.sort(reverse=True)
    return [n for _, _, n in scored[: cfg.get("max_per_item", 3)]]


def tag_all(contents: dict[str, str], cfg: dict) -> dict[str, list[str]]:
    tax = compile_taxonomy(cfg)
    limit = cfg.get("max_chars", 30000)
    return {i: tag(clean(c, limit), tax, cfg) for i, c in contents.items()}


def emerging_terms(contents: dict[str, str], cfg: dict, top: int = 40) -> list[tuple[str, int]]:
    """Frequent terms not covered by the taxonomy, for tuning it (python3 themes.py --suggest)."""
    tax = compile_taxonomy(cfg)
    df: Counter = Counter()
    for c in contents.values():
        text = clean(c, cfg.get("max_chars", 30000)).lower()
        df.update({w for w in WORD.findall(text) if w not in STOP})
    covered = lambda w: any(p.search(w) for _, ps in tax for p in ps)
    return [(w, n) for w, n in df.most_common(600) if not covered(w)][:top]


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("content", nargs="+")
    ap.add_argument("--config", default=str(Path(__file__).with_name("config.json")))
    ap.add_argument("--suggest", action="store_true")
    a = ap.parse_args()
    cfg = json.loads(Path(a.config).read_text())["themes"]
    c = load_content(a.content)
    if a.suggest:
        for w, n in emerging_terms(c, cfg):
            print(f"{n:5d}  {w}")
    else:
        t = tag_all(c, cfg)
        cnt = Counter(x for v in t.values() for x in v)
        print(f"{sum(1 for v in t.values() if v)} of {len(t)} tagged")
        for k, v in cnt.most_common():
            print(f"{v:5d}  {k}")
