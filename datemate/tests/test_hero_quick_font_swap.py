"""첫 화면 대체 글꼴 폭 맞춤(2026-11-29 perf/font-swap-chips).

첫 화면 글은 Pretendard(core .woff2)가 붙기 전에 기기의 대체 글꼴로 먼저 그려진다. 한글 폭이 Pretendard 보다 넓은 맑은 고딕(Windows)·
Noto Sans KR/CJK KR(안드로이드·Linux)에서는 바로 시작 칩이 한 줄 더 내려가거나 예시 카드 머리의 알약이 다음 줄로 갔다가, 글꼴이 붙으면
올라와 예시 카드(또는 카드 안 목록)가 밀렸다(tests/font_swap_measure.py, 고치기 전: 맑은 고딕 360~430px 에서 칩 칸 -54~-108px,
Noto 360·390·393px 에서 -54px, Noto 402px 카드 안 목록 -35px. Windows 느린 조건 CLS 390px 0.118·360px 0.106·402px 0.089).
redesign.css 가 첫 화면(.romance-hero)에만 size-adjust 로 줄인 대체 글꼴(local() 만, 내려받는 것 없음)을 Pretendard 바로 뒤에 적어 글 폭을 맞춘다.
여기서 보는 것: ① CSS 의 글꼴 목록·비율이 Pretendard 파일의 한글 폭과 맞는다(글꼴 파일을 다시 만들면 같이 고치게)
② 그 대체 글꼴이 있는 컴퓨터에서 .woff2 를 막고 그린 첫 화면의 칩 칸·제목·설명·카드 머리 높이와 예시 카드·목록 위치가 Pretendard 로 그린 것과 같다(폭 여럿).
②는 그 글꼴이 없는 곳(CI Linux 는 WenQuanYi Zen Hei 뿐 — 실제 사용자 기기의 한글 글꼴이 아니다)에서는 건너뛴다.
Windows(맑은 고딕·Noto Sans KR)나 fonts-noto-cjk 를 깐 Linux(Docker playwright/python:v1.64.0-noble + apt install fonts-noto-cjk)에서 돈다.
"""
import re
from pathlib import Path

import pytest

from font_swap_measure import open_first_screen, platform_fonts
from test_functional_audit import audit_page  # noqa: F401 (fixture)

STATIC = Path(__file__).resolve().parents[1] / 'static'
HERO_FONTS = '.romance-hero { font-family:"Pretendard","Apple SD Gothic Neo","Datemate Fit Noto","Datemate Fit Malgun",var(--font-body); }'
# (대체 이름, 첫 화면 목록에서 함께 뺄 이름 = 그 기기에 없는 글꼴, CDP 가 알려 줄 실제 글꼴 이름 앞부분)
FALLBACKS = [
    ('Datemate Fit Noto', [], 'Noto Sans'),
    ('Datemate Fit Malgun', ['Noto Sans KR', 'Datemate Fit Noto'], 'Malgun Gothic'),
]
WIDTHS = (320, 360, 375, 390, 393, 402, 430, 1440)
# 맞출 수 없는 것으로 확인한 차이(그대로 남는지 본다 — 달라지면 다시 따진다).
# 393px 예시 카드 머리: Pretendard 로도 '추천 동선 미리보기 예시'(158.83) + 틈 8 + 알약 '서울 성수 · 총 도보 20분'(160.61) = 327.44px 가
# 칸 327px 을 0.44px 넘어 알약이 다음 줄로 간다. 맑은 고딕은 숫자·가운뎃점이 좁아(맞춘 뒤 324.7px) 한 줄 — 1px 안쪽의 갈림이라 비율로는 못 맞춘다.
# Windows 에서 393px 창은 드물고, 안드로이드(Noto, 393px 흔함)는 맞는다. 고치려면 카드 머리 배치를 바꿔야 해서(디자인) 남겨 둔다.
KNOWN = {'malgun': {393: {'카드 머리': [34, 69], '목록 위': [478, 513]}}}
LAYOUT = """()=>{const b=s=>document.querySelector(s).getBoundingClientRect();
return {'칩 칸':Math.round(b('#hero-quick').height),'제목':Math.round(b('.romance-hero h1').height),'설명':Math.round(b('.romance-hero .hero-description').height),
  '카드 머리':Math.round(b('.hero-preview-head').height),'예시 카드 위':Math.round(b('.hero-preview').top),'목록 위':Math.round(b('.hero-preview-list').top)};}"""


