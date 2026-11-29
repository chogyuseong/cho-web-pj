"""첫 화면 바로 시작 칩 자리(2026-11-29, 첫 화면 CLS 0.165 의 0.076 몫).

index.html 의 #hero-quick 은 비어 있다가 theme-cards.js 가 칩 넷을 그리면 98px(402px 화면) 커져 아래 '추천 동선 예시' 카드가 밀렸다.
이제 index.html 이 같은 칩 넷을 보이지 않게(data-placeholder → visibility:hidden, inert) 두어 자리를 잡고, renderHeroQuick 이 실제 칩으로 바꾼다.
여기서 보는 것: ① 자리 칩의 글·그림이 HERO_QUICK_STARTS 와 같다(고치면 같이 고치게) ② JS 가 없을 때의 칸 높이 = 칩을 그린 뒤 높이(폭 셋)
③ 그린 뒤에는 자리 표시가 남지 않고 칩을 누를 수 있다 ④ 첫 화면을 여는 동안 예시 카드가 밀리지 않는다.
"""
import re
from html.parser import HTMLParser
from pathlib import Path

from test_functional_audit import audit_page  # noqa: F401 (fixture)

STATIC = Path(__file__).resolve().parents[1] / 'static'


def js_quick_starts():
    js = (STATIC / 'theme-cards.js').read_text('utf-8')
    block = js[js.index('const HERO_QUICK_STARTS=['):js.index('const HERO_QUICK_STARTS_TRAVEL')]
    icons_block = js[js.index('const HERO_CHIP_ICONS={'):js.index('function heroChipIcon')]
    icons = {m.group(1): re.findall(r"'([^']+)'", m.group(2)) for m in re.finditer(r'(\w+):\[(.*?)\]', icons_block)}
    return [(label, icons[icon]) for label, icon in re.findall(r"\{label:'([^']+)',icon:'(\w+)'", block)]


class QuickChips(HTMLParser):
    def __init__(self):
        super().__init__()
        self.box = None
        self.depth = 0
        self.chips = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if attrs.get('id') == 'hero-quick':
            self.box = attrs
            self.depth = 1
            return
        if not self.depth:
            return
        self.depth += tag not in ('path',)
        if tag == 'button':
            self.chips.append({'attrs': attrs, 'text': '', 'paths': []})
        elif tag == 'path':
            self.chips[-1]['paths'].append(attrs['d'])

    def handle_endtag(self, tag):
        if self.depth and tag != 'path':
            self.depth -= 1

    def handle_data(self, data):
        if self.depth and self.chips:
            self.chips[-1]['text'] += data


def test_placeholder_chips_match_the_script_chips():
    parser = QuickChips()
    parser.feed((STATIC / 'index.html').read_text('utf-8'))
    assert parser.box is not None and 'data-placeholder' in parser.box and 'inert' in parser.box
    starts = js_quick_starts()
    assert len(starts) == 4
    assert [(c['text'], c['paths']) for c in parser.chips] == starts, 'index.html 의 자리 칩을 HERO_QUICK_STARTS 와 같게 고친다'
    for chip in parser.chips:
        assert chip['attrs'].get('class') == 'secondary' and chip['attrs'].get('type') == 'button'
    css = (STATIC / 'redesign.css').read_text('utf-8')
    assert '.hero-quick[data-placeholder] { visibility:hidden; }' in css


def test_placeholder_holds_the_same_height_as_the_rendered_chips(audit_page):
    page, base, _ = audit_page
    browser = page.context.browser
    box = "(()=>{const r=document.querySelector('#hero-quick').getBoundingClientRect();return [Math.round(r.height),Math.round(document.querySelector('.hero-preview').getBoundingClientRect().top)];})()"
    for width in (320, 402, 1440):
        heights = {}
        for scripts in (False, True):
            view = browser.new_page(viewport={'width': width, 'height': 900}, timezone_id='Asia/Seoul')
            try:
                view.route('**/*', lambda route: route.abort() if not route.request.url.startswith(base) or (not scripts and route.request.resource_type == 'script') else route.continue_())
                view.goto(base + '/', wait_until='networkidle')
                if scripts:
                    view.wait_for_function("!document.querySelector('#hero-quick').hasAttribute('data-placeholder')")
                view.evaluate('document.fonts.ready')
                heights[scripts] = view.evaluate(box)
            finally:
                view.close()
        assert heights[False][0] > 40, f'{width}px: 스크립트 없이도 칩 자리가 있다'
        assert heights[False] == heights[True], f'{width}px: 자리 칩과 실제 칩의 높이·예시 카드 위치가 같다 {heights}'


