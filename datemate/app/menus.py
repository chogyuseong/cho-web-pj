"""Read matched businesses' public menus; never substitute another branch or delivery price."""

import json
import re
import threading
from datetime import datetime, timezone
from urllib.parse import urlencode, urlsplit
import httpx
from . import naver_cache, store
from .routes import distance
from .image_search import plain, safe_https, LOCK_WAIT_SECONDS
from .search_address_text import place_query
from .telemetry import observed_stream

_limit = threading.BoundedSemaphore(3)


def cost_menu_options(menu):
    items = [
        item
        for item in menu.get("items", [])
        if item.get("amount") is not None and item.get("price_scope") != "delivery"
    ]
    return sorted(
        items,
        key=lambda item: (
            bool(re.search(r"냉동|밀키트|택배|선물|포장|\d+\s*(?:g|kg)", item["name"], re.I)),
            not item.get("representative", False),
        ),
    )


def compact(value):
    return re.sub(r"\s+", "", str(value or "")).casefold()


def dictionaries(value, depth=0):
    if depth > 25:
        return
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from dictionaries(child, depth + 1)
    elif isinstance(value, list):
        for child in value:
            yield from dictionaries(child, depth + 1)


def states(html):
    decoder = json.JSONDecoder()
    for marker in re.finditer(r"__APOLLO_STATE__\s*=\s*", html):
        try:
            state, _ = decoder.raw_decode(html, marker.end())
        except ValueError:
            continue
        if isinstance(state, dict):
            yield state


def identified(base, place, listing=False):
    names = [
        place["name"],
        *(place.get("search_aliases") or []),
        *(place.get("image_aliases") or []),
    ]
    actual = compact(plain(base.get("name", "")))
    if not actual or not any(len(compact(n)) >= 2 and compact(n) == actual for n in names):
        return False
    try:
        coord = base.get("coordinate") or base
        point = dict(lat=float(coord["y"]), lon=float(coord["x"]))
        if distance(place, point) > 0.4:
            return False
    except (KeyError, ValueError, TypeError):
        return False
    if not listing:
        # 상세 자료의 주소 시·도가 장소의 시·도와 같아야 한다(시·도를 모르면 기존처럼 서울).
        from .regions import normalize_region, region_from_address

        expected = (
            normalize_region(place.get("region"))
            or region_from_address(place.get("address"))
            or "서울"
        )
        if region_from_address(base.get("roadAddress") or base.get("address", "")) != expected:
            return False
    return str(base.get("id", "")).isdigit()


def price_row(name, value, representative=False):
    name = plain(name)
    if isinstance(value, dict):
        value = value.get("displayText") or value.get("price") or value.get("value")
    if value is None:
        return None
    display = plain(value)[:100]
    if not name or not display:
        return None
    amount = None
    if re.fullmatch(r"\d[\d,]*\s*원?", display):
        amount = int(re.sub(r"[^0-9]", "", display))
        if not 0 < amount <= 5000000:
            return None
        display = f"{amount:,}원"
    return dict(
        name=name,
        display_price=display,
        amount=amount,
        representative=representative,
        price_scope="store",
    )


def resolve(value, state):
    return state.get(value["__ref"], {}) if isinstance(value, dict) and "__ref" in value else value


def extract_menus(html, place):
    image_result = None
    for state in states(html):
        bases = [
            (key, base)
            for key, base in state.items()
            if isinstance(base, dict)
            and base.get("__typename") == "PlaceDetailBase"
            and identified(base, place)
        ]
        if len(bases) == 1:
            key, base = bases[0]
            for scope in dictionaries(state):
                if scope.get("base") != {"__ref": key}:
                    continue
                menu = resolve(scope.get("placeMenus") or {}, state)
                rows = []
                if isinstance(menu, dict):
                    for ref in (menu.get("items") or [])[:20]:
                        item = resolve(ref, state)
                        if not isinstance(item, dict) or item.get("__typename") != "PlaceMenuItem":
                            continue
                        row = price_row(
                            item.get("name", ""),
                            item.get("price"),
                            "repr" in (item.get("badges") or []),
                        )
                        if row:
                            rows.append(row)
                images = []
                for ref in scope.get("menuImages") or []:
                    item = resolve(ref, state)
                    url = item.get("imageUrl") if isinstance(item, dict) else None
                    if (
                        safe_https(url)
                        and (urlsplit(url).hostname or "").endswith(".pstatic.net")
                        and url not in images
                    ):
                        images.append(url)
                result = dict(
                    items=rows,
                    menu_images=images[:10],
                    place_id=str(base["id"]),
                    matched_name=plain(base["name"]),
                    address=plain(base.get("roadAddress") or base.get("address", "")),
                    menu_updated_at=menu.get("updatedAt") if isinstance(menu, dict) else None,
                    menu_format="detail" if rows else "image_only",
                )
                if rows:
                    return result
                if images:
                    image_result = result
        # Search sometimes presents a business list rather than a PlaceDetailBase.
        listings = []
        seen = set()
        for base in dictionaries(state):
            if (
                base.get("__typename") == "PlaceListBusinessesItem"
                and identified(base, place, listing=True)
                and str(base["id"]) not in seen
            ):
                listings.append(base)
                seen.add(str(base["id"]))
        if len(listings) == 1:
            base = listings[0]
            rows = []
            for item in (base.get("menus") or [])[:20]:
                if not isinstance(item, str):
                    continue
                # Trailing explicit menu price only; digits in a dish name are not prices.
                m = re.fullmatch(r"(.+?)\s+(\d[\d,]*(?:\s*원)?|변동|시가)", plain(item))
                if m:
                    row = price_row(m[1], m[2])
                    if row:
                        rows.append(row)
            if rows:
                return dict(
                    items=rows,
                    menu_images=image_result["menu_images"]
                    if image_result and image_result["place_id"] == str(base["id"])
                    else [],
                    place_id=str(base["id"]),
                    matched_name=plain(base["name"]),
                    address=plain(base.get("roadAddress") or base.get("address", "")),
                    menu_updated_at=None,
                    menu_format="business_list",
                )
    return image_result


