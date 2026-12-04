#!/usr/bin/env python3
"""
Publish the Research Command Center dashboard to Bipsync App Engine.

Reads the `publish` block of config.json and builds the Research Command Center page item
(publish.item) with the generated map HTML in it. It gets an access token with
the OAuth client credentials grant, GETs the pages App Engine already holds
(/v1/page by default), adds or replaces the Research Command Center item in
publish.section_key's items (every other page is sent back unchanged), POSTs
the full result, and optionally reads it back to confirm the page now holds
this run's map and that no other page was lost.

Standard library only. Credentials come from environment variables named in
config.json and are never printed, logged or written to disk.

    python3 publish_to_app_engine.py             # publish
    python3 publish_to_app_engine.py --dry-run   # build and check the item, no network
    python3 publish_to_app_engine.py --preview-merge   # GET + merge + check, but do not POST
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLACEHOLDER = "{{generatedHtmlFile}}"


class PublishError(Exception):
    pass


# --------------------------------------------------------------------------- helpers
def load_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        if default is not None:
            return default
        raise


def map_data(html: str) -> dict:
    m = re.search(r"const DATA=(\{.*?\});\n", html, re.S)
    if not m:
        raise PublishError("The dashboard file has no data in it. Run build_dashboard.py first.")
    return json.loads(m.group(1).replace("<\\/", "</"))


def fill(node, html: str, values: dict, counter: list):
    """Replace the HTML placeholder (whole-string match) and simple {{tokens}} anywhere in strings."""
    if isinstance(node, dict):
        return {k: fill(v, html, values, counter) for k, v in node.items() if not str(k).startswith("_")}
    if isinstance(node, list):
        return [fill(v, html, values, counter) for v in node]
    if isinstance(node, str):
        if node.strip() == PLACEHOLDER:
            counter[0] += 1
            return html
        for key, val in values.items():
            node = node.replace("{{" + key + "}}", val)
        return node
    return node


def check_payload(payload: dict) -> list[str]:
    """App Engine requires usergroups on every section and page; it's not inherited."""
    problems = []

    def walk(items: dict, path: str):
        for key, item in items.items():
            if not isinstance(item, dict) or item.get("delete") is True:
                continue
            if not item.get("usergroups"):
                problems.append(f"'{path}{key}' has no usergroups. App Engine requires them on every section and page.")
            if isinstance(item.get("items"), dict):
                walk(item["items"], f"{path}{key} > ")

    walk(payload, "")
    return problems


def request(method: str, url: str, *, body: dict | None = None, headers: dict | None = None,
            timeout: int = 60, retries: int = 2) -> tuple[int, str]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    hdrs = {"Accept": "application/json", **({"Content-Type": "application/json"} if data else {}), **(headers or {})}
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", "replace")
            if e.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(int(e.headers.get("Retry-After", 0) or 0) or 2 ** (attempt + 1))
                continue
            return e.code, text
        except urllib.error.URLError as e:
            if attempt < retries:
                time.sleep(2 ** (attempt + 1))
                continue
            raise PublishError(f"Couldn't reach {url.split('/v1')[0]}: {e.reason}. Check the network/VPN and api_base_url.")
    raise PublishError("Request failed after retries.")


def explain(status: int, text: str, what: str) -> str:
    snippet = re.sub(r"\s+", " ", text)[:300]
    hints = {
        400: "Bipsync rejected the request body. Check the payload in config.json.",
        401: "The credentials were rejected. Check the client ID and secret environment variables.",
        403: "Access denied. Usually this machine's IP isn't on Bipsync's API allow-list, the API client lacks the "
             "rest_api:write scope, or App Engine isn't enabled for this team. Contact Bipsync support.",
        404: "Endpoint not found. Check api_base_url and endpoint, and that App Engine is enabled.",
        429: "Rate limited by Bipsync. Try again later.",
    }
    return f"{what} failed with HTTP {status}. {hints.get(status, '')} Response: {snippet}"


def resolve_base(cfg: dict) -> str:
    """API base URL from the environment variable named in publish.api_base_url_env, else publish.api_base_url."""
    env_name = str(cfg.get("api_base_url_env", "")).strip()
    base = os.environ.get(env_name, "").strip() if env_name else ""
    if not base:
        base = str(cfg.get("api_base_url", "")).strip()
    if not base.startswith("https://"):
        where = f"the {env_name} environment variable or " if env_name else ""
        raise PublishError(f"The API base URL isn't set to an https:// address. Set {where}publish.api_base_url in config.json.")
    return base.rstrip("/")


