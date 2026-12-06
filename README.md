# 데이트메이트 (DateMate)

**지역·시간·예산만 정하면 동선과 비용까지 계산된 하루 데이트 코스 3개를 비교해 주는 웹 서비스**입니다.
그날 그 지역에서 열리는 축제를 코스에 끼워 넣고, 약속에 늦었을 때 남은 일정을 다시 짜 줍니다.

**운영 주소: <https://datemate.guseong-family.workers.dev>**
(1인 개발 · 2026-10 ~ 2026-12 · Cloudflare Containers + PostgreSQL로 운영 중)

<p>
  <img src="docs/images/result-1440.png" alt="추천 결과 화면: 코스 3개 비교, 조건 충족 배지, 코스 지도와 예산 카드" width="72%">
  <img src="docs/images/result-390.png" alt="휴대폰 추천 결과 화면" width="24%">
</p>

## 무엇을 푸는가

데이트 코스를 짤 때는 블로그 검색, 지도 앱, 영업시간 확인을 여러 번 오가야 합니다. 그렇게 짠 코스도 **영업시간, 이동 시간, 예산이 실제로 맞는지는 보장되지 않습니다.**
데이트메이트는 공공 장소 자료(한국관광공사 TourAPI, 소상공인 상가정보)에서 후보를 모은 뒤, **영업시간·이동 시간·예산·도보 제한을 모두 지키는 코스만** 만들어 보여 줍니다.
확인하지 못한 값은 충족했다고 표시하지 않습니다.

## 핵심 기능

| 기능 | 설명 |
| --- | --- |
| 조건 기반 코스 추천 | 지역 하나만 정하면 날짜·시간·예산·인원·교통은 기본값으로 채웁니다. 하루 구성(식사·카페·전시·산책)이 서로 다른 코스 3개를 만들고 코스 1과의 차이(도보, 예산, 이동)를 보여 줍니다. 전국 17개 시·도를 지원합니다. |
| 축제 연계 | 같은 날 같은 지역의 축제를 함께 보여 주고, 운영 시간에 맞춰 코스 앞·중간·끝 중 들어갈 자리를 서버가 계산해 끼워 넣습니다. |
| 늦어졌을 때 다시 짜기 | 몇 분 늦는지 입력하면 남은 일정이 영업시간·축제 시간과 어디서 어긋나는지 보여 줍니다. 대신 갈 곳이나 '빼고 진행'을 고르면 남은 시간표를 다시 계산해 새 버전으로 저장합니다(되돌리기 가능). |
| 코스 편집 | 장소 고정·교체, 구간별 이동 수단 변경, 이동이 줄어드는 방문 순서 제안을 지원합니다. 모든 변경은 버전으로 남아 되돌릴 수 있습니다. |
| 공유와 합의 | 공유 링크로 상대의 의견을 받아 두 사람이 합의한 코스를 만듭니다. |

더 많은 기능과 기능별 세부 규칙은 [기능 상세와 배포 기록](docs/project-details.md)에 있습니다.

## 아키텍처

```mermaid
flowchart LR
    U[브라우저] --> W[Cloudflare Worker<br/>IP 요청 제한 · 보안 헤더<br/>robots/sitemap · 정적 파일]
    W -->|컨테이너가 잘 때:<br/>첫 화면은 Worker가 직접 응답| U
    W --> DO[Durable Object<br/>locationHint: apac]
    DO --> C[Container<br/>FastAPI + Uvicorn]
    C --> PG[(Neon PostgreSQL)]
    C --> CH[(ChromaDB<br/>컨테이너 안 장소 색인)]
    C --> EXT[외부 API<br/>TourAPI · 상가정보 · 네이버 검색/지도]
```

| 영역 | 기술 |
| --- | --- |
| 백엔드 | Python 3.12, FastAPI, Pydantic, Uvicorn |
| 저장소 | PostgreSQL(운영) / SQLite(로컬), 버전 관리되는 마이그레이션 `app/migrations` |
| 검색 | ChromaDB 색인, 질문 답변은 LangGraph(LLM 키가 없으면 규칙 기반 응답) |
| 프론트엔드 | HTML, CSS, JavaScript(프레임워크 없음), 네이버 지도 / Leaflet 대체 지도 |
| 인프라 | Cloudflare Workers + Containers, Docker, GitHub Actions |
| 테스트 | pytest, Playwright(브라우저 테스트), Node test runner(Worker) |

## 기술적으로 풀어 본 문제

각 항목의 수치는 운영이나 로컬에서 직접 측정한 값이고, 근거 문서를 링크했습니다.

