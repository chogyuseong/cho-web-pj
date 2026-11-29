"""결과 화면 CSS 나중 받기(2026-11-29, 브랜치 perf/later-result-css).

results.css·place-photos.css·plan-map.css·popups.css(결과 화면·지도·사진·팝업 부품)는 index.html 의 <template id="later-styles"> 안에 있어
브라우저가 첫 화면에서 받지 않는다. static/later-scripts.js 가 나중 묶음(bundles/index-2.js)과 함께 원래 자리(template 앞)에 붙이고,
DatemateLater.ready() 는 네 파일까지 다 붙은 뒤에 끝난다. 네 파일의 규칙 가운데 첫 화면에 나올 수 있는 것은 first-screen.css(바로 받음)에
글자 그대로 복사해 두었다 — 네 파일은 그대로라, 붙은 뒤의 결과 화면 계산값은 예전과 같다(복사한 규칙은 원본보다 앞이라 이기지 못한다).

여기서 보는 것
  1. 구조: template 안에는 네 link 뿐, 자리는 first-screen.css 뒤·server-wake.css 앞(그래서 우선순위 순서는 예전과 같다 —
     tests/test_css_structure.py 의 화면별 CSS 순서 목록이 template 안 link 까지 읽는다). first-screen.css 의 모든 규칙이 네 파일에
     같은 @media 안·같은 순서로 글자 그대로 있다(원본만 고치고 복사한 것을 잊으면 실패).
  2. 첫 화면이 네 파일에 기대지 않는다: 나중 묶음 JS 와 네 파일을 붙잡아 둔 첫 화면(느린 회선에서 준비 전 화면)에서 네 파일만 놓아주어
     붙었을 때, 결과 화면(.results-area)·장소 창(#dialog) 밖의 모든 요소(숨은 요소·::before/::after 포함)의 계산값이 그대로다 —
     처음 화면, 접힌 상자를 모두 연 화면, 둘러보기를 연 화면, 320·402·1440px. 다르면 네 파일이 늦게 붙는 순간 첫 화면이 바뀌거나(밀림)
     그 전까지 스타일 없이 보이는 요소가 있다는 뜻 → 그 규칙을 first-screen.css 에 복사한다.
  3. 결과 화면은 네 파일이 붙은 뒤에만 열린다(스타일 없는 순간 없음): 네 파일을 붙잡아 두면 나중 묶음 JS 가 실행됐어도 준비가 끝나지 않고,
     추천 제출·저장된 코스 링크·#date-plan 이 기다렸다가, 놓아준 뒤 결과 화면이 보이는 첫 순간에 네 파일이 모두 적용돼 있다.
  4. 받기 실패: 한 파일을 끊으면 추천 작업을 만들지 않고 안내하며, 다시 누르면 그 파일만 다시 받아 원래 순서 자리에 붙인다.
측정은 tests/js_split_measure.py(수동), 기록은 배포-이어가기.txt 의 perf/later-result-css 항목.
"""

import re
from urllib.parse import urlsplit

import pytest

from app.config import ROOT
from test_js_split import (  # noqa: F401 (served 는 고정물)
    BUNDLE_BUILT,
    DEMO,
    FIRST_SCREEN,
    LOAD_FAILED,
    Later,
    served,
    wait_toast,
)

STATIC = ROOT / "static"
LATER_CSS = ["results.css", "place-photos.css", "plan-map.css", "popups.css"]
CSS_NAME = re.compile(r"/static/((?:results|place-photos|plan-map|popups)\.css)(?:\?|$)")
ORDER = [
    "style.css",
    "tokens.css",
    "location-picker.css",
    "shell.css",
    "readability.css",
    "line.css",
    "home.css",
    "first-screen.css",
    *LATER_CSS,
    "server-wake.css",
    "redesign.css",
]
OPEN = []  # 붙잡을 수 있는 요청 처리기(Styles·Later) — 고정물이 끝날 때 모두 놓아준다
SHEETS = "()=>[...document.styleSheets].map(s=>new URL(s.href).pathname.split('/').pop())"


