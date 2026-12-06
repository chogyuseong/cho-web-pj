"""2026-12-06 색감 피드백(계획 2, 사용자가 고른 시안 A): 고른 상태를 검정 대신 포인트 색 하나(--hong)로.

테마 카드 그라데이션은 그대로 두고, 조건 칩·예산·날씨·테마 탭은 포인트 색 바탕에 흰 글자, 이동 수단은 포인트 색 글자와 밑줄.
여행 모드는 --hong 이 파랑으로 바뀌므로 같은 규칙이 파랑으로 보인다. 흰 글자 대비는 두 색 모두 4.5:1 이상."""

from test_functional_audit import audit_page  # noqa: F401  (pytest fixture)

STYLE = """sel=>{const e=document.querySelector(sel),s=getComputedStyle(e);
  return {bg:s.backgroundColor,color:s.color,shadow:s.boxShadow,hong:getComputedStyle(document.body).getPropertyValue('--hong').trim()}}"""


def rgb(value):
    return tuple(int(v) for v in value[value.index('(') + 1 : value.index(')')].split(',')[:3])


def hex_rgb(value):
    value = value.lstrip('#')
    return tuple(int(value[i : i + 2], 16) for i in (0, 2, 4))


def luminance(color):
    def channel(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

    r, g, b = map(channel, color)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def test_selected_states_use_the_one_accent_color(audit_page):
    page, base, errors = audit_page
    for travel in (False, True):
        if travel:
            page.get_by_role('group', name='추천 모드').get_by_role('button', name='여행').click()
        chip = page.evaluate(STYLE, '#conditions .quick-chip[aria-pressed=true]')
        hong = hex_rgb(chip['hong'])
        assert rgb(chip['bg']) == hong and rgb(chip['color']) == (255, 255, 255), chip
        assert contrast((255, 255, 255), hong) >= 4.5
        tab = page.evaluate(STYLE, '.curation-tabs [role=tab][aria-selected=true]')
        assert rgb(tab['bg']) == hong and rgb(tab['color']) == (255, 255, 255), tab
        walk = page.evaluate(STYLE, '#conditions .transport-group .quick-chip[aria-pressed=true]')
        assert rgb(walk['color']) == hong and 'inset' in walk['shadow'], walk
        assert contrast(hong, (255, 255, 255)) >= 4.5
    page.get_by_role('group', name='추천 모드').get_by_role('button', name='데이트').click()
    assert not errors
