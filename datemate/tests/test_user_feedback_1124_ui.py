"""2026-11-24 운영 피드백 반영.

- 귀가지 칸: 귀가는 선택 사항인데 토글이 꺼져 있어도 칸이 보여 필수처럼 보였고, 읽기 전용 칸이 직접 쓰는 칸처럼 보였다.
  → 「귀가 시간 · 교통비 포함」을 켰을 때만 보이고, 칸을 누르거나 Enter 를 치면 귀가지 고르는 창이 열린다.
- '주말 떠나기 좋은 동네' 카드 다섯 중 셋이 바다라 '바다와 야경'과 '바다 드라이브'가 겹쳐 보였다 → 강릉 카드는 커피거리·솔숲 산책으로.
  성수 카드의 '팝업'은 팝업스토어 기능을 지워 '소품샵'으로."""

from test_functional_audit import audit_page  # noqa: F401  (pytest fixture)

HOME_SHOWN = "getComputedStyle(document.getElementById('home-location')).display!=='none'"


def open_detail_options(page):
    page.locator('#nav-plan').click()
    page.evaluate(
        """()=>{let e=document.getElementById('home-location');while(e){if(e.tagName==='DETAILS')e.open=true;e=e.parentElement;}}"""
    )


def test_return_home_field_shows_only_when_return_home_is_on_and_opens_the_picker(audit_page):
    page, base, errors = audit_page
    open_detail_options(page)
    assert not page.evaluate('form.elements.return_home.checked')
    assert not page.evaluate(HOME_SHOWN)
    # 스크립트가 체크만 바꿔도('지난번처럼 추천' 되살리기처럼 이벤트 없이) 칸이 따라 보인다.
    page.evaluate('form.elements.return_home.checked=true')
    assert page.evaluate(HOME_SHOWN)
    field = page.locator('[name=home_name]')
    assert field.is_visible() and field.get_attribute('readonly') is not None
    assert '눌러서' in field.get_attribute('placeholder')
    assert field.evaluate('e=>getComputedStyle(e).cursor') == 'pointer'
    field.click()
    page.wait_for_function("document.getElementById('dialog').open")
    assert '귀가지 선택' in page.locator('#dialog').inner_text()
    page.keyboard.press('Escape')
    page.wait_for_function("!document.getElementById('dialog').open")
    # 키보드로도 연다.
    field.focus()
    page.keyboard.press('Enter')
    page.wait_for_function("document.getElementById('dialog').open")
    page.keyboard.press('Escape')
    page.evaluate('form.elements.return_home.checked=false')
    assert not page.evaluate(HOME_SHOWN)


def test_weekend_area_cards_do_not_repeat_the_sea_theme(audit_page):
    page, base, errors = audit_page
    titles = page.locator('#curation-areas .curation-mood').all_inner_texts()
    assert titles == ['트렌디 골목과 소품샵', '바다와 야경', '커피거리와 솔숲 산책', '역사와 레트로 골목', '느긋한 섬 속의 하루']
    assert sum('바다' in title for title in titles) == 1
    assert '팝업' not in page.locator('#curation-areas').text_content()


def test_small_phones_get_a_smaller_headline_and_one_line_menu_labels(audit_page):
    """'아이폰 SE 기준 글자가 너무 커요': 389px 이하에서 첫 화면 제목이 폭에 맞춰 줄고, 320px 에서도 아래 메뉴 글자가 한 줄이다. 390px 이상은 그대로."""
    page, base, errors = audit_page
    sizes = {}
    for width in (320, 375, 390):
        page.set_viewport_size({'width': width, 'height': 700})
        page.wait_for_timeout(50)
        sizes[width] = page.evaluate("parseFloat(getComputedStyle(document.querySelector('main .romance-hero h1')).fontSize)")
        assert page.evaluate('document.documentElement.scrollWidth') == width
        heights = page.evaluate("[...document.querySelectorAll(':is(button,a):has(>.nav-icon)>span')].filter(e=>e.getClientRects().length).map(e=>e.getBoundingClientRect().height)")
        assert heights and max(heights) < 24, (width, heights)  # 한 줄(두 줄이면 약 40px)
    assert sizes[320] == 28 and 31 <= sizes[375] <= 33 and sizes[390] == 38, sizes
    assert page.evaluate("getComputedStyle(document.documentElement).textSizeAdjust||getComputedStyle(document.documentElement).webkitTextSizeAdjust") == '100%'
