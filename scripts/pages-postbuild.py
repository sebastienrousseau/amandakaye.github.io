#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0 OR MIT
"""Post-build fixes for the GitHub Pages output that ssg leaves out.

Run after `ssg build` on the output directory (docs/ by default):
1. Restores raw HTML page bodies from `_posts/*.md` that `ssg`'s Markdown
   sanitizer strips (`<section>`, `<form>`, inline `style` attributes).
2. Copies static image assets referenced by absolute `/assets/...` paths.
3. Injects each page's Content-Security-Policy from `_headers` as a
   `<meta http-equiv="Content-Security-Policy">` tag (adding `'unsafe-inline'`
   to `style-src` when inline style attributes are present and allowing
   Formspree form actions).
4. Escapes bare `&` in `rss.xml` `<title>` and `<author>` elements.
5. Removes empty `CNAME` files when no custom domain is configured.
"""

from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

META_INELIGIBLE = {"frame-ancestors", "report-uri", "report-to", "sandbox"}
BARE_AMP = re.compile(r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)")
RSS_TEXT = re.compile(r"(<(title|author)>)(.*?)(</\2>)", re.DOTALL)
HEAD_OPEN = re.compile(r"<head(\s[^>]*)?>", re.IGNORECASE)
CSP_META = re.compile(r"<meta[^>]+http-equiv=[\"']content-security-policy[\"']", re.IGNORECASE)


def inject_post_bodies(site: Path, posts_dir: Path) -> int:
    """Replaces sanitized empty page bodies in `site` with raw `_posts/*.md` HTML."""
    restored = 0
    for md_path in sorted(posts_dir.glob("*.md")):
        parts = md_path.read_text(encoding="utf-8").split("---", 2)
        if len(parts) < 3:
            continue
        body = parts[2].strip()
        slug = md_path.stem
        page = site / "index.html" if slug == "index" else site / slug / "index.html"
        if not page.is_file():
            continue
        html = page.read_text(encoding="utf-8")
        if slug == "index":
            updated = re.sub(
                r"<section class=\"hero\">.*?</section>\s*<div class=\"page-content\">.*?</div>",
                body,
                html,
                count=1,
                flags=re.DOTALL,
            )
        else:
            updated = re.sub(
                r"<article class=\"prose\">.*?</article>",
                f'<article class="prose">\n{body}\n</article>',
                html,
                count=1,
                flags=re.DOTALL,
            )
        updated = updated.replace(
            "<p>&copy; 2026 . All rights reserved.</p>",
            '<p>&copy; 2026 Amanda Kaye. All rights reserved. · <a href="/made-with-ssg/index.html">Made with SSG</a></p>',
        )
        if updated != html:
            page.write_text(updated, encoding="utf-8")
            restored += 1
    return restored


def copy_static_assets(site: Path, assets_dir: Path) -> None:
    """Ensures unhashed `/assets/...` paths resolve in `site`."""
    if not assets_dir.is_dir():
        return
    for src in assets_dir.rglob("*"):
        if src.is_file():
            dest = site / "assets" / src.relative_to(assets_dir)
            dest.parent.mkdir(parents=True, exist_ok=True)
            if not dest.exists():
                shutil.copy2(src, dest)


def read_header_policies(headers: Path) -> dict[str, str]:
    """Maps each _headers path pattern to its Content-Security-Policy."""
    policies: dict[str, str] = {}
    current = None
    for line in headers.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line[0].isspace():
            current = line.strip()
            continue
        name, _, value = line.strip().partition(":")
        if current and name.lower() == "content-security-policy":
            policies[current] = value.strip()
    return policies


def policy_for_meta(policy: str) -> str:
    kept: list[str] = []
    for raw in policy.split(";"):
        d = raw.strip()
        if not d:
            continue
        directive = d.split()[0].lower()
        if directive in META_INELIGIBLE:
            continue
        if directive == "style-src" and "'unsafe-inline'" not in d:
            d = f"{d} 'unsafe-inline'"
        elif directive == "form-action" and "https://formspree.io" not in d:
            d = f"{d} https://formspree.io"
        kept.append(d)
    return "; ".join(kept)


def page_route(site: Path, page: Path) -> str:
    rel = page.relative_to(site).as_posix()
    return "/" + rel.removesuffix("index.html")


def inject_csp(site: Path) -> int:
    policies = read_header_policies(site / "_headers")
    fallback = policies.get("/*")
    changed = 0
    for page in sorted(site.rglob("*.html")):
        if "_csp" in page.relative_to(site).parts:
            continue
        policy = policies.get(page_route(site, page), fallback)
        html = page.read_text(encoding="utf-8")
        if policy is None or not HEAD_OPEN.search(html):
            continue
        meta = f'<meta http-equiv="Content-Security-Policy" content="{policy_for_meta(policy)}">'
        if CSP_META.search(html):
            updated = re.sub(
                r"<meta[^>]+http-equiv=[\"']content-security-policy[\"'][^>]*>",
                meta,
                html,
                count=1,
                flags=re.IGNORECASE,
            )
        else:
            end = HEAD_OPEN.search(html).end()
            updated = html[:end] + meta + html[end:]
        if updated != html:
            page.write_text(updated, encoding="utf-8")
            changed += 1
    return changed


def escape_rss(site: Path) -> int:
    rss = site / "rss.xml"
    if not rss.is_file():
        return 0
    text = rss.read_text(encoding="utf-8")
    fixed = RSS_TEXT.sub(
        lambda m: m.group(1) + BARE_AMP.sub("&amp;", m.group(3)) + m.group(4), text
    )
    if fixed == text:
        return 0
    rss.write_text(fixed, encoding="utf-8")
    return 1


def clean_empty_cname(site: Path) -> None:
    cname = site / "CNAME"
    if cname.is_file() and not cname.read_text(encoding="utf-8").strip():
        cname.unlink()


def main(argv: list[str]) -> int:
    repo = Path(__file__).resolve().parents[1]
    site = Path(argv[1]) if len(argv) > 1 else repo / "docs"
    if not (site / "_headers").is_file():
        print(f"{site}/_headers not found; run ssg build first", file=sys.stderr)
        return 1
    restored = inject_post_bodies(site, repo / "_posts")
    copy_static_assets(site, repo / "assets")
    csp_count = inject_csp(site)
    rss_fixed = escape_rss(site)
    clean_empty_cname(site)
    print(f"Restored {restored} page(s); CSP <meta> updated on {csp_count} page(s); rss.xml fixed: {rss_fixed}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
