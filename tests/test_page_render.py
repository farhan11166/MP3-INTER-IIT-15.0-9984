"""The results page and the form flows, rendered in jsdom from a saved fixture (no browser, no server).

Needs node and the jsdom package. jsdom is looked for in $PAGE_NODE_PATH, then tests/page/node_modules, then any
folder on $NODE_PATH; the test is skipped when it is not there. To install it once:
    npm install --prefix tests/page jsdom
The fixture (tests/page/fixture.json) is the d305 demo run through the API handlers; rebuild it with
    python tests/page/make_fixture.py
after a change to what the handlers return."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "tests" / "page"


def _jsdom_root() -> str | None:
    candidates = [os.environ.get("PAGE_NODE_PATH"), str(PAGE / "node_modules")]
    candidates += os.environ.get("NODE_PATH", "").split(os.pathsep)
    for folder in candidates:
        if folder and (Path(folder) / "jsdom" / "package.json").is_file():
            return folder
    return None


NODE, JSDOM = shutil.which("node"), _jsdom_root()
pytestmark = pytest.mark.skipif(NODE is None or JSDOM is None, reason="needs node and jsdom (npm install --prefix tests/page jsdom)")


def test_results_page_and_form_flows_render():
    env = {**os.environ, "NODE_PATH": JSDOM}
    run = subprocess.run([NODE, str(PAGE / "harness.js"), str(ROOT), str(PAGE / "fixture.json")],
                         capture_output=True, text=True, env=env, timeout=120)
    print(run.stdout)
    assert run.returncode == 0, run.stdout + run.stderr