def fit_faces():
    css = (STATIC / 'redesign.css').read_text('utf-8')
    faces = []
    for body in re.findall(r'@font-face\s*\{([^}]*)\}', css):
        name = re.search(r"font-family:'([^']+)'", body).group(1)
        if name.startswith('Datemate Fit'):
            faces.append((name, re.search(r'font-weight:([\d ]+);', body).group(1), body))
    return css, faces


def pretendard_hangul_em():
    """네 굵기 core 파일의 한글 음절 폭(em). 모두 같아야 비율 하나로 맞출 수 있다."""
    from fontTools.ttLib import TTFont

    widths = set()
    for path in (STATIC / 'fonts' / 'pretendard').glob('Pretendard-*.core.woff2'):
        font = TTFont(path)
        cmap, hmtx = font.getBestCmap(), font['hmtx']
        widths |= {hmtx[g][0] / font['head'].unitsPerEm for c, g in cmap.items() if 0xAC00 <= c <= 0xD7A3}
    assert len(widths) == 1, f'Pretendard 굵기·글자마다 한글 폭이 다르다: {widths} — 비율을 다시 정한다'
    return widths.pop()


def test_fit_faces_match_the_pretendard_hangul_width():
    css, faces = fit_faces()
    assert HERO_FONTS in css
    assert sorted((name, weight) for name, weight, _ in faces) == [
        ('Datemate Fit Malgun', '100 550'), ('Datemate Fit Malgun', '551 900'),
        ('Datemate Fit Noto', '100 550'), ('Datemate Fit Noto', '551 900')]
    adjust = {}
    for name, weight, body in faces:
        # 기기에 깔린 글꼴만 쓴다(새로 내려받는 파일 없음). 보통 칸에는 굵은 파일을 적지 않는다(보통 글이 굵게 보이지 않게).
        assert 'url(' not in body and 'local(' in body and 'font-display:swap' in body
        if weight == '100 550':
            assert 'Bold' not in body
        adjust.setdefault(name, set()).add(float(re.search(r'size-adjust:([\d.]+)%', body).group(1)))
    assert all(len(values) == 1 for values in adjust.values()), adjust
    hangul = pretendard_hangul_em()
    # Noto Sans KR·Noto Sans CJK KR 의 한글 폭 920/1000 → 한글 비율 그대로.
    assert adjust['Datemate Fit Noto'] == {round(hangul / 0.92 * 100, 1)}
    # 맑은 고딕 한글 폭 1em. 띄어쓰기가 Pretendard 보다 넓어 칩 글 평균은 한글 비율보다 조금 작다(2026-11-29 잰 값 84.7%).
    (malgun,) = adjust['Datemate Fit Malgun']
    assert hangul * 100 - 2.5 <= malgun <= hangul * 100


def layout(browser, base, width, drop=None):
    page = open_first_screen(browser, base, width, block=drop is not None, drop=drop)
    try:
        return page.evaluate(LAYOUT), [name for name, _ in platform_fonts(page)]
    finally:
        page.close()


@pytest.mark.parametrize('fallback,drop,drawn_prefix,known', [(*f, KNOWN.get(i, {})) for f, i in zip(FALLBACKS, ('noto', 'malgun'))], ids=['noto', 'malgun'])
def test_first_screen_keeps_its_lines_before_the_web_font_arrives(audit_page, fallback, drop, drawn_prefix, known):
    page, base, _ = audit_page
    browser = page.context.browser
    _, drawn = layout(browser, base, 402, drop)
    if not drawn or not all(name.startswith(drawn_prefix) for name in drawn):
        pytest.skip(f'이 컴퓨터에는 {drawn_prefix} 가 없다(그린 글꼴 {drawn})')
    differ = {}
    for width in WIDTHS:
        web = layout(browser, base, width)[0]
        before = layout(browser, base, width, drop)[0]
        if web != before:
            differ[width] = {key: [before[key], web[key]] for key in web if before[key] != web[key]}
    assert differ == known, f'{drawn_prefix} 로 먼저 그린 첫 화면이 글꼴이 붙은 뒤와 다르다 {{폭: {{칸: [붙기 전, 붙은 뒤]}}}}: {differ}'
