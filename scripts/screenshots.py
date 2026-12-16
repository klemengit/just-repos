"""Make the README screenshots from the demo data.

Run from the repository root (needs Chromium to turn Textual's SVG into PNG):

    uv run python scripts/screenshots.py
"""

import asyncio
import re
import subprocess
import tempfile
from pathlib import Path

from just_repos.app import JustRepos

OUT = Path(__file__).resolve().parents[1] / "docs" / "img"


def save(app, name):
    """Write the current screen to docs/img/<name>.png."""
    svg = app.export_screenshot(title="just-repos")
    w, h = (round(float(x)) for x in re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', svg).groups())
    with tempfile.TemporaryDirectory() as tmp:
        page = Path(tmp) / "page.html"
        page.write_text(f"<style>*{{margin:0}} svg{{display:block;width:{w}px;height:{h}px}}</style>{svg}")
        subprocess.run(["chromium", "--headless", "--hide-scrollbars", "--default-background-color=00000000",
                        f"--user-data-dir={tmp}/profile", f"--window-size={w},{h}",
                        f"--screenshot={OUT / name}.png", page.as_uri()], check=True, capture_output=True)


async def main():
    app = JustRepos(demo=True)
    async with app.run_test(size=(106, 16)) as pilot:
        await pilot.pause()
        save(app, "packages")
        await pilot.press("l")
        await pilot.pause()
        save(app, "package")


asyncio.run(main())
