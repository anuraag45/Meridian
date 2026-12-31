"""Generate examples/screenshots/demo.gif from the real demo dashboard.

Starts ``meridian serve --demo`` on a free local port, drives headless Chromium
through the hidden-failure story (overview, Inspect contradiction, highlighted
walkthrough.md:6, evidence explorer, evaluation lab) and assembles the frames
into one optimized animated GIF.

Playwright and Pillow are development-only tools (``pip install '.[gif]'``, then
``python -m playwright install chromium``). Run from the repository root:

    python scripts/make_demo_gif.py [--output examples/screenshots/demo.gif]
"""

from __future__ import annotations

import argparse
import io
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from PIL import Image
from playwright.sync_api import Page, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
WIDTH, HEIGHT = 900, 560
HOLD_MS = 1700
COLORS = 128


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_ready(url: str, proc: subprocess.Popen[str]) -> None:
    deadline = time.time() + 30
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError("meridian serve exited early")
        try:
            with urllib.request.urlopen(f"{url}/api/overview", timeout=2) as resp:
                if resp.status == 200:
                    return
        except OSError:
            time.sleep(0.3)
    raise RuntimeError("meridian serve did not become ready")


def capture(page: Page, frames: list[Image.Image]) -> None:
    page.wait_for_timeout(350)
    frames.append(Image.open(io.BytesIO(page.screenshot())).convert("RGB"))


def drive(url: str) -> list[Image.Image]:
    frames: list[Image.Image] = []
    with sync_playwright() as engine:
        browser = engine.chromium.launch(headless=True)
        page = browser.new_page(
            viewport={"width": WIDTH, "height": HEIGHT}, color_scheme="light"
        )
        page.goto(url)
        page.get_by_role("button", name="Inspect contradiction").wait_for()
        capture(page, frames)  # 1 overview

        page.mouse.wheel(0, 360)
        capture(page, frames)  # 2 reviewed conversations table
        page.mouse.wheel(0, -360)

        page.get_by_role("button", name="Inspect contradiction").click()
        page.locator(".code-line.highlighted").first.wait_for()
        page.evaluate("window.scrollTo(0, 0)")
        capture(page, frames)  # 3 workspace with highlighted line
        page.locator(".code-line.highlighted").first.scroll_into_view_if_needed()
        capture(page, frames)  # 4 highlighted walkthrough.md:6

        page.locator('.nav-item[data-view="traceability"]').click()
        capture(page, frames)  # 5 traceability matrix

        page.locator('.nav-item[data-view="evidence"]').click()
        capture(page, frames)  # 6 evidence explorer

        page.locator('.nav-item[data-view="lab"]').click()
        capture(page, frames)  # 7 evaluation lab
        page.mouse.wheel(0, 420)
        capture(page, frames)  # 8 confusion matrix area
        browser.close()
    return frames


def assemble(frames: list[Image.Image], output: Path) -> None:
    quantized = [
        frame.quantize(colors=COLORS, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
        for frame in frames
    ]
    output.parent.mkdir(parents=True, exist_ok=True)
    quantized[0].save(
        output,
        save_all=True,
        append_images=quantized[1:],
        duration=HOLD_MS,
        loop=0,
        optimize=True,
        disposal=1,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, default=ROOT / "examples/screenshots/demo.gif")
    args = parser.parse_args()

    port = free_port()
    url = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(
        [sys.executable, "-m", "meridian.cli", "serve", "--demo", "--port", str(port)],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        wait_ready(url, proc)
        frames = drive(url)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
    assemble(frames, args.output)
    size_kb = args.output.stat().st_size / 1024
    print(f"wrote {args.output} ({len(frames)} frames, {size_kb:.0f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
