"""장소·위치 API: 장소 목록과 상세, 사진·블로그·메뉴, 주소 검색."""

import os
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from . import store, web_security
from .api_common import refresh_allowed
from .blog_search import place_blogs
from .catalog import get_place, places
from .geocoding import search_address, with_place_fallback
from .indexing import embedding_mode, search_places
from .media import media_info

router = APIRouter()


class AddressInput(BaseModel):
    query: str = Field(min_length=2, max_length=200)


@router.post("/api/locations/search")
def location_search(data: AddressInput, request: Request):
    if len(data.query.strip()) < 2:
        raise HTTPException(422, "주소를 두 글자 이상 입력하세요.")
    # 단일 로컬 서버의 사용자별 연속 요청 제한. 자동완성/일괄 지오코딩은 하지 않는다.
    key = "geocode-rate:" + request.state.owner
    if store.cached(key):
        raise HTTPException(429, "주소 검색은 잠시 후 다시 시도하세요.")
    web_security.require_ip(
        "geocode", "DATEMATE_IP_GEOCODE_PER_MINUTE", 20, "주소 검색은 잠시 후 다시 시도하세요."
    )
    store.cache(key, True, 1)
    query = data.query.strip()
    # 주소 검색에 결과가 없을 때만 역·가게·명소 이름으로 한 번 더 찾는다(외부 호출 최대 2건).
    return with_place_fallback(query, search_address(query))


