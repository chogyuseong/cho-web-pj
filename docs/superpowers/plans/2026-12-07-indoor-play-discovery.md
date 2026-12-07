# 실내 놀이 후보 찾기 + 모자랄 때 안내 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 테마에 '오락·놀이'가 있으면 방탈출·보드게임(game)·볼링(bowling)을 보충 검색하고, 그래도 2곳 미만이면 결과에 안내 한 줄을 붙인다.

**Architecture:** `app/intent_discovery.py` 의 보충 모드(활동 직접 요청 없음)에 테마 종류를 더하고, 놀이 장소 수는 `request_intent.matches` 로 센다. 안내는 `app/recommendation_service.generate` 가 최종 결과에 붙인다.

**Tech Stack:** Python 3 · FastAPI · pytest (tests/public_fakes.py 가짜 공공 API)

**Spec:** `docs/superpowers/specs/2026-12-07-indoor-play-discovery-design.md`

## Global Constraints
- 놀이 장소는 필수 조건이 아니다 — 코스를 버리는 조건(unmet_composition·intent)은 건드리지 않는다.
- 기준 수는 기존 `MIN_PER_KIND`(2).
- 화면 소스(static/)에 새 한글 글자 쓰지 않음(test_core_fonts).

## Review Focus
- 테마에 오락·놀이가 없을 때 동작이 예전과 같다(store_kinds 기존 테스트 그대로 통과).
- 자유 입력으로 '볼링'을 직접 요청한 경우(보충 모드 아님)에는 테마 종류를 더하지 않는다 — 기존 test_requested_activity_* 그대로.
- 분류만 '오락·놀이'인 장소(시장)는 놀이 장소로 세지 않는다.
- 코스가 0개면 안내를 붙이지 않는다(빈 결과 안내가 따로 있음).

---

### Task 1: 오락·놀이 테마일 때 game·bowling 보충

**Files:**
- Modify: `datemate/app/intent_discovery.py` (KIND_LABELS 근처 상수, `supply_gaps`, `discover_requested_places` 의 `short`)
- Test: `datemate/tests/test_public_candidates.py`

**Interfaces:**
- Produces: `THEME_KINDS = {"오락·놀이": ("game", "bowling")}`, `PLAY_KINDS = ("game", "bowling")`,
  `play_count(c) -> int` (같은 시·도·닿는 거리 안 카탈로그 장소 중 `matches(p, k)` 가 game 또는 bowling 인 곳 수).

- [ ] Step 1: 테스트 `test_play_theme_searches_game_and_bowling_stores` — busan(api) + 상가정보 '서면 방탈출카페'(code R10404, label '방탈출카페')·'서면볼링센터'(R10309 볼링장), 카탈로그 행에 category '오락·놀이' 인 '부전시장'(tags 없음) 2곳.
  `conditions(themes=['오락·놀이','레저·활동','카페·미식'])` → `'game' in store_kinds and 'bowling' in store_kinds`, 두 가게가 candidates 에 있음.
  그리고 `test_play_theme_skipped_without_play_theme` — themes 없는 같은 데이터 → store_kinds 에 game·bowling 없음.
- [ ] Step 2: 실패 확인 `pytest tests/test_public_candidates.py -k play -q`
- [ ] Step 3: 구현 — `supply_gaps` 끝에서 `c.themes` 의 THEME_KINDS 종류를 `play_count(c) < MIN_PER_KIND` 이면 gaps 에 더함(다른 종류 충분 조건과 무관).
  `short(key)` 는 key 가 PLAY_KINDS 면 `sum(matches(p, key) for p in have_rows + found if nearby(p, c)) < MIN_PER_KIND`.
- [ ] Step 4: `pytest tests/test_public_candidates.py tests/test_seoul_scope.py -q` 통과
- [ ] Step 5: 커밋

### Task 2: 놀이 장소가 모자랄 때 결과 안내

**Files:**
- Modify: `datemate/app/recommendation_service.py` (`generate` 의 결과 조립 끝, course_search 붙이기 전)
- Test: `datemate/tests/test_public_candidates.py`

**Interfaces:**
- Consumes: `intent_discovery.play_count(c)`, `MIN_PER_KIND`
- Produces: `play_notice(c, n) -> str`(intent_discovery) — n==0: "{이름} 근처에서 방탈출·보드게임·볼링장을 찾지 못해 다른 장소로 채웠어요.", 그 밖: "{이름} 근처에서 방탈출·보드게임·볼링장을 {n}곳밖에 찾지 못해 다른 장소로 채웠어요." 이름 = `(c.area_center or c.origin).name`.

- [ ] Step 1: 테스트 `test_play_notice_text` (0곳·1곳 문구), `test_generate_adds_play_notice_only_when_short` — `recommend` 를 가짜(plans 1개, reasons [])로 바꾸고 play_count 0 → reasons[0] 이 안내; 2 → 안내 없음; themes 에 오락·놀이 없음 → 없음; plans 0 → 없음.
- [ ] Step 2: 실패 확인
- [ ] Step 3: 구현 — `data.mode == "real"`, `"오락·놀이" in data.themes`, `result["plans"]` 일 때 `result.setdefault("reasons", []).insert(0, play_notice(...))` (count < MIN_PER_KIND).
- [ ] Step 4: 전체 `pytest -q -x` 통과
- [ ] Step 5: 커밋, 인수인계 문서 ④ 갱신, PR
