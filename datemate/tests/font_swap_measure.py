"""첫 화면 글이 글꼴에 따라 몇 줄이 되는지 재는 수동 도구(2026-11-29 perf/font-swap-chips).

이름이 test_*.py 가 아니라 일반 pytest 실행에는 수집되지 않는다(tests/js_split_measure.py 와 같은 방식). datemate 폴더에서:
    python -m pytest tests/font_swap_measure.py -q -s
글꼴 상태마다 폭 여럿에서 첫 화면을 열고(.woff2 를 막거나 받게 해서) 바로 시작 칩 칸 높이·줄 수·칩 폭, 제목·설명·예시 카드 머리 높이,
예시 카드와 그 안 목록의 위치, 실제로 그린 글꼴(CDP CSS.getPlatformFontsForNode, 첫 칩)을 적는다.
'swap' 은 웹 글꼴이 붙기 전(대체 글꼴) → 붙은 뒤에 [칩 칸 높이, 예시 카드 위, 카드 안 목록 위]가 얼마나 달라지는지다(0 이면 밀림 없음).
상태
    web       Pretendard core .woff2 를 받은 뒤(실제 최종 모양)
    blocked   .woff2 를 막았을 때 = 이 컴퓨터에서 글꼴 목록의 다음 글꼴(Pretendard 를 깐 컴퓨터는 깔린 Pretendard 로 그려진다)
    F:<이름>  .woff2 를 막고 --font-body 를 그 글꼴 하나로 바꿈(맞춤 없이 그 글꼴로만 그린 모양)
    X:<이름+이름>  .woff2 를 막고 첫 화면(.romance-hero)에 걸린 실제 font-family 목록에서 Pretendard 와 적은 이름들을 뺌 = 그 글꼴이 없는 기기의
              '웹 글꼴이 붙기 전'. 예: 'X:' = Noto Sans KR 이 있는 기기, 'X:Noto Sans KR+Datemate Fit Noto' = Noto 없는 Windows(맑은 고딕).
              고치기 전 CSS 에서 같은 상태를 재면 전후 비교가 된다.
환경 변수
    MEASURE_FONTS   쉼표로 나눈 상태(기본 'web,X:,X:Noto Sans KR+Datemate Fit Noto')
    MEASURE_WIDTHS  쉼표로 나눈 폭(기본 320,360,375,390,393,402,412,414,430,600,768,1024,1440)
    MEASURE_SHOT    이 폴더에 상태·폭마다 첫 화면 위쪽을 PNG 로 남긴다(대체 글꼴의 굵기 등 눈으로 확인).
    MEASURE_URL     재는 주소. 없으면 이 저장소 앱을 로컬에 띄운다.
    DATEMATE_BROWSER_CHANNEL  브라우저(기본 msedge, CI·Docker 는 chromium)
"""

import os
import threading
import time

import pytest
import uvicorn
from playwright.sync_api import sync_playwright

from app.main import app
from browser_port import browser_socket

FONTS = [f.strip() for f in os.getenv('MEASURE_FONTS', 'web,X:,X:Noto Sans KR+Datemate Fit Noto').split(',') if f.strip()]
SHOT = os.getenv('MEASURE_SHOT', '')
WIDTHS = [int(w) for w in os.getenv('MEASURE_WIDTHS', '320,360,375,390,393,402,412,414,430,600,768,1024,1440').split(',')]

READ = """()=>{const q=document.querySelector('#hero-quick'),r=q.getBoundingClientRect(),cs=getComputedStyle(q);
const box=s=>document.querySelector(s).getBoundingClientRect();
const chips=[...q.querySelectorAll('button')].map(b=>{const x=b.getBoundingClientRect();return {w:Math.round(x.width*10)/10,top:Math.round(x.top)};});
return {height:Math.round(r.height),inner:Math.round((r.width-parseFloat(cs.paddingLeft)-parseFloat(cs.paddingRight))*10)/10,
  lines:new Set(chips.map(c=>c.top)).size,chips:chips.map(c=>c.w),
  h1:Math.round(box('.romance-hero h1').height),desc:Math.round(box('.romance-hero .hero-description').height),head:Math.round(box('.hero-preview-head').height),
  preview:Math.round(box('.hero-preview').top),list:Math.round(box('.hero-preview-list').top),
  family:getComputedStyle(q.querySelector('button')).fontFamily};}"""

# 첫 화면에 걸린 font-family 목록에서 이름을 빼고 다시 건다(X: 상태와 tests/test_hero_quick_font_swap.py 가 같이 쓴다).
DROP_FONTS = """document.addEventListener('DOMContentLoaded',()=>{const hero=document.querySelector('.romance-hero');const drop=%s;
const list=getComputedStyle(hero).fontFamily.split(',').map(n=>n.trim()).filter(n=>!drop.includes(n.replace(/["']/g,'')));
const s=document.createElement('style');s.textContent='.romance-hero{font-family:'+list.join(',')+' !important}';document.head.append(s);});"""


