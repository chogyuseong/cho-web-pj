"""CSS 주석 빼고 보내기(2026-11-30, perf/strip-css-comments).

운영(엣지·컨테이너)과 화면 테스트는 주석을 뺀 사본 static/min/<이름>.css 를 받고, 저장소의 원본 static/<이름>.css 는 그대로다.
사본은 cloudflare/build-edge-pages.mjs(writeStrippedCss)가 배포 때(테스트는 conftest 가 시작할 때) 만들고, 앱(static_pages.minified_css)과
엣지(build-edge-pages.mjs minifiedCss)는 사본 머리의 원본 해시가 지금 원본과 같을 때만 사본 주소를 쓴다.
CSS 원문을 읽는 다른 테스트는 원본을 읽으므로, 여기서 '사본과 원본이 브라우저에서 같은 규칙이 되는지'를 본다.
이유·줄이는 규칙·끄는 법은 build-edge-pages.mjs 의 'CSS 주석 빼고 보내기' 주석.
"""

import json
import os
import re
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from app import static_pages
from app.config import ROOT
from app.main import app

BUILD = ROOT.parent / "cloudflare" / "build-edge-pages.mjs"
NODE = shutil.which("node")
STATIC = ROOT / "static"
pytestmark = pytest.mark.skipif(
    not (BUILD.is_file() and NODE),
    reason="needs node and cloudflare/ (conftest builds the stripped CSS)",
)
SOURCES = sorted(path.name for path in STATIC.glob("*.css"))
LINK = re.compile(r'<link rel="?stylesheet"? href="?(/static/[^"\s>?]+\.css)(\?v=[0-9a-f]{12})?')


def node_module(code, root=None):
    """build-edge-pages.mjs 를 불러 code 를 돌리고 마지막 console.log(JSON) 를 돌려준다."""
    prelude = f"import * as build from {json.dumps(BUILD.as_uri())};\nconst ROOT = {json.dumps(str(root) if root else None)} ?? undefined;\n"
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", prelude + code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return json.loads(result.stdout)


def strip(texts):
    return node_module(f"console.log(JSON.stringify({json.dumps(texts)}.map(build.stripCss)));")


# 경계 사례: [원본, 기대하는 사본]. 브라우저 비교(아래)에도 함께 넣는다.
EDGE_CASES = [
    ("a{color:red}/* x */b{color:blue}", "a{color:red}b{color:blue}\n"),
    (".a /* 설명 */ .b{color:red}", ".a .b{color:red}\n"),
    # 주석을 지우면 붙어 다른 토큰이 되는 곳: 빈 주석을 남긴다(.a.b 는 같은 토큰이지만 일부러 단순하게 — 운영 CSS 에는 없다).
    ("a/*x*/b{color:red}", "a/**/b{color:red}\n"),
    (".a/*x*/.b{color:red}", ".a/**/.b{color:red}\n"),
    ("a{margin:1/**/px}", "a{margin:1/**/px}\n"),
    # 뒤가 '(' 이면 이름과 붙어 함수가 되므로 남긴다. 앞이 '(' 나 ':' 처럼 혼자 토큰인 글자면 지운다.
    ("a{width:calc/**/(1px)}", "a{width:calc/**/(1px)}\n"),
    ("a{width:calc(/* c */1px + 2px)}", "a{width:calc(1px + 2px)}\n"),
    ("a{color:/* c */red}", "a{color:red}\n"),
    # 문자열 안의 '/*' 는 주석이 아니다(이스케이프한 따옴표 포함).
    ('a::after{content:"/* not a comment */"}', 'a::after{content:"/* not a comment */"}\n'),
    (
        "a::after{content:'it\\'s /* still */ text'}",
        "a::after{content:'it\\'s /* still */ text'}\n",
    ),
    ('a::after{content:"\\"/*"}/* real */', 'a::after{content:"\\"/*"}\n'),
    # 따옴표 없는 url(…) 안은 그대로(공백·'/*' 포함). url( 뒤에 따옴표가 오면 함수라 따옴표 안만 그대로다.
    ("a{background:url(/static/x/*y*/.png)}", "a{background:url(/static/x/*y*/.png)}\n"),
    ('a{background:url(  "/*q*/.png"  )}', 'a{background:url( "/*q*/.png" )}\n'),
    ("a{background:URL(/a.png)}/* c */", "a{background:URL(/a.png)}\n"),
    # 16진 이스케이프 뒤 공백 한 칸은 이스케이프의 일부 — 줄이지 않는다.
    (".\\31 0{color:red}", ".\\31 0{color:red}\n"),
    (".\\31  a{color:red}", ".\\31  a{color:red}\n"),
    (".a\\/*b{color:red}", ".a\\/*b{color:red}\n"),
    # @supports·@media 안의 주석과 공백, CRLF, 줄 앞 들여쓰기.
    (
        "@supports (display:grid) and (not (display:inline-grid)) {\r\n  /* 설명 */\r\n  a { color: red; }\r\n}\r\n",
        "@supports (display:grid) and (not (display:inline-grid)) {\na { color: red; }\n}\n",
    ),
    (
        "@media screen and (max-width: 600px) { /* c */ a { margin: 0  auto } }",
        "@media screen and (max-width: 600px) { a { margin: 0 auto } }\n",
    ),
    # 사용자 정의 속성 값은 글자 그대로(브라우저가 값 원문을 공백 덩어리·주석까지 간직한다 — 처음엔 줄였다가 이 비교에서 걸림).
    ("a{--x:  1px   2px;--y: a /* c */ b}", "a{--x:  1px   2px;--y: a /* c */ b}\n"),
    (
        ":root {\n  --shadow: 0 1px 2px red,\n    0 2px 4px blue; /* c */\n  color: red;\n}",
        ":root {\n--shadow: 0 1px 2px red,\n    0 2px 4px blue;\ncolor: red;\n}\n",
    ),
    ('a{--s: "x;y" ; color:red}', 'a{--s: "x;y" ; color:red}\n'),
    ("a{--f: calc( 1px  +  2px );--g:{ a ; b }}", "a{--f: calc( 1px  +  2px );--g:{ a ; b }}\n"),
    ("@supports (--z:  1) { a { color: red } }", "@supports (--z:  1) { a { color: red } }\n"),
    ("/* 머리 */\n\n:root{--a:1}\n/* 끝나지 않은 주석", ":root{--a:1}\n"),
    ("a{b:c}/*/ 슬래시로 시작 */d{e:f}", "a{b:c}d{e:f}\n"),
]