# ── 1. 구조 ─────────────────────────────────────────────────────────────────────────────────────


def test_result_styles_sit_inert_in_a_template_at_their_old_place():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    box = re.search(r'<template id="later-styles">(.*?)</template>', html, re.S)
    assert box, "template#later-styles 가 없음"
    links = re.findall(r'<link rel="stylesheet" href="/static/([\w.-]+\.css)">', box.group(1))
    assert links == LATER_CSS
    # template 안에는 link 넷과 공백뿐(다른 태그가 끼면 로더가 모른다).
    assert (
        re.sub(r'<link rel="stylesheet" href="/static/[\w.-]+\.css">', "", box.group(1)).strip()
        == ""
    )
    # 바로 앞은 첫 화면 몫(first-screen.css), 바로 뒤는 server-wake.css — 우선순위 순서가 예전 link 넷의 자리와 같다.
    before, after = html[: box.start()], html[box.end() :]
    assert before.rstrip().endswith('<link rel="stylesheet" href="/static/first-screen.css">')
    assert after.lstrip().startswith(
        "<link rel=stylesheet href=/static/server-wake.css>"
    ) or after.lstrip().startswith('<link rel="stylesheet" href="/static/server-wake.css">')
    for name in LATER_CSS:
        assert html.count(f"/static/{name}") == 1, name  # template 밖에는 없다
    assert "later-styles" in (STATIC / "later-scripts.js").read_text(encoding="utf-8")