@pytest.fixture(scope='module')
def target():
    url = os.getenv('MEASURE_URL')
    if url:
        yield url.rstrip('/')
        return
    sock = browser_socket()
    server = uvicorn.Server(uvicorn.Config(app, log_level='error'))
    thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started
    try:
        yield f'http://127.0.0.1:{sock.getsockname()[1]}'
    finally:
        server.should_exit = True
        thread.join(10)
        sock.close()


def platform_fonts(page, selector='#hero-quick button'):
    """그 요소의 글자를 실제로 그린 글꼴 이름(CDP)."""
    cdp = page.context.new_cdp_session(page)
    cdp.send('DOM.enable')
    cdp.send('CSS.enable')
    root = cdp.send('DOM.getDocument', {'depth': -1})['root']['nodeId']
    node = cdp.send('DOM.querySelector', {'nodeId': root, 'selector': selector})['nodeId']
    return [(f['familyName'], f['glyphCount']) for f in cdp.send('CSS.getPlatformFontsForNode', {'nodeId': node})['fonts']]


def open_first_screen(browser, base, width, block=False, drop=None):
    """첫 화면을 열어 칩까지 그린 페이지를 돌려준다. block=True 면 .woff2 를 막고, drop 이 있으면 그 이름들(과 Pretendard)을 목록에서 뺀다."""
    page = browser.new_page(viewport={'width': width, 'height': 900}, timezone_id='Asia/Seoul')
    page.route('**/*', lambda route: route.abort() if not route.request.url.startswith(base) or (block and '.woff2' in route.request.url) else route.continue_())
    if drop is not None:
        page.add_init_script(DROP_FONTS % repr(['Pretendard', *drop]))
    page.goto(base + '/', wait_until='networkidle')
    page.wait_for_function("!document.querySelector('#hero-quick').hasAttribute('data-placeholder')")
    page.evaluate('document.fonts.ready.then(()=>null)')
    if not block:
        page.wait_for_function("[...document.fonts].some(f=>f.status==='loaded'&&f.weight.startsWith('500'))")
    return page


def measure(browser, base, font, width):
    drop = [n for n in font[2:].split('+') if n] if font.startswith('X:') else None
    page = open_first_screen(browser, base, width, block=font != 'web', drop=drop) if not font.startswith('F:') else None
    if page is None:
        page = browser.new_page(viewport={'width': width, 'height': 900}, timezone_id='Asia/Seoul')
        page.route('**/*', lambda route: route.abort() if '.woff2' in route.request.url else route.continue_())
        page.add_init_script(
            "document.addEventListener('DOMContentLoaded',()=>{const s=document.createElement('style');"
            f"s.textContent=':root,.romance-hero{{--font-body:\"{font[2:]}\",sans-serif !important;font-family:\"{font[2:]}\",sans-serif !important}}';document.head.append(s);}});"
        )
        page.goto(base + '/', wait_until='networkidle')
        page.wait_for_function("!document.querySelector('#hero-quick').hasAttribute('data-placeholder')")
    try:
        row = page.evaluate(READ)
        row['drawn'] = '+'.join(f'{name}({count})' for name, count in platform_fonts(page))
        if SHOT:
            os.makedirs(SHOT, exist_ok=True)
            safe = ''.join(c if c.isalnum() else '_' for c in font)
            page.screenshot(path=os.path.join(SHOT, f'{safe}-{width}.png'))
        return row
    finally:
        page.close()


def test_measure_first_screen_lines(target):
    channel = os.getenv('DATEMATE_BROWSER_CHANNEL', 'msedge')
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=channel, headless=True)
        try:
            table = {font: {w: measure(browser, target, font, w) for w in WIDTHS} for font in FONTS}
        finally:
            browser.close()
    print(f'\n[{channel}] 폭: 칩 칸 높이(줄 수) / 칩 폭 / 제목·설명·카드 머리 높이 / 예시 카드 위·카드 안 목록 위')
    for font, rows in table.items():
        print(f'== {font} — 그린 글꼴 {rows[WIDTHS[0]]["drawn"]}, 칩 font-family {rows[WIDTHS[0]]["family"]}')
        for w, r in rows.items():
            swap = ''
            if 'web' in table and font != 'web':
                web = table['web'][w]
                swap = f'  swap [{web["height"] - r["height"]:+d}, {web["preview"] - r["preview"]:+d}, {web["list"] - r["list"]:+d}]'
            print(f'  {w:>5}: {r["height"]:>4}px({r["lines"]}줄) 칩 {r["chips"]} 제목 {r["h1"]} 설명 {r["desc"]} 머리 {r["head"]}'
                  f' 예시 {r["preview"]} 목록 {r["list"]}{swap}')