def fetch_page(client, query):
    with observed_stream(
        client, "GET", "https://search.naver.com/search.naver", params={"query": query}
    ) as response:
        response.raise_for_status()
        if response.status_code != 200:
            raise ValueError("redirect")
        body = bytearray()
        for chunk in response.iter_bytes():
            body.extend(chunk)
            if len(body) > 4 * 1024 * 1024:
                raise ValueError("page_too_large")
    return body.decode("utf-8", errors="replace")


def map_menu_link(place, empty):
    """모아 둔 메뉴 자료가 없는 식당: 가격을 만들지 않고 네이버 지도 링크만 준다(검색 API 를 부르지 않음).
    블로그 검색 요약에서 금액을 읽어 메뉴로 보여 주던 것(blog_menu)은 특약 1.2·1.3 에 따라 없앴다(docs/naver-terms-stage2-design.ko.md 3.2(a))."""
    from urllib.parse import quote

    map_url = "https://map.naver.com/p/search/" + quote(place_query(place))
    return dict(
        empty,
        status="not_found",
        source_kind="map_link",
        search_url=map_url,
        source_url=map_url,
        source_label="네이버 지도에서 메뉴 보기",
        reason="not_collected",
        message="이 식당의 메뉴·가격 자료는 모아 두지 않았어요. 네이버 지도에서 확인해 주세요.",
    )


