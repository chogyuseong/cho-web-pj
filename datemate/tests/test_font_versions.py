"""글꼴 주소에도 내용 해시(?v=)를 붙여 1년 캐시(2026-12-07, perf/font-immutable).

전에는 CSS 안의 글꼴 url(…)·첫 화면 preload 에 ?v= 가 없어 max-age=0 — 다시 방문할 때마다 글꼴 4~8개를 서버에 다시 물었다(304).
- CSS 사본(static/min/*.css, cloudflare/build-edge-pages.mjs writeStrippedCss)의 글꼴 url 에 그 글꼴 파일의 해시를 붙인다.
- 페이지의 preload 도 같은 주소(서버 versioned_page·엣지 versionedPage) — 다르면 같은 글꼴을 두 번 받는다.
- 엣지의 버전 목록(edge.mjs assetVersions)은 페이지 주소만 읽으므로, 사본 안 글꼴 주소를 페이지 목록의 'static-versions' 항목에 적는다.
"""
import json
import re
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from app import static_pages
from app.config import ROOT
from app.main import app

BUILD = ROOT.parent / "cloudflare" / "build-edge-pages.mjs"
EDGE = ROOT.parent / "cloudflare" / "edge.mjs"
NODE = shutil.which("node")
FONT_URL = re.compile(r"url\((/static/fonts/[^)?]+\.woff2)(\?v=[0-9a-f]{12})?\)")
PRELOAD = re.compile(r'<link rel="preload" href="(/static/fonts/[^"]+)" as="font"')

pytestmark = pytest.mark.skipif(not NODE, reason="node 없음")


def node(code):
    prelude = (
        f"import * as build from {json.dumps(BUILD.as_uri())};\n"
        f"import * as edge from {json.dumps(EDGE.as_uri())};\n"
    )
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", prelude + code],
        capture_output=True, text=True, encoding="utf-8", check=True,
    )
    return json.loads(result.stdout)


@pytest.fixture(scope="module")
def built():
    node("build.writeStrippedCss(); console.log('null');")


def test_stripped_css_names_each_font_with_its_hash(built):
    line = (ROOT / "static" / "min" / "line.css").read_text(encoding="utf-8")
    fonts = FONT_URL.findall(line)
    assert len(fonts) == 8, fonts
    for url, version in fonts:
        assert version == "?v=" + static_pages.file_version(url), url


def test_preload_is_the_same_url_as_the_css(built):
    line = (ROOT / "static" / "min" / "line.css").read_text(encoding="utf-8")
    with TestClient(app) as client:
        for route in ("/", "/shared"):
            preloads = PRELOAD.findall(client.get(route).text)
            assert preloads, route
            for href in preloads:
                assert "?v=" in href and f"url({href})" in line, (route, href)
                response = client.get(href)
                assert response.status_code == 200
                assert response.headers["cache-control"] == "public, max-age=31536000, immutable"


def test_edge_marks_every_versioned_font_immutable(built):
    versions = node(
        "const pages = build.buildEdgePages();"
        "console.log(JSON.stringify([...edge.assetVersions(pages)].filter(([u]) => u.includes('/fonts/'))));"
    )
    fonts = dict(versions)
    assert len(fonts) == 8, fonts
    for url, version in fonts.items():
        assert version == static_pages.file_version(url), url
    # 'static-versions' 는 경로가 아니다(첫 화면·공유·404 만 페이지).
    pages = node("console.log(JSON.stringify(Object.keys(build.buildEdgePages())));")
    assert "static-versions" in pages