class CoordinateInput(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


@router.post("/api/locations/region")
def location_region(data: CoordinateInput, request: Request):
    """지도에서 고른 좌표의 시·도를 확인한다. 확인하지 못하면 사용자가 직접 고른다."""
    from .geocoding import district_at
    from .regions import korean_coordinates, region_from_address

    if not korean_coordinates(data.lat, data.lon):
        return dict(
            status="outside",
            region=None,
            label="",
            message="국내 좌표가 아니에요. 지도를 다시 선택하거나 시·도를 직접 골라 주세요.",
        )
    if not (os.getenv("NAVER_MAPS_KEY_ID") and os.getenv("NAVER_MAPS_KEY")):
        return dict(
            status="key_missing",
            region=None,
            label="",
            message="지금은 시·도를 자동으로 확인할 수 없어요. 시·도를 직접 골라 주세요.",
        )
    # 지도 클릭마다 한 번만 확인하도록 사용자별 연속 요청을 제한한다.
    key = "region-rate:" + request.state.owner
    if store.cached(key):
        raise HTTPException(429, "위치 확인은 잠시 후 다시 시도하세요.")
    web_security.require_ip(
        "reverse-geocode",
        "DATEMATE_IP_REVERSE_GEOCODE_PER_MINUTE",
        30,
        "위치 확인은 잠시 후 다시 시도하세요.",
    )
    store.cache(key, True, 1)
    label = district_at(data.lat, data.lon)
    region = region_from_address(label)
    if not region:
        return dict(
            status="unavailable",
            region=None,
            label="",
            message="선택한 위치의 시·도를 확인하지 못했어요. 시·도를 직접 골라 주세요.",
        )
    return dict(status="ok", region=region, label=label, message="")


@router.get("/api/places")
def catalog(mode: Literal["demo", "real"] = "demo", q: str = Query(default="", max_length=500)):
    rows = places(mode)
    if q:
        matches = [
            p
            for p in rows
            if q.lower() in (p["name"] + " " + p["category"] + " " + " ".join(p["tags"])).lower()
        ]
        if matches:
            return dict(places=matches, search="문자 일치")
        ids = search_places(q, mode)
        rows = sorted([p for p in rows if p["id"] in ids], key=lambda p: ids.index(p["id"]))
    return dict(places=rows, search="해시 데모 검색" if embedding_mode() == "demo" else "의미 검색")


@router.get("/api/places/{id}")
def place(id: str, mode: Literal["demo", "real"] = "demo"):
    p = get_place(id, mode)
    if p is None:
        raise HTTPException(404, "장소를 찾을 수 없습니다.")
    return p


@router.get("/api/places/{id}/media")
def place_media(
    id: str,
    request: Request,
    mode: Literal["demo", "real"] = "real",
    fallback: Literal["", "place", "reviews"] = "",
    refresh: bool = False,
):
    p = get_place(id, mode)
    if p is None:
        raise HTTPException(404, "장소를 찾을 수 없습니다.")
    if refresh:
        refresh_allowed(
            "media", request.state.owner, "사진 새로 조회는 잠시 후 다시 시도해 주세요."
        )
    from .photo_thumb import with_thumbs

    # 사진마다 thumb_url(카드용 줄인 사진, /photo-thumb)을 붙이고 그 원본을 허용 목록에 올린다(app/photo_thumb.py).
    data = with_thumbs(
        media_info(
            p, prefer_public=fallback == "place", force=refresh, review_only=fallback == "reviews"
        )
    )
    # 같은 업체 확인(공공 자료: 상가정보·인허가, app/place_identity.py). 저장해 둔 판정만 읽어 화면의 '위치' 줄에 쓴다.
    # 판정이 아직 없으면 pending 으로 답하고 화면이 /identity 를 다시 묻는다(공공 API 는 배경에서만 부른다).
    # 후기 사진만 다시 찾는 요청(fallback=reviews)에는 붙이지 않는다(첫 요청에서 이미 받음).
    if fallback != "reviews":
        from .place_identity import verify_identity
        from .tour_places import tour_hours

        data["identity"] = verify_identity(p)
        # 한국관광공사 영업 안내(글 그대로, app/tour_places.py). 없으면 None.
        data["tour_hours"] = tour_hours(p)
    return data


@router.get("/api/places/{id}/identity")
def place_identity_status(id: str, mode: Literal["demo", "real"] = "real"):
    """'위치' 줄의 판정만 다시 묻는 가벼운 요청. 저장된 판정을 읽을 뿐 공공 API 를 기다리지 않는다(app/place_identity.py)."""
    p = get_place(id, mode)
    if p is None:
        raise HTTPException(404, "장소를 찾을 수 없습니다.")
    from .place_identity import verify_identity

    return dict(place_id=p["id"], identity=verify_identity(p))


@router.get("/photo-thumb", include_in_schema=False)
def photo_thumb(u: str = Query(max_length=2000), w: int = 960):
    """카드용 줄인 사진(WebP). /api/ 밖에 둔 까닭: /api/* 는 Cache-Control no-store 가 강제돼(web_security.headers) 브라우저가 다시 받는다.
    허용 목록(우리 media 응답이 내보낸 주소)·호스트·크기 확인은 app/photo_thumb.py. 실패는 모두 404 — 브라우저가 원본으로 대체한다."""
    from .photo_thumb import BROWSER_SECONDS, Rejected, thumbnail

    web_security.require_ip(
        "photo-thumb",
        "DATEMATE_IP_PHOTO_THUMBS_PER_MINUTE",
        120,
        "사진을 잠시 후 다시 불러와 주세요.",
    )
    try:
        body = thumbnail(u, w)
    except Rejected:
        raise HTTPException(404, "Not Found")
    return Response(
        body,
        media_type="image/webp",
        headers={"Cache-Control": f"public, max-age={BROWSER_SECONDS}"},
    )


@router.get("/api/places/{id}/blogs")
def place_blog_results(id: str, mode: Literal["demo", "real"] = "real"):
    p = get_place(id, mode)
    if p is None:
        raise HTTPException(404, "장소를 찾을 수 없습니다.")
    return place_blogs(p)


@router.get("/api/places/{id}/images")
def place_image_results(id: str, mode: Literal["demo", "real"] = "real"):
    """사진이 없는 장소의 네이버 이미지 검색 결과(받은 순서·건수 그대로, app/naver_images.py). 화면은 사진 칸의 접힌 칸."""
    p = get_place(id, mode)
    if p is None:
        raise HTTPException(404, "장소를 찾을 수 없습니다.")
    from .naver_images import place_images

    return place_images(p)


@router.get("/api/places/{id}/review-facts")
def place_review_facts(id: str, mode: Literal["demo", "real"] = "real"):
    """블로그 후기 본문에서 읽은 영업시간·휴무(참고용, 추천 계산에는 쓰지 않음)."""
    p = get_place(id, mode)
    if p is None:
        raise HTTPException(404, "장소를 찾을 수 없습니다.")
    from .review_facts import review_facts

    return review_facts(p)


@router.get("/api/places/{id}/menu")
def place_menu(
    id: str, request: Request, mode: Literal["demo", "real"] = "real", refresh: bool = False
):
    p = get_place(id, mode)
    if p is None:
        raise HTTPException(404, "장소를 찾을 수 없습니다.")
    from .menus import restaurant_menu

    if refresh:
        refresh_allowed("menu", request.state.owner, "메뉴 새로 조회는 잠시 후 다시 시도해 주세요.")
    return restaurant_menu(p, force=refresh)