def resolve_team(cfg: dict) -> str:
    """Team ID from the environment variable named in publish.team_id_env, else publish.team_id."""
    env_name = str(cfg.get("team_id_env", "")).strip()
    team = os.environ.get(env_name, "").strip() if env_name else ""
    if not team:
        team = str(cfg.get("team_id", "")).strip()
    if not team or team.startswith("SET-"):
        where = f"the {env_name} environment variable or " if env_name else ""
        raise PublishError(f"The team ID isn't set. Set {where}publish.team_id in config.json.")
    return team


def get_token(cfg: dict) -> str:
    cid = os.environ.get(cfg["client_id_env"], "").strip()
    secret = os.environ.get(cfg["client_secret_env"], "").strip()
    missing = [n for n, v in ((cfg["client_id_env"], cid), (cfg["client_secret_env"], secret)) if not v]
    if missing:
        raise PublishError(f"Missing environment variable(s): {', '.join(missing)}. Set them on the machine that runs the task.")
    team = resolve_team(cfg)
    scope = " ".join([*cfg.get("scopes", []), f"team_{team}"])
    status, text = request("POST", resolve_base(cfg) + cfg["token_endpoint"],
                           body={"grant_type": "client_credentials", "client_id": cid,
                                 "client_secret": secret, "scope": scope},
                           timeout=int(cfg.get("timeout_seconds", 60)), retries=1)
    if status != 200:
        raise PublishError(explain(status, text.replace(secret, "***"), "Getting an access token"))
    token = json.loads(text).get("access_token")
    if not token:
        raise PublishError("The token response had no access_token.")
    return token


def get_pages(url: str, auth: dict, timeout: int) -> dict:
    """GET the pages App Engine holds today. Stops (posting nothing) if they can't be read."""
    status, text = request("GET", url, headers=auth, timeout=timeout)
    if status == 404:
        return {}
    if status != 200:
        raise PublishError(explain(status, text, "Reading the current pages from App Engine") + " Nothing was posted, so no pages were changed.")
    try:
        data = json.loads(text)
    except ValueError:
        raise PublishError("The current pages response wasn't JSON. Nothing was posted, so no pages were changed.")
    if not isinstance(data, dict):
        raise PublishError("The current pages response wasn't an object. Nothing was posted, so no pages were changed.")
    return data


def strip_fields(node, names: list):
    """Remove read-only fields the API adds on GET (for example appUrl) before sending the pages back."""
    if isinstance(node, dict):
        for k in list(node):
            if k in names:
                del node[k]
            else:
                strip_fields(node[k], names)
    elif isinstance(node, list):
        for v in node:
            strip_fields(v, names)


def merge_item(existing: dict, cfg: dict, item: dict) -> dict:
    """Return the existing pages with the Research Command Center item added (or replaced) under publish.section_key."""
    merged = copy.deepcopy(existing)
    section_key, item_key = cfg["section_key"], cfg["item_key"]
    section = merged.get(section_key)
    if not isinstance(section, dict):
        section = {k: copy.deepcopy(v) for k, v in cfg.get("section_defaults", {}).items() if not str(k).startswith("_")}
        merged[section_key] = section
    if not isinstance(section.get("items"), dict):
        section["items"] = {}
    section["items"][item_key] = copy.deepcopy(item)
    for old in cfg.get("retire_item_keys", []):  # a renamed page: drop its old key in the same request
        if old != item_key:
            section["items"].pop(old, None)
    if cfg.get("sort_items_alphabetically"):
        sort_items(section["items"], int(cfg.get("order_step", 10)))
    strip_fields(merged, cfg.get("strip_fields", []))
    return merged


def sort_items(items: dict, step: int) -> None:
    """Re-number the pages in a section alphabetically by name (App Engine shows pages by their `order` value), and list them in that order too."""
    ranked = sorted(items.items(), key=lambda kv: (str((kv[1] or {}).get("name") or kv[0]).casefold(), kv[0]))
    for i, (_, page) in enumerate(ranked):
        if isinstance(page, dict):
            page["order"] = i * step
    items.clear()
    items.update(ranked)


def find_html(node, html_marker: str) -> bool:
    if isinstance(node, dict):
        return any(find_html(v, html_marker) for v in node.values())
    if isinstance(node, list):
        return any(find_html(v, html_marker) for v in node)
    return isinstance(node, str) and html_marker in node


