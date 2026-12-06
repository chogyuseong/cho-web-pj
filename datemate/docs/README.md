# datemate/docs 안내

이 폴더에는 개발하면서 남긴 설계 결정, 측정, 점검 기록이 날짜별로 쌓여 있습니다.
**날짜가 붙은 문서는 그 시점의 기록입니다.** 서울 전용, TMAP 연동, 장소 500곳 수집처럼 지금은 바뀐 내용도 남아 있습니다.
현재 동작은 [저장소 README](../../README.md)와 [기능 상세](../../docs/project-details.md)를 기준으로 보세요.

## 먼저 볼 문서

| 문서 | 내용 |
| --- | --- |
| [requirements.md](requirements.md) | 요구사항 정의와 구현 대조표 |
| [design.md](design.md) | 설계 |
| [api.md](api.md) | API 명세 |
| [recommendation-evaluation.md](recommendation-evaluation.md) | 추천 품질 검증 기준 |
| [limitations.md](limitations.md) | 남은 범위와 문제 해결 기록 |
| [cloudflare-deployment.md](cloudflare-deployment.md) | Cloudflare에 전체 앱 배포 |
| [operations-handoff.md](operations-handoff.md) | 운영 인수인계: 시작, 자료 반영, 장애, 복구 |

## 측정과 검증

| 문서 | 내용 |
| --- | --- |
| [input-combinations-audit.md](input-combinations-audit.md) | 입력 조합 10,000개로 코스 생성 검증 |
| [recommendation-latency-2026-11-14.md](recommendation-latency-2026-11-14.md) | 코스 추천 대기 시간 측정과 개선 |
| [info-enrichment-measure-2026-11-19.md](info-enrichment-measure-2026-11-19.md) | 정보 한 건 보강이 코스 선택을 바꾸는지 측정 |
| [neighborhood-reach-measure-2026-11-21.ko.md](neighborhood-reach-measure-2026-11-21.ko.md) | 동네 반경 밖 장소 종류 측정 |
| [place-photos-measure-2026-11-20.ko.md](place-photos-measure-2026-11-20.ko.md) | 장소 사진 연결 측정 |
| [QA-19-js-split-design.ko.md](QA-19-js-split-design.ko.md) | 첫 화면 JS 나눠 받기 설계와 측정 |

## 점검과 QA

| 문서 | 내용 |
| --- | --- |
| [QA_REPORT-2026-11-25.ko.md](QA_REPORT-2026-11-25.ko.md) | 1차 운영 QA 보고서 |
| [QA_REPORT-2026-11-27.ko.md](QA_REPORT-2026-11-27.ko.md) | 2차 운영 QA 보고서 |
| [full-functional-code-audit-2026-10-26.md](full-functional-code-audit-2026-10-26.md) | 전체 기능·코드 점검 |
| [../../docs/reviews/2026-11-24-full-review.md](../../docs/reviews/2026-11-24-full-review.md) | 지각 복구·공유·보안 전체 점검 |

## 외부 API와 약관

| 문서 | 내용 |
| --- | --- |
| [naver-terms-review-2026-11-19.ko.md](naver-terms-review-2026-11-19.ko.md) | 네이버 이용약관 검토와 결정 |
| [naver-terms-stage2-design.ko.md](naver-terms-stage2-design.ko.md) | 네이버 검색 API 특약 대응 2단계 설계 |
| [dependencies.md](dependencies.md) | 외부 의존성 사전 조사 |
| [sources.md](sources.md) | 자료 출처 |

## 그 밖의 파일

- `*.json`, `*.jsonl`: 측정·점검 스크립트(`../scripts/`)가 만든 원자료입니다. 위 문서들이 이 파일의 수치를 인용합니다.
- `screenshots/`, `design-preview/`, `design-import-2026-10-30/`: 화면 점검 당시의 캡처입니다.
