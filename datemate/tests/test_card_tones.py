"""같은 달 첫 화면에 함께 보이는 테마 카드(상황 카드 7장 + 그달 계절 카드 1장)는 색(tone)이 서로 달라야 한다(2026-12-07).
예전에는 실내 놀이·가을(amber), 비 오는 날 실내·여름(ocean)이 같은 색이었다. 흰 글자 대비는 tests/test_redesign_mockup_ui.py."""
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / 'static'


def tones():
    js = (STATIC / 'theme-cards.js').read_text(encoding='utf-8')
    situation = js[js.index('const SITUATION_THEMES'):js.index('const SEASON_THEMES')]
    season = js[js.index('const SEASON_THEMES'):]
    season = season[:season.index('};') + 2]
    return re.findall(r"tone:'([a-z]+)'", situation), dict(re.findall(r"(\w+):\{key:'season-\w+'[^}]*?tone:'([a-z]+)'", season))


def test_cards_shown_together_never_share_a_tone():
    situation, seasons = tones()
    assert len(situation) == 7 and set(seasons) == {'spring', 'summer', 'autumn', 'winter'}
    for name, tone in seasons.items():
        shown = situation + [tone]
        assert len(set(shown)) == len(shown), (name, shown)


def test_every_card_tone_has_colors():
    css = (STATIC / 'redesign.css').read_text(encoding='utf-8')
    situation, seasons = tones()
    for tone in set(situation) | set(seasons.values()):
        assert f'[data-tone={tone}]' in css, tone
