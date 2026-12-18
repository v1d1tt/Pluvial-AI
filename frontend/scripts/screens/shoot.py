"""Screenshot every route at laptop width, with reduced motion on.

The app is built for laptop screens only, so there is no mobile width.

Needs the app running (./demo.sh, or the backend on 127.0.0.1:8811 and
`npm run dev` on localhost:3000) and one saved run (seed_saved_run.py).
Uses only saved data: the saved Brenham run and the Houston board. It never
starts a live run, so it spends no Mireye lookups and calls no model.
The /lookup shot geocodes one Houston address with Nominatim (free).

    pip install playwright && playwright install chromium
    python3 frontend/scripts/screens/shoot.py before      # or: after, round-1
"""

import json
import pathlib
import sys
import urllib.request

from playwright.sync_api import sync_playwright

WEB = "http://localhost:3000"
API = "http://127.0.0.1:8811"
OUT = pathlib.Path(__file__).resolve().parents[3] / "docs/screens" / (sys.argv[1] if len(sys.argv) > 1 else "before")
WIDTHS = {"desktop": (1440, 900)}


def first(path: str, key: str, field: str):
    with urllib.request.urlopen(API + path, timeout=10) as r:
        data = json.load(r)
    items = data if isinstance(data, list) else data[key]
    return items[0][field] if items else None


def main() -> None:
    run_id = first("/runs", "runs", "run_id")
    verdict_id = first("/queue", "cards", "verdict_id")
    routes = {
        "home": "/",
        "address-empty": "/address",
        "address-replay": f"/address?run={run_id}",
        "runs": "/runs",
        "board": "/board",
        "case": f"/case/{verdict_id}",
        "lookup": "/lookup?q=1200 Travis St",
        "not-found": "/case/999999",
    }
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for width_name, (w, h) in WIDTHS.items():
            ctx = browser.new_context(viewport={"width": w, "height": h}, reduced_motion="reduce",
                                      device_scale_factor=1)
            page = ctx.new_page()
            for name, path in routes.items():
                page.goto(WEB + path, wait_until="load")
                page.wait_for_timeout(4000)  # map tiles
                if name == "address-replay":
                    # The replay is paced for reading (about 40 s); shoot the finished run.
                    page.get_by_role("button", name="Play again").wait_for(timeout=120_000)
                    page.wait_for_timeout(1000)
                page.screenshot(path=str(OUT / f"{name}-{width_name}.png"), full_page=True)
                print(f"{name}-{width_name}")
            ctx.close()
        browser.close()


if __name__ == "__main__":
    main()