def css_rules(text, context=""):
    """(@media·@supports 머리, 규칙 머리, 본문) — 주석을 빼고 공백을 하나로. @keyframes·@font-face 는 머리에 '@' 가 남는다."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    flat = lambda value: " ".join(value.split())  # noqa: E731
    index = 0
    while True:
        start = text.find("{", index)
        if start < 0:
            return
        depth, end = 1, start + 1
        while depth:
            depth += {"{": 1, "}": -1}.get(text[end], 0)
            end += 1
        head = flat(text[index:start])
        if head.startswith(("@media", "@supports")):
            yield from css_rules(text[start + 1 : end - 1], context + head)
        else:
            yield context, head, flat(text[start + 1 : end - 1])
        index = end


def test_first_screen_css_is_a_verbatim_copy_in_source_order():
    """복사한 규칙이 원본과 다르면(원본만 고침) 준비 전·후 모양이 달라진다. 각 파일에서 복사한 규칙은 원본 순서 그대로 원본의 부분열이다."""
    copied = (STATIC / "first-screen.css").read_text(encoding="utf-8")
    sections = re.split(r"/\* ── ([\w.-]+\.css) 에서 복사 ── \*/", copied)
    assert sections[1::2] == LATER_CSS, (
        "파일별 구역 머리(/* ── <파일> 에서 복사 ── */)가 네 파일 순서와 다름"
    )
    total = 0
    for name, part in zip(sections[1::2], sections[2::2]):
        source = list(css_rules((STATIC / name).read_text(encoding="utf-8")))
        position = 0
        for rule in css_rules(part):
            try:
                position = source.index(rule, position) + 1
            except ValueError:
                raise AssertionError(
                    f"{name} 에 같은 규칙이 (그 순서로) 없음 — 원본을 고쳤으면 first-screen.css 도: {rule}"
                ) from None
            total += 1
    assert total >= 100  # 지금 110개(빈 파일이 되어 아무것도 보지 않는 일이 없게)


# ── 브라우저 도구 ──────────────────────────────────────────────────────────────────────────────


class Styles:
    """네 파일 요청을 그대로 보내거나(pass) 붙잡거나(hold) 끊거나(abort) 빈 파일로(empty). only 가 있으면 그 파일만."""

    def __init__(self, page, mode="pass", only=None):
        self.mode, self.only, self.held, self.requests = mode, only, [], []

        def handle(route):
            name = CSS_NAME.search(route.request.url).group(1)
            self.requests.append(name)
            mode = self.mode if self.only is None or name in self.only else "pass"
            if mode == "hold":
                self.held.append(route)
            elif mode == "abort":
                route.abort()
            elif mode == "empty":
                route.fulfill(body="/* empty */", content_type="text/css")
            else:
                route.continue_()

        page.route(CSS_NAME, handle)
        OPEN.append(self)

    def release(self):
        self.mode = "pass"
        held, self.held = self.held, []
        for route in held:
            route.continue_()


# 결과 화면(.results-area)이 처음 보이는 순간에 네 파일이 적용돼 있었는지 적는다(hidden 속성이 빠지는 그 변경 안에서 본다).
WATCH_RESULTS = """(()=>{window.__resultsShown=null;
  const look=()=>{const area=document.querySelector('.results-area');
    if(!area||area.hidden||window.__resultsShown)return;
    const names=[...document.styleSheets].map(s=>{try{return s.cssRules.length>0&&s.ownerNode.media!=='print'?new URL(s.href).pathname.split('/').pop():null}catch{return null}});
    window.__resultsShown={names,ready:typeof DatemateLater!=='undefined'&&DatemateLater.loaded};};
  new MutationObserver(look).observe(document,{subtree:true,attributes:true,attributeFilter:['hidden'],childList:true});})();"""


def open_page(
    context, base, path="/", mode="pass", only=None, wait="domcontentloaded", width=1280, js="pass"
):
    """(page, styles, seen). mode·only 는 네 CSS, js 는 나중 묶음(index-2.js)을 어떻게 받을지(test_js_split.Later 의 hold 등)."""
    page = context.new_page()
    page.set_viewport_size({"width": width, "height": 900})
    seen = {"errors": [], "posts": []}
    page.on("pageerror", lambda error: seen["errors"].append(str(error)))
    page.on(
        "request",
        lambda req: req.method == "POST"
        and urlsplit(req.url).path == "/api/plan-jobs"
        and seen["posts"].append(req.url),
    )
    page.add_init_script(
        "window.__csp=[];document.addEventListener('securitypolicyviolation',e=>window.__csp.push(e.violatedDirective+' '+e.blockedURI));"
    )
    page.add_init_script(WATCH_RESULTS)
    styles = Styles(page, mode, only)
    if js != "pass":
        seen["later"] = Later(page, ["index-2.js"], js)
        OPEN.append(seen["later"])
    page.goto(base + path, wait_until=wait)
    page.wait_for_function(FIRST_SCREEN)
    return page, styles, seen


@pytest.fixture
def context(served):  # noqa: F811 (고정물 이름)
    if not BUNDLE_BUILT:
        pytest.skip("needs node and cloudflare/ (conftest builds the bundles)")
    browser, base = served
    current = browser.new_context()
    current.base = base
    yield current
    while OPEN:  # 실패한 테스트가 붙잡아 둔 요청을 남기지 않게(남기면 탭 닫기가 오래 걸린다)
        OPEN.pop().release()
    for page in current.pages:
        assert page.evaluate("window.__csp") == []
    current.close()


def submit_demo(page):
    page.evaluate(DEMO)
    page.locator("#submit-plan").click()


def wait_results(page):
    page.wait_for_function(
        "()=>selected?.id&&!document.querySelector('#submit-plan').disabled", timeout=45000
    )


# ── 2. 첫 화면은 네 파일에 기대지 않는다 ─────────────────────────────────────────────────────────

# 결과 화면·장소 창은 준비 뒤에만 보이므로 뺀다. 알림(#toast)은 시간이 지나며 스스로 바뀌어(나타남·사라짐) 뺀다 — 네 파일에 그 규칙은 없다.
LATE_PARTS = ".results-area, #dialog, #toast"
COMPUTED = """(late)=>{const out={};
  const path=el=>{const p=[];while(el&&el!==document.documentElement){const par=el.parentElement;
    p.unshift(el.tagName.toLowerCase()+(el.id?'#'+el.id:'')+':'+(par?[...par.children].indexOf(el):0));el=par;}return p.join('>');};
  for(const el of document.querySelectorAll('body, body *')){
    if(el.closest(late))continue;
    const row={};
    for(const pseudo of [null,'::before','::after']){const cs=getComputedStyle(el,pseudo);
      if(pseudo&&(cs.content==='none'||cs.content==='normal'))continue;
      for(const key of cs)row[(pseudo||'')+key]=cs.getPropertyValue(key);}
    out[path(el)]=row;}
  return out;}"""


SHEETS_APPLIED = """(names)=>names.every(n=>[...document.styleSheets].some(s=>{try{return s.href.includes('/'+n)&&s.cssRules.length>0&&s.ownerNode.media!=='print'}catch{return false}}))"""


@pytest.mark.parametrize("width", [320, 402, 1440])
def test_result_styles_change_nothing_the_first_screen_shows(context, width):
    """나중 묶음 JS 와 네 파일을 붙잡아 둔 첫 화면(= 느린 회선에서 준비 전에 사용자가 보는 화면)에서, 네 파일만 놓아주어 붙었을 때
    결과 화면·장소 창 밖의 모든 요소 계산값이 그대로다. JS 는 계속 붙잡아 두므로 바뀐 것은 네 파일 때문뿐이다."""
    for scene in ("first", "details", "explore"):
        page, styles, seen = open_page(context, context.base, mode="hold", width=width, js="hold")
        try:
            page.wait_for_function("()=>DatemateLater.state==='loading'")
            assert page.evaluate("()=>typeof renderResults") == "undefined"
            if scene == "details":
                page.evaluate("()=>document.querySelectorAll('details').forEach(d=>d.open=true)")
            elif scene == "explore":
                page.locator("#nav-explore").click()
                assert page.locator("#explore-section").is_visible()
            page.wait_for_timeout(300)
            before = page.evaluate(COMPUTED, LATE_PARTS)
            assert sorted(styles.requests) == sorted(LATER_CSS)
            assert not page.evaluate(SHEETS_APPLIED, ["results.css"])
            styles.release()
            page.wait_for_function(SHEETS_APPLIED, arg=LATER_CSS)
            page.wait_for_timeout(300)
            after = page.evaluate(COMPUTED, LATE_PARTS)
            assert page.evaluate("()=>typeof renderResults") == "undefined"  # JS 는 아직
            assert before.keys() == after.keys(), scene
            diff = {
                path: {
                    key: (value, after[path].get(key))
                    for key, value in row.items()
                    if after[path].get(key) != value
                }
                for path, row in before.items()
            }
            diff = {path: dict(list(row.items())[:4]) for path, row in diff.items() if row}
            assert not diff, (
                f"{scene} {width}px: 결과 CSS 가 붙자 첫 화면 요소가 바뀜(그 규칙을 first-screen.css 에 복사할 것) {list(diff.items())[:5]}"
            )
            assert not seen["errors"]
        finally:
            # 붙잡은 요청을 남긴 채 닫으면 탭 닫기가 오래 걸린다(test_js_split 기록).
            styles.release()
            seen["later"].release()
        page.wait_for_function("()=>DatemateLater.loaded")
        page.close()


# ── 3. 결과 화면은 네 파일이 붙은 뒤에만 ─────────────────────────────────────────────────────────


def test_later_styles_join_the_later_bundle_in_their_old_order(context):
    page, styles, seen = open_page(context, context.base, wait="load")
    assert page.evaluate("()=>DatemateLater.loaded") is True
    assert page.evaluate(SHEETS) == ORDER
    # 받는 동안의 print(낮은 우선순위)는 다 받은 뒤 all 로 바뀐다.
    assert page.evaluate(
        "()=>[...document.querySelectorAll('link[rel=stylesheet]')].map(l=>l.media||'all')"
    ) == ["all"] * len(ORDER)
    assert styles.requests == LATER_CSS
    timing = page.evaluate(
        """()=>{const nav=performance.getEntriesByType('navigation')[0];
          const css=performance.getEntriesByType('resource').filter(e=>/\\/(results|popups)\\.css/.test(e.name));
          return {dcl:nav.domContentLoadedEventStart,asked:Math.min(...css.map(e=>e.startTime)),
            done:Math.max(...css.map(e=>e.responseEnd)),ready:performance.getEntriesByName('later:ready')[0].startTime};}"""
    )
    # 첫 화면 뒤(DOMContentLoaded 뒤)에 받기 시작하고, 준비 표시(later:ready)는 다 받은 뒤다.
    assert timing["dcl"] <= timing["asked"] + 1 and timing["done"] <= timing["ready"] + 1, timing
    assert not seen["errors"]


def test_results_open_only_after_their_styles_arrive(context):
    page, styles, seen = open_page(context, context.base, mode="hold")
    page.wait_for_function("()=>typeof renderResults==='function'")  # 나중 묶음 JS 는 실행됐어도
    assert (
        page.evaluate("()=>DatemateLater.state") == "loading"
    )  # 네 파일이 오기 전에는 준비가 끝나지 않는다
    submit_demo(page)
    wait_toast(page, "화면을 준비하고 있어요")
    assert not seen["posts"] and page.locator(".results-area").is_hidden()
    styles.release()
    wait_results(page)
    shown = page.evaluate("window.__resultsShown")
    assert shown["ready"] is True and set(LATER_CSS) <= set(shown["names"]), shown
    assert len(seen["posts"]) == 1 and not seen["errors"]


def test_saved_plan_link_and_date_plan_address_wait_for_the_styles(context):
    page, _, _ = open_page(context, context.base, wait="load")
    submit_demo(page)
    wait_results(page)
    plan_id = page.evaluate("()=>selected.id")
    page.close()
    # 저장된 코스 링크
    page, styles, seen = open_page(context, context.base, "/?plan=" + plan_id, mode="hold")
    page.wait_for_timeout(800)
    assert page.locator(".results-area").is_hidden() and page.evaluate("()=>selected") is None
    styles.release()
    page.wait_for_function("()=>selected?.id&&!document.querySelector('.results-area').hidden")
    shown = page.evaluate("window.__resultsShown")
    assert shown["ready"] is True and set(LATER_CSS) <= set(shown["names"]), shown
    page.close()
    # 준비 전에 #date-plan 으로 옮겨도(뒤로 가기·주소 입력) 빈 결과 화면을 스타일 없이 열지 않고, 준비된 뒤에 연다.
    page, styles, seen = open_page(context, context.base, mode="hold")
    page.evaluate("()=>{location.hash='date-plan'}")
    page.wait_for_timeout(500)
    assert page.locator(".results-area").is_hidden()
    styles.release()
    page.wait_for_function("()=>!document.querySelector('.results-area').hidden")
    shown = page.evaluate("window.__resultsShown")
    assert shown["ready"] is True and set(LATER_CSS) <= set(shown["names"]), shown
    assert not seen["errors"]


# ── 4. 받기 실패 ─────────────────────────────────────────────────────────────────────────────


def test_failed_result_style_is_retried_alone_in_its_place(context):
    page, styles, seen = open_page(context, context.base, mode="abort", only={"results.css"})
    page.wait_for_function("()=>DatemateLater.state==='idle'")
    submit_demo(page)
    wait_toast(page, LOAD_FAILED)
    page.wait_for_function("()=>!document.querySelector('#submit-plan').disabled")
    assert not seen["posts"] and page.locator(".results-area").is_hidden()
    assert page.evaluate("()=>document.querySelectorAll('link[href*=\"results.css\"]').length") == 0
    styles.release()
    page.locator("#submit-plan").click()
    wait_results(page)
    # 실패한 파일만 다시 받고(처음·끊긴 채 누른 제출·놓아준 뒤 제출 = 3번, 나머지는 1번), 다시 붙여도 순서는 예전 자리(results → place-photos …)다.
    assert sorted(styles.requests) == sorted(LATER_CSS + ["results.css", "results.css"])
    assert page.evaluate(SHEETS) == ORDER
    assert len(seen["posts"]) == 1 and not seen["errors"]