### 1. 컨테이너가 먼 지역에 떠서 요청마다 2~3초씩 걸림
- **증상:** 처음 배포했을 때 DB를 쓰는 요청이 2~3초 걸렸고, 축제 조회가 시간 초과로 실패했습니다.
- **원인:** Durable Object가 한국에서 먼 지역에 만들어졌고, 컨테이너도 그 지역에서 실행됐습니다. 사용자, DB, 외부 API는 모두 아시아에 있습니다.
- **해결:** 객체를 아시아 위치 힌트(`locationHint: "apac"`)로 다시 만들었습니다. 위치 힌트는 객체를 처음 만들 때만 적용되므로 이름도 바꿨습니다(`cloudflare/worker.js`).
- **결과:** 서버 처리 시간이 **약 0.06초**로 줄었습니다.

### 2. 잠든 컨테이너 때문에 생기는 20~40초 빈 화면
- 비용 때문에 컨테이너는 10분 동안 접속이 없으면 꺼집니다. 그대로 두면 첫 방문자가 빈 화면을 수십 초 보게 됩니다.
- 컨테이너가 자거나 켜지는 중이면 **Worker가 첫 화면 HTML과 정적 파일을 직접 응답**하고, 컨테이너는 뒤에서 깨웁니다(`cloudflare/edge.mjs`).
- 배포 직후 이전 이미지를 실행 중인 컨테이너와 새 HTML·JS가 섞이지 않도록, 컨테이너가 떠 있을 때는 모든 요청을 컨테이너가 응답합니다.
- 같은 이유로 `robots.txt`와 `sitemap.xml`도 Worker가 응답하게 바꿨습니다. 구글 서치 콘솔이 사이트맵을 가져오지 못하던 문제가 이것으로 해결됐습니다.

### 3. 외부 API 약관에 맞춘 데이터 구조 변경
- 네이버 검색 API 특약이 개정(2026-09)되자 약관을 검토하고 네이버에 서면으로 질의했습니다. 답을 받기 전까지는 가장 엄격하게 해석해 구조를 바꿨습니다.
  - 추천 후보는 공공 자료에서만 가져옵니다.
  - 네이버 결과는 LLM 프롬프트와 임베딩 색인에 넣지 않습니다.
  - 사용자별 캐시는 24시간까지만 보관하고, 저장된 코스 안의 네이버 유래 값은 21일 뒤 지웁니다(마이그레이션 `v0005`).
- 근거: [약관 검토](datemate/docs/naver-terms-review-2026-11-19.ko.md), [2단계 설계](datemate/docs/naver-terms-stage2-design.ko.md)

### 4. 느린 휴대폰에서 첫 화면 성능
| 지표 | 개선 전 | 개선 후 | 한 일 |
| --- | --- | --- | --- |
| 화면이 동작하기 시작하는 시점(운영, 캐시 없음) | 약 4.4초 | 2.3~2.7초 | 스크립트 46개를 묶음 하나로 |
| 첫 화면 레이아웃 밀림(CLS, 운영) | 0.165 | 0.0002 | 칩 자리를 미리 확보 |
| 웹 글꼴이 붙을 때 밀림(Windows 느린 조건, 390px) | 0.118 | 0.0005 | 대체 글꼴에 `size-adjust` 적용 |
| 첫 화면 CSS 전송량(gzip) | 96.8KB | 49.4KB | 배포 빌드에서 주석 제거 |

- 측정해 봤지만 효과가 없어서 **하지 않기로 한 최적화**도 기록했습니다. 예를 들어 결과 화면 CSS를 나중에 받게 하면 FCP는 12% 빨라졌지만 화면 준비 시간은 오히려 2.5% 늦어졌습니다.