# --------------------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=str(HERE / "config.json"))
    ap.add_argument("--map", default=None, help="built HTML to publish (default: publish.source_html in config.json)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--preview-merge", action="store_true", help="GET the current pages and build the merged request, but do not POST it")
    args = ap.parse_args()

    cfg = load_json(Path(args.config)).get("publish")
    if not cfg:
        print("PUBLISH SKIPPED: no 'publish' block in config.json.")
        return 0
    if not cfg.get("enabled", False):
        print("PUBLISH SKIPPED: publish.enabled is false.")
        return 0

    try:
        map_path = HERE / (args.map or cfg.get("source_html", "output/research-command-center.html"))
        if not map_path.exists():
            raise PublishError(f"No map to publish at {map_path}.")
        html = map_path.read_text(encoding="utf-8")
        data = map_data(html)
        funds = len(data["rows"])
        if funds == 0:
            raise PublishError("The dashboard has no notes; not publishing an empty dashboard.")

        values = {"generatedAt": data.get("generatedAt", ""), "generatedLabel": data.get("generatedLabel", "")}
        counter = [0]
        item = fill(cfg["item"], html, values, counter)
        if counter[0] == 0:
            raise PublishError(f'publish.item has no "{PLACEHOLDER}" value, so the map wouldn\'t be sent.')
        digest = hashlib.sha256(html.encode("utf-8")).hexdigest()[:12]
        section_key, item_key = cfg["section_key"], cfg["item_key"]
        timeout = int(cfg.get("timeout_seconds", 60))

        def describe(payload: dict) -> str:
            kb = len(json.dumps(payload).encode("utf-8")) / 1024
            return f"{funds} items, {kb:.0f} KB payload, map {data.get('generatedAt','')} (sha {digest})"

        if args.dry_run:
            problems = check_payload(merge_item({}, cfg, item))
            if problems:
                raise PublishError(" ".join(problems))
            out = HERE / "output" / "app-engine-payload.preview.json"
            stub = fill(cfg["item"], f"<{len(html)} characters of map HTML>", values, [0])
            out.write_text(json.dumps(merge_item({}, cfg, stub), indent=2), encoding="utf-8")
            print(f"PUBLISH DRY RUN OK: {describe(merge_item({}, cfg, item))}. Item preview (without the HTML, and without the pages App Engine already holds) saved to {out.name}.")
            return 0

        token = get_token(cfg)
        auth = {"Authorization": cfg.get("authorization_header", "Bearer {access_token}").replace("{access_token}", token)}
        url = resolve_base(cfg) + cfg["endpoint"]

        # Read what App Engine holds now, add or replace only the Research Command Center item, and send the whole thing back.
        existing = get_pages(url, auth, timeout) if cfg.get("merge_with_existing", True) else {}
        payload = merge_item(existing, cfg, item)
        problems = check_payload(payload)
        if problems:
            raise PublishError(" ".join(problems) + " Nothing was posted, so no pages were changed.")
        kept = [k for k in (existing.get(section_key, {}).get("items", {}) if isinstance(existing.get(section_key), dict) else {}) if k != item_key and k not in cfg.get("retire_item_keys", [])]
        summary = f"{describe(payload)}, {len(kept)} other page(s) kept"

        if args.preview_merge:
            items = [f"{v.get('name', k)} (order {v.get('order')})" for k, v in payload[section_key]["items"].items()]
            print(f"PREVIEW MERGE OK (nothing posted): {summary}. Section '{section_key}' would hold: {'; '.join(items)}.")
            return 0

        status, text = request("POST", url, body=payload, headers=auth, timeout=timeout)
        if not 200 <= status < 300:
            raise PublishError(explain(status, text, "Publishing to App Engine"))

        verified = "not checked"
        if cfg.get("verify_after_publish", True):
            vs, vt = request("GET", url, headers=auth, timeout=timeout)
            if vs == 200:
                got = json.loads(vt)
                sec = got.get(section_key) if isinstance(got.get(section_key), dict) else {}
                items = sec.get("items", {}) if isinstance(sec.get("items"), dict) else {}
                mine = items.get(item_key)
                marker = data.get("generatedAt", "")
                lost = [k for k in kept if k not in items]
                if not (isinstance(mine, dict) and marker and marker in str(mine.get("html", ""))):
                    verified = "NOT confirmed: App Engine returned pages, but the Research Command Center item doesn't hold this run's map"
                elif lost:
                    verified = f"NOT confirmed: the map is there, but these other pages are missing now: {', '.join(lost)}"
                else:
                    verified = f"confirmed ({len(kept)} other page(s) kept)"
            else:
                verified = f"couldn't check (HTTP {vs}; the token may lack rest_api:read)"

        print(f"PUBLISHED: HTTP {status}, {summary}. Read-back: {verified}.")
        return 0 if not verified.startswith("NOT") else 3

    except PublishError as e:
        print(f"PUBLISH FAILED: {e}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
