"""Generate the repo images: assets/ghkb-book.svg (no text, safe on GitHub) and
assets/social-preview.png (1280x640, upload under Settings > Social preview).

    python scripts/make_social.py

The GitHub mark path is Primer Octicons `mark-github` (16x16), MIT licensed.
The PNG is rendered with Playwright's Chromium (`playwright install chromium`).
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets"

MARK = (
    "M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 "
    "0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13"
    "-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66"
    ".07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15"
    "-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 "
    "1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 "
    "1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 "
    "1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z"
)

BG, COVER, SPINE, STONE, PAPER = "#181818", "#CFCAC4", "#A39D94", "#CFCAC4", "#F6F3EE"


def book(x: int, y: int) -> str:
    """A hardcover book 400x500 at (x, y); the GitHub mark is stamped on the cover."""
    w, h, sp = 400, 500, 38
    lines = "".join(
        f'<line x1="{x + 18}" y1="{y + 22 + i * 19}" x2="{x + w + 14}" y2="{y + 22 + i * 19}" '
        f'stroke="#bdb8b0" stroke-width="1"/>'
        for i in range(25)
    )
    scale = 16.5
    mx, my = x + sp + (w - sp) / 2 - 8 * scale, y + h / 2 - 8 * scale - 14
    return f"""
  <ellipse cx="{x + w / 2 + 10}" cy="{y + h + 36}" rx="{w / 2}" ry="14" fill="#000" opacity=".45"/>
  <rect x="{x + 10}" y="{y + 12}" width="{w + 6}" height="{h - 2}" rx="6" fill="{PAPER}"/>
  {lines}
  <path d="M{x + 310} {y + h - 2} h26 v46 l-13 -12 l-13 12 z" fill="{SPINE}"/>
  <rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="{COVER}"/>
  <rect x="{x}" y="{y}" width="{sp}" height="{h}" rx="10" fill="{SPINE}"/>
  <rect x="{x + sp - 2}" y="{y}" width="2" height="{h}" fill="#000" opacity=".35"/>
  <rect x="{x + sp + 22}" y="{y + 22}" width="{w - sp - 44}" height="{h - 44}" rx="4"
        fill="none" stroke="{BG}" stroke-opacity=".45" stroke-width="2"/>
  <path d="{MARK}" fill="{BG}" transform="translate({mx} {my}) scale({scale})"/>
  <rect x="{x + sp + 80}" y="{y + h - 86}" width="{w - sp - 160}" height="4" rx="2"
        fill="{BG}" fill-opacity=".6"/>
"""


def icon_svg() -> str:
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 620" '
        'width="480" height="620" role="img" aria-label="GitHub mark on a book cover">'
        f"{book(30, 30)}</svg>\n"
    )


def banner_svg() -> str:
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 640" width="1280" height="640">
  <rect width="1280" height="640" fill="{BG}"/>
  <g transform="translate(60 0)">{book(30, 50)}</g>
  <g font-family="'Segoe UI','Helvetica Neue',Arial,sans-serif" fill="{STONE}">
    <text x="590" y="318" font-size="132" font-weight="700" letter-spacing="-3">GHKB</text>
    <text x="594" y="380" font-size="30" fill="#a8a39d">A local library of GitHub's trending repositories.</text>
    <text x="594" y="436" font-size="24" fill="#8a8680" letter-spacing="1">search  ·  read  ·  cite</text>
  </g>
</svg>
"""


def render_png(svg: str, path: Path) -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 640})
        page.set_content(f"<body style='margin:0;background:{BG}'>{svg}</body>")
        page.screenshot(path=str(path))
        browser.close()


def main() -> None:
    OUT.mkdir(exist_ok=True)
    (OUT / "ghkb-book.svg").write_text(icon_svg(), encoding="utf-8")
    render_png(banner_svg(), OUT / "social-preview.png")
    print("wrote", OUT / "ghkb-book.svg", "and", OUT / "social-preview.png")


if __name__ == "__main__":
    main()