def test_strip_css_edge_cases():
    got = strip([source for source, _ in EDGE_CASES])
    assert got == [expected for _, expected in EDGE_CASES]


# 브라우저가 읽은 규칙 목록(cssText). @media·@supports 같은 묶음 규칙의 cssText 는 안의 규칙까지 담는다.
RULES = """(texts) => texts.map(text => {
  const sheet = new CSSStyleSheet();
  sheet.replaceSync(text);
  return [...sheet.cssRules].map(rule => rule.cssText);
})"""


@pytest.fixture(scope="module")
def browser():
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as pw:
        launched = pw.chromium.launch(
            channel=os.getenv("DATEMATE_BROWSER_CHANNEL", "msedge"), headless=True
        )
        try:
            yield launched
        finally:
            launched.close()


def browser_rules(browser, texts):
    page = browser.new_page()
    try:
        return page.evaluate(RULES, texts)
    finally:
        page.close()


def test_stripped_copies_have_the_same_rules_as_the_sources_in_the_browser(browser):
    """운영이 보내는 사본(디스크의 static/min/*.css)과 원본을 브라우저가 읽은 규칙이 글자까지 같다 — 결과 화면 계산값이 같다."""
    assert len(SOURCES) >= 10
    originals, copies = [], []
    for name in SOURCES:
        original = (STATIC / name).read_bytes().decode("utf-8").removeprefix("\ufeff")
        copy = (STATIC / "min" / name).read_bytes().decode("utf-8")
        header = static_pages.css_header(name)
        assert copy.startswith(header), name  # 지금 원본으로 만든 사본
        body = copy[len(header) :]
        assert len(body) < len(original), name
        # 남은 주석이 없다(머리 말고는). 문자열·url 안의 '/*' 는 운영 CSS 에 없다.
        assert "/*" not in body and "*/" not in body, name
        originals.append(original)
        copies.append(copy)
    got_originals = browser_rules(browser, originals)
    got_copies = browser_rules(browser, copies)
    # 사본은 글꼴 url 에 내용 해시(?v=)가 붙는다(2026-12-07, build-edge-pages.mjs versionFonts) — 그것만 빼면 같다.
    font_version = re.compile(r"(\.woff2)\?v=[0-9a-f]{12}")
    versioned = 0
    for name, a, b in zip(SOURCES, got_originals, got_copies):
        assert len(a) > 0, name
        versioned += sum(len(font_version.findall(rule)) for rule in b)
        assert a == [font_version.sub(r"\1", rule) for rule in b], name
    assert versioned == 8