def test_rendered_chips_replace_the_placeholder_and_work(audit_page):
    page, _, _ = audit_page
    quick = page.locator('#hero-quick')
    assert quick.get_attribute('data-placeholder') is None
    assert page.evaluate("document.querySelector('#hero-quick').inert") is False
    assert page.evaluate("getComputedStyle(document.querySelector('#hero-quick')).visibility") == 'visible'
    chips = quick.locator('button')
    assert chips.count() == 4
    assert [chips.nth(i).inner_text().strip() for i in range(4)] == [label for label, _ in js_quick_starts()]
    chips.first.click()
    page.wait_for_function("document.body.classList.contains('show-date-plan')||!!document.querySelector('#preset-tags:not([hidden])')")


def test_first_screen_preview_card_does_not_shift_while_loading(audit_page):
    page, base, _ = audit_page
    view = page.context.browser.new_page(viewport={'width': 402, 'height': 874}, timezone_id='Asia/Seoul')
    try:
        view.add_init_script("""window.__shifts=[];new PerformanceObserver(l=>{for(const e of l.getEntries())if(!e.hadRecentInput)
          window.__shifts.push(...e.sources.map(s=>(s.node&&s.node.className||String(s.node))+':'+Math.round(s.currentRect.y-s.previousRect.y)));}).observe({type:'layout-shift',buffered:true});""")
        # 글꼴(.woff2)은 막는다: 이 검사는 '자리 칩 → 실제 칩'의 밀림만 본다. 글꼴이 붙을 때 칩 줄 수가 바뀌는 밀림은 따로다
        # (2026-11-29 CI Linux: 대체 글꼴로 칩 3줄 152px → SemiBold core 가 붙은 6.2초에 2줄 98px = 'hero-preview:-54'. 자리 칩 전에도 칩은 대체 글꼴로 먼저 그려져 같았다).
        # 실제 기기의 대체 글꼴(맑은 고딕·Noto Sans KR/CJK KR)은 redesign.css 가 폭을 맞추고 tests/test_hero_quick_font_swap.py 가 본다.
        # CI 의 대체 글꼴은 WenQuanYi Zen Hei(중국어 글꼴, 사용자 기기의 한글 글꼴이 아님)라 맞추지 않으므로 여기서는 계속 막는다.
        view.route('**/*', lambda route: route.continue_() if route.request.url.startswith(base) and '.woff2' not in route.request.url else route.abort())
        # 빠른 로컬에서는 칩이 첫 그림 전에 그려져 밀림이 안 생긴다. tests/js_split_measure.py 의 느린 조건(왕복 150ms·1.6Mbps·CPU 4배)으로 열어
        # 첫 그림 뒤에 칩이 그려지게 한다(자리 칩이 없던 때 이 검사는 hero-preview:98 로 실패).
        cdp = view.context.new_cdp_session(view)
        cdp.send('Network.enable')
        cdp.send('Network.setCacheDisabled', {'cacheDisabled': True})
        cdp.send('Network.emulateNetworkConditions', {'offline': False, 'latency': 150, 'downloadThroughput': 1.6e6 / 8, 'uploadThroughput': 750e3 / 8})
        cdp.send('Emulation.setCPUThrottlingRate', {'rate': 4})
        view.goto(base + '/', wait_until='networkidle', timeout=60000)
        view.wait_for_function("!document.querySelector('#hero-quick').hasAttribute('data-placeholder')")
        view.wait_for_timeout(300)
        cdp.send('Emulation.setCPUThrottlingRate', {'rate': 1})
        moved = [s for s in view.evaluate('window.__shifts') if 'hero-preview' in s and not s.endswith(':0') and 'hero-preview-' not in s]
        assert moved == [], f'예시 카드가 밀렸다: {moved}'
    finally:
        view.close()