### 5. 보안 점검과 남용 방지
- 세션 토큰은 DB에 SHA-256 해시로만 저장하고, 쿠키는 `__Host-` 접두어, `HttpOnly`, `Secure`, `SameSite=Lax`를 씁니다.
- 변경 요청은 Origin과 `Sec-Fetch-Site`를 검사합니다. 출처별 허용 목록을 둔 CSP를 적용했고, 실제 브라우저에서 위반 0건을 확인했습니다.
- 요청 제한은 세션과 IP 범위(IPv6는 /64) 양쪽에 겁니다. 외부 API를 부르는 비싼 경로에는 따로 한도를 둡니다.
- 남의 코스는 미들웨어와 핸들러 두 겹으로 막습니다. 없는 코스와 남의 코스는 둘 다 404로 응답합니다.
- 전체 기록: [기능 상세와 배포 기록 · 보안](docs/project-details.md#보안)

## 품질 관리

- **CI(GitHub Actions):** 모든 push와 PR에서 다음을 실행합니다.
  - 같은 테스트를 **SQLite와 PostgreSQL 양쪽**에서 실행
  - 컨테이너 통합 검사
  - Worker 단위 테스트
  - 코드 포맷과 린트(ruff) 검사
  - 의존성 취약점 검사(`pip-audit`, `npm audit`)
- **테스트:** pytest 테스트 1,720개와 Worker 테스트 27개. API 단위 테스트부터 Playwright로 실제 브라우저를 띄우는 화면 테스트까지 포함합니다.
- **운영 QA:** 배포된 서비스를 기준으로 QA 보고서를 쓰고 심각도별로 고쳤습니다([11-25 보고서](datemate/docs/QA_REPORT-2026-11-25.ko.md), [11-27 보고서](datemate/docs/QA_REPORT-2026-11-27.ko.md)).
- **알려진 한계:** 이동 시간과 비용에는 추정이 섞여 있고, 영업시간·휴무·실시간 가격은 보장하지 않습니다. 아이폰 실기기 전체 검증은 끝내지 못했습니다. 자세한 내용은 [한계](datemate/docs/limitations.md)에 있습니다.

## 개발 방식

- 구현에는 AI 코딩 도구(Claude Code)를 적극적으로 썼습니다. 그래서 AI가 만든 결과를 **테스트와 측정으로 확인한 뒤에만 반영**하는 것을 원칙으로 했습니다.
  - 모든 push에서 CI(SQLite·PostgreSQL 테스트, 포맷·린트, 보안 검사)가 돌고, 병합 전에 그 결과를 확인합니다.
  - 성능 개선은 전후를 측정해서 효과가 있을 때만 반영했습니다. 효과가 없던 시도도 기록으로 남겼습니다.
- 2026-11-22부터는 큰 기능을 **설계 문서(spec) → 구현 계획 → 구현 → 테스트** 순서로 진행했습니다. 지각 복구, 축제 끼워 넣기, 순서 제안 등 10건의 설계 문서가 [docs/superpowers/specs](docs/superpowers/specs)에 있습니다.
- 외부 API 약관은 직접 검토하고, 해석이 애매한 부분은 네이버에 서면으로 질의했습니다([질의 초안](datemate/docs/naver-terms-inquiry-draft-2026-11-20.ko.md)).
- 큰 변경 뒤에는 전체 점검을 따로 하고, 발견한 문제를 심각도별로 고쳤습니다([전체 점검 보고서](docs/reviews/2026-11-24-full-review.md)).

## 로컬 실행

Python 3.12가 필요합니다. API 키가 없어도 서울 가상 데이터로 시연할 수 있습니다.

```bash
cd datemate
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt      # 테스트까지 돌리려면 requirements-dev.txt
cp -n .env.example .env                         # 실제 장소 추천에는 TOUR_API_KEY 필요
.venv/bin/python scripts/index_data.py --mode demo
.venv/bin/python -m uvicorn app.main:app --port 8001
# http://127.0.0.1:8001 , API 문서 http://127.0.0.1:8001/docs
```

```bash
# 테스트
.venv/bin/python -m playwright install chromium
DATEMATE_BROWSER_CHANNEL=chromium .venv/bin/python -m pytest tests -q
```

Windows 명령, API 키 발급 방법, 환경변수 전체 목록은 [실행·설정 안내](datemate/README.md)에 있습니다.

## 저장소 구조

```text
datemate/
  app/          FastAPI 앱 (main.py가 앱을 조립하고, api_*.py와 기능별 모듈에 라우터가 있음)
  static/       화면(HTML·CSS·JS)
  tests/        pytest + Playwright 테스트
  scripts/      색인, 운영 점검, 측정 스크립트
  data/         장소, 운영 근거 등 정적 자료
  docs/         측정 기록, QA 보고서, 설계 결정 기록
cloudflare/     Worker(엣지 응답, 요청 제한, 컨테이너 연결)와 그 테스트
docs/           프로젝트 상세, 설계 문서(spec), 점검 보고서, 작업 인계 문서
```

## 문서

- [기능 상세와 배포 기록](docs/project-details.md): 예전 README 전문, 차수별 배포 기록
- [실행·설정 안내](datemate/README.md)
- [Cloudflare 배포 안내](datemate/docs/cloudflare-deployment.md)
- [API 문서](datemate/docs/api.md)
- [작업 인계 문서](docs/handoff/배포-이어가기.txt): 다른 컴퓨터에서 이어서 작업하거나 배포할 때 보는 문서