def restaurant_menu(place, force=False):
    empty = dict(
        status="not_found",
        items=[],
        menu_images=[],
        checked_at=datetime.now(timezone.utc).isoformat(),
        source_kind="naver_public_menu",
    )
    if place.get("demo"):
        return dict(empty, status="demo", message="가상 장소는 실제 메뉴를 조회하지 않아요.")
    from .operating_evidence import apply_evidence

    local = apply_evidence(place)
    evidence = local.get("operations_evidence", {}).get("menus", {})
    if evidence.get("current") and local.get("menus"):
        rows = [
            dict(item, display_price=f"{item['amount']:,}원", price_scope="store")
            for item in local["menus"]
        ]
        return dict(
            empty,
            status="available",
            items=rows,
            source_kind="operator_reviewed_menu",
            source_url=evidence["source"],
            source_label="운영자가 확인한 제공 메뉴",
            checked_at=evidence["checked_at"],
            note=evidence["scope"] + " · 제공 자료 기준이며 현재 가격은 원문 확인",
            reason=None,
        )
    # 서울시 착한가격업소와 같은 가게가 확실하면 그 메뉴·가격을 글 그대로 싣는다(2026-11-26, app/good_price.py — 판정 규칙·보관은 그 파일 설명).
    # 보관분만 읽는다(요청 안에서 서울 API 를 부르지 않음). 없거나 애매하면 아래 기존 안내 그대로. 화면: static/meal-suggestions.js goodPriceMenu.
    from .good_price import good_price_menu

    try:
        good = good_price_menu(place)
    except Exception:
        good = None
    if good:
        from urllib.parse import quote

        rows = [
            dict(
                name=item["name"],
                amount=item["amount"],
                display_price=f"{item['amount']:,}원",
                representative=False,
                price_scope="store",
            )
            for item in good["items"]
        ]
        return dict(
            empty,
            status="available",
            items=rows,
            source_kind="seoul_good_price",
            source_url=good["source_url"],
            source_label=good["source_label"],
            checked_at=good["fetched_on"] or empty["checked_at"],
            good_price=good,
            reason="good_price",
            search_url="https://map.naver.com/p/search/" + quote(place_query(place)),
            note="서울시가 공개한 착한가격업소 가격이에요. 지금 매장 가격과 다를 수 있어요.",
        )
    # 2026-11-19: 네이버 검색 결과 화면을 자동으로 읽지 않는다(약관·robots.txt, app/naver_pages.py).
    # 운영자가 확인한 메뉴가 없으면 네이버 지도 링크로만 안내한다(가격을 다른 곳에서 읽어 오지 않는다).
    from .naver_pages import allowed

    if not allowed():
        # 관광공사 음식점 안내의 대표·취급 메뉴가 있으면 지도 링크와 함께 싣는다(2026-11-24, app/tour_places.tour_menu — 가격 없음, 글 그대로).
        # 화면(static/meal-suggestions.js)은 tour_menu 를 '관광공사 안내' 한 줄로 보여 주고 지도 링크는 그대로 둔다.
        from .tour_places import tour_menu

        result = map_menu_link(place, empty)
        try:
            menu = tour_menu(place)
        except Exception:
            menu = None
        if menu:
            result["tour_menu"] = menu
        return result
    # New parser must not reuse old false-negative entries.
    key = "restaurant-menu-v4:" + place["id"]
    if not force:
        cached = naver_cache.cached(key)
        if cached:
            return cached
    address = (place.get("address") or "").split()
    district = next((s for s in address if s.endswith("구")), "서울")
    queries = list(
        dict.fromkeys(
            [
                place_query(place),
                place_query(place, "메뉴"),
                place["name"] + " " + district + " 메뉴",
            ]
        )
    )
    source = "https://search.naver.com/search.naver?" + urlencode({"query": queries[0]})
    result = dict(
        empty,
        search_url=source,
        message="공개 자료에서 같은 식당의 숫자 메뉴 가격을 확인하지 못했어요.",
        reason="not_published",
    )
    cooldown = store.cached("menu-provider-cooldown")
    if cooldown:
        return dict(
            result,
            status="unavailable",
            reason="provider_cooldown",
            provider_status=cooldown["status"],
            message="메뉴 제공처의 접근 제한으로 자동 조회를 잠시 쉬고 있어요. 지도에서 메뉴를 확인해 주세요.",
        )
    # Do not park request threads behind the shared page-fetch slots.
    if not _limit.acquire(timeout=LOCK_WAIT_SECONDS):
        return dict(
            result,
            status="unavailable",
            reason="busy",
            message="메뉴 조회 요청이 많아 잠시 후 다시 시도해 주세요. 지도에서 메뉴를 확인할 수도 있어요.",
        )
    try:
        with httpx.Client(timeout=8, follow_redirects=False) as client:
            for query in queries:
                html = fetch_page(client, query)
                parsed = extract_menus(html, place)
                if not parsed:
                    continue
                if (
                    result.get("place_id") == parsed["place_id"]
                    and result.get("menu_images")
                    and not parsed.get("menu_images")
                ):
                    parsed["menu_images"] = result["menu_images"]
                has_prices = bool(parsed["items"])
                result.update(
                    parsed,
                    query_used=query,
                    status="available" if has_prices else "image_only",
                    message=""
                    if has_prices
                    else "이 매장은 메뉴판 이미지로 가격을 제공하고 있어요. 아래 메뉴판을 눌러 확대해 주세요.",
                    source_url="https://map.naver.com/p/entry/place/"
                    + parsed["place_id"]
                    + "?placePath=%2Fmenu",
                    source_label="네이버 공개 메뉴" if has_prices else "네이버 공개 메뉴판 이미지",
                    reason=None,
                    note="조회 시 공개된 메뉴 정보예요. 현재 매장 가격·수량·세트 구성은 원문과 확인해 주세요. 배달 메뉴 가격은 매장 가격으로 사용하지 않아요.",
                )
                if has_prices:
                    break
    except (httpx.HTTPError, ValueError, TypeError) as error:
        if not result.get("menu_images") and not result["items"]:
            provider_status = getattr(getattr(error, "response", None), "status_code", None)
            reason = (
                "access_restricted"
                if provider_status in (401, 403)
                else "rate_limited"
                if provider_status == 429
                else "provider_unavailable"
            )
            if provider_status in (401, 403, 429):
                store.cache("menu-provider-cooldown", {"status": provider_status}, 300)
            result.update(
                status="unavailable",
                reason=reason,
                provider_status=provider_status,
                message="메뉴 제공처 접근 제한으로 가격을 확인하지 못했어요. 지도 메뉴를 확인해 주세요."
                if provider_status in (401, 403, 429)
                else "공개 메뉴 조회에 연결하지 못했어요. 다시 조회하거나 지도 메뉴를 확인해 주세요.",
            )
    finally:
        _limit.release()
    naver_cache.cache(key, result, 3600 if result["status"] in ("available", "image_only") else 60)
    return result