def test_edge_cases_keep_the_same_rules_in_the_browser(browser):
    sources = [source for source, _ in EDGE_CASES]
    got = browser_rules(browser, sources), browser_rules(browser, strip(sources))
    for source, a, b in zip(sources, *got):
        assert a == b, source


def test_pages_link_the_stripped_copies():
    """첫 화면·공유 화면·피드백 화면의 CSS 는 모두 사본 주소(?v= = 사본 해시)이고, 사본은 CSS 로 오며 1년 캐시를 받는다."""
    with TestClient(app) as client:
        for route, page in (
            ("/", "index.html"),
            ("/shared", "shared.html"),
            ("/feedback", "feedback.html"),
        ):
            source_links = [m[0] for m in LINK.findall((STATIC / page).read_text(encoding="utf-8"))]
            served = client.get(route).text
            links = LINK.findall(served)
            assert source_links and [url for url, _ in links] == [
                url.replace("/static/", "/static/min/") for url in source_links
            ], route
            for url, version in links:
                assert version == "?v=" + static_pages.file_version(url), url
                response = client.get(url + version)
                assert response.status_code == 200 and response.headers["content-type"].startswith(
                    "text/css"
                ), url


def test_app_and_edge_build_the_same_pages_with_stripped_css():
    pages = node_module("console.log(JSON.stringify(build.buildEdgePages()));")
    for route, name in (("/", "index.html"), ("/shared", "shared.html"), ("404", "not-found.html")):
        assert static_pages.versioned_page(name) == pages[route], route
    # not-found.html 은 CSS 파일 없이 안에 적은 style 뿐이다.
    assert "/static/min/" in pages["/"] and "/static/min/" in pages["/shared"]


def test_same_header_on_both_sides():
    source = BUILD.read_text(encoding="utf-8")
    assert f"CSS_HEADER_FIRST_LINE = {json.dumps(static_pages.CSS_HEADER_FIRST_LINE)};" in source
    assert f'CSS_DIR = "{static_pages.CSS_DIR}";' in source
    header = node_module('console.log(JSON.stringify(build.cssHeader("tokens.css")));')
    assert header == static_pages.css_header("tokens.css")


def test_stale_or_missing_copy_falls_back_to_the_source(tmp_path, monkeypatch):
    """개발 중 원본 CSS 를 고치면(사본이 오래되면) 두 쪽 모두 원본 주소를 쓴다 — 예전 CSS 를 보내지 않는다."""
    static = tmp_path / "static"
    (static / "vendor").mkdir(parents=True)
    (static / "a.css").write_text("/* 설명 */\na { color: red }\n", encoding="utf-8")
    (static / "vendor" / "b.css").write_text("/* 남김 */ b { color: blue }\n", encoding="utf-8")
    (static / "index.html").write_text(
        '<!doctype html><title>t</title><link rel="stylesheet" href="/static/a.css">'
        "<link rel=stylesheet href=/static/vendor/b.css>\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(static_pages, "ROOT", tmp_path)

    def both():
        edge = node_module(
            'console.log(JSON.stringify(build.versionedPage("index.html", ROOT)));', tmp_path
        )
        app_page = static_pages.versioned_page("index.html")
        assert app_page == edge
        return app_page

    assert '"/static/a.css?v=' in both()  # 사본 없음
    assert node_module("console.log(JSON.stringify(build.writeStrippedCss(ROOT)));", tmp_path) == [
        "min/a.css"
    ]
    copy = (static / "min" / "a.css").read_text(encoding="utf-8")
    assert copy == static_pages.css_header("a.css") + "a { color: red }\n"
    page = both()
    assert '"/static/min/a.css?v=' in page and "/static/a.css" not in page
    assert "href=/static/vendor/b.css?v=" in page  # static 바로 아래 파일만 사본을 만든다
    (static / "a.css").write_text(
        "a { color: green }\n", encoding="utf-8"
    )  # 원본이 바뀜 → 사본이 오래됨
    page = both()
    assert '"/static/a.css?v=' in page and "/static/min/" not in page
    (static / "min" / "a.css").unlink()
    assert '"/static/a.css?v=' in both()


def test_stripped_copies_are_not_committed():
    ignored = subprocess.run(
        ["git", "check-ignore", "-q", str(STATIC / "min" / "redesign.css")], cwd=ROOT.parent
    )
    if ignored.returncode == 128:
        pytest.skip("not a git checkout")
    assert ignored.returncode == 0
