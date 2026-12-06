"""도로명·지번 주소를 네이버 공식 Geocoding으로 검색한다."""

import os
import re
import httpx
from .telemetry import observed_http
from .models import Point


def district_at(lat, lon):
    """지도에서 선택한 좌표의 행정구역을 공식 Reverse Geocoding으로 확인."""
    if not os.getenv("NAVER_MAPS_KEY_ID") or not os.getenv("NAVER_MAPS_KEY"):
        return ""
    try:
        r = observed_http(
            httpx.get,
            "https://maps.apigw.ntruss.com/map-reversegeocode/v2/gc",
            params={"coords": f"{lon},{lat}", "orders": "admcode", "output": "json"},
            headers={
                "x-ncp-apigw-api-key-id": os.environ["NAVER_MAPS_KEY_ID"],
                "x-ncp-apigw-api-key": os.environ["NAVER_MAPS_KEY"],
            },
            timeout=5,
        )
        r.raise_for_status()
        region = r.json().get("results", [{}])[0].get("region", {})
        from .regions import region_from_address

        # 통합특별시(전남광주)는 시·도 이름만으로 광주·전남을 가를 수 없어 시·군·구까지 함께 본다.
        province = region_from_address(
            " ".join(region.get(k, {}).get("name", "") for k in ("area1", "area2"))
        )
        if not province:
            return ""
        return " ".join(
            [province, *(region.get(k, {}).get("name", "") for k in ("area2", "area3"))]
        ).strip()
    except (httpx.HTTPError, ValueError, IndexError, KeyError, TypeError):
        return ""


def search_address(query):
    district = re.fullmatch(r"(?:서울(?:특별시)?\s*)?([가-힣]{1,6}구)", query.strip())
    from .seoul_districts import DISTRICT_ADDRESSES

    if district and district[1] in DISTRICT_ADDRESSES:
        query = "서울 " + district[1] + " " + DISTRICT_ADDRESSES[district[1]]
    key_id = os.getenv("NAVER_MAPS_KEY_ID")
    key = os.getenv("NAVER_MAPS_KEY")
    if not key_id or not key:
        return dict(
            status="key_missing",
            results=[],
            message="주소 검색에는 네이버 Maps 키 설정이 필요합니다. 지금은 지도에서 위치를 선택해 주세요.",
        )
    # 개인 주소를 로그·영구 캐시에 남기지 않으며, 버튼으로 요청할 때만 호출한다.
    try:
        with httpx.Client(timeout=10) as client:
            response = observed_http(
                client.get,
                "https://maps.apigw.ntruss.com/map-geocode/v2/geocode",
                params={"query": query, "count": 5},
                headers={
                    "Accept": "application/json",
                    "x-ncp-apigw-api-key-id": key_id,
                    "x-ncp-apigw-api-key": key,
                },
            )
            response.raise_for_status()
            data = response.json()
        if data.get("status") != "OK":
            raise ValueError("provider_error")
        results = []
        for row in data.get("addresses", []):
            name = row.get("roadAddress") or row.get("jibunAddress")
            if not name:
                continue
            try:
                point = Point(name=name, lat=float(row["y"]), lon=float(row["x"]))
            except (ValueError, KeyError, TypeError):
                continue
            if district:
                point = point.model_copy(update={"name": district[1] + " 대표 위치 · " + name})
            results.append(
                dict(
                    **point.model_dump(),
                    road_address=row.get("roadAddress"),
                    jibun_address=row.get("jibunAddress"),
                )
            )
        return dict(
            status="ok",
            results=results,
            provider="NAVER Maps",
            message=""
            if results
            else "주소를 찾지 못했습니다. 시·군·구와 도로명 또는 지번을 함께 입력하거나 지도에서 선택해 주세요.",
        )
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return dict(
            status="unavailable",
            results=[],
            message="주소 검색에 연결하지 못했습니다. 잠시 후 다시 시도하거나 지도에서 위치를 선택해 주세요.",
        )


def search_places(query):
    """역·가게·명소 이름을 네이버 지역 검색으로 찾는다. 검색 키가 없거나 실패하면 빈 목록.

    name 은 주소(도로명 우선)로 두어 주소 결과와 같은 방식으로 시·도를 판정하고 출발지 이름을 만든다.
    장소 이름은 place_name 에 따로 싣는다(화면은 텍스트로만 넣는다).
    결과는 받은 순서 그대로 사용자에게 보여 주는 목록이고(화면: '네이버 검색결과' 블록), 사용자가 고른 한 곳의 좌표만 출발지가 된다.
    추천 후보·점수에는 쓰지 않는다. 고른 출발지 좌표가 거리 계산의 기준점이 되는 것은 남은 위험이다(docs/naver-terms-stage2-design.ko.md 5-3)."""
    from .naver_local import local_coordinates, lookup
    from .image_search import plain, search_enabled

    if not search_enabled():
        return []
    # 둘러보기의 '네이버에서 더 찾기'와 같은 조회 함수: 같은 사용자의 같은 검색어는 1시간 보관(키는 검색어 해시), 실패는 빈 목록.
    with httpx.Client(timeout=8) as client:
        _, items, _ = lookup(client, query)
    results = []
    for item in items:
        if not isinstance(item, dict):
            continue
        # plain 은 태그 자리를 공백으로 바꾸므로('<b>강남역</b> 2호선' → '강남역  2호선') 공백을 한 칸으로 줄인다.
        title, road, jibun = (
            " ".join(plain(item.get(k) or "").split()) for k in ("title", "roadAddress", "address")
        )
        point = local_coordinates(item)
        if not title or not point:
            continue
        try:
            point = Point(name=(road or jibun or title)[:200], lat=point[0], lon=point[1])
        except ValueError:
            continue
        results.append(
            dict(
                **point.model_dump(),
                road_address=road or None,
                jibun_address=jibun or None,
                place_name=title,
                category=plain(item.get("category", "")),
            )
        )
    return results


def with_place_fallback(query, found):
    """주소 검색 결과(found)가 비었을 때만 장소 이름(지역 검색)으로 한 번 더 찾는다. 장소도 없으면 found 그대로."""
    if found.get("results"):
        return found
    places = search_places(query)
    if not places:
        return found
    return dict(status="ok", results=places, provider="NAVER 지역 검색", message="")
