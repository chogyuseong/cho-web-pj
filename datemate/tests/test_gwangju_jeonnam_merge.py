"""광주광역시·전라남도 → 전남광주통합특별시(2026-12-06 운영에서 확인).

운영에서 네이버 검색·관광공사·상가정보 주소가 '전남광주통합특별시 동구 …'로 바뀌어, 지역 표가 새 이름을 몰라 광주·전남의 후보를 모두
'다른 시·도'로 버렸다(광주 음식점 546곳 · 카페 249곳 전부 other_region, 둘러보기 0건). 화면은 광주·전남을 따로 두고 주소의 구로 가른다."""

from app import public_places, festivals, tour_places
from public_fakes import calls, fake_public_api, tour_item
from app.public_place_photos import area_words
from app.regions import normalize_region, region_from_address, same_region
from app.search_address_text import street_address


def test_merged_addresses_split_into_gwangju_and_jeonnam():
    for district in ("동구", "서구", "남구", "북구", "광산구"):
        assert region_from_address(f"전남광주통합특별시 {district} 충장로1가 1-9") == "광주"
    for city in ("순천시", "목포시", "여수시", "나주시", "담양군", "해남군"):
        assert region_from_address(f"전남광주통합특별시 {city} 중앙로 1") == "전남"
    # 예전 주소(캐시·저장한 코스)도 그대로.
    assert region_from_address("광주광역시 동구 충장로 1") == "광주"
    assert region_from_address("전라남도 순천시 중앙로 1") == "전남"
    # 시·도 이름만으로는 가를 수 없다.
    assert region_from_address("전남광주통합특별시") is None
    assert normalize_region("전남광주통합특별시") is None
    assert same_region({"address": "전남광주통합특별시 광산구 첨단중앙로 1"}, "광주")
    assert not same_region({"address": "전남광주통합특별시 광산구 첨단중앙로 1"}, "전남")


def test_public_data_uses_the_merged_code_and_keeps_rows_by_address():
    assert public_places.REGION_CODES["광주"] == public_places.REGION_CODES["전남"] == "12"
    assert festivals.REGION_CODES["광주"] == festivals.REGION_CODES["전남"] == "12"
    row = dict(id="1", name="충장로 카페", address="전남광주통합특별시 동구 충장로1가 13", lat=35.149, lon=126.917,
               category="카페", code="I21201", lcls="FD050100")
    stores = [public_places.store_place(dict(row), region) for region in ("광주", "전남")]
    tours = [public_places.tour_place(dict(row, title="충장로 카페"), region) for region in ("광주", "전남")]
    # 광주 요청에서는 남고 전남 요청에서는 빠진다(카페로 받지 않는 분류여도 '다른 시·도'로 버려지지 않는지가 요점).
    assert stores[1] is None and tours[1] is None


def test_address_helpers_understand_the_merged_name():
    assert street_address("전남광주통합특별시 동구") == "전남광주통합특별시 동구"
    assert area_words({"address": "전남광주통합특별시 동구 충장로1가 13"}) == "광주 동구"
    assert area_words({"address": "전남광주통합특별시 순천시 중앙로 1"}) == "전남 순천시"
    assert "전남광주통합특별시" in tour_places.region_words("전남광주통합특별시 동구 충장로1가 13", "광주")


def test_shared_code_fetches_more_rows_so_gwangju_keeps_enough(monkeypatch):
    """코드 12 하나로 광주·전남이 섞여 와 광주는 60건 중 25건만 남았다(2026-12-06 운영). 나눠 쓰는 코드만 세 배를 받는다."""
    box = fake_public_api(monkeypatch)
    box["tour"] += [
        tour_item(i, f"광주 관광지 {i}", 35.15, 126.91, cat3="A02060500", type_id="14",
                  address=f"전남광주통합특별시 동구 충장로 {i}")
        for i in range(1, 41)
    ] + [
        tour_item(100 + i, f"전남 관광지 {i}", 34.95, 127.48, cat3="A02060500", type_id="14",
                  address=f"전남광주통합특별시 순천시 중앙로 {i}")
        for i in range(1, 81)
    ]
    found = public_places.tour_area("광주", "14")
    assert [c["numOfRows"] for c in [p for _, p in box["calls"] if _ == "tour_area"]] == [180]
    kept = [r for r in found["rows"] if public_places.tour_place(r, "광주")]
    assert len(kept) == 40
    public_places.tour_keyword("광주", "관광지")
    assert [p["numOfRows"] for p in [p for k, p in box["calls"] if k == "tour_keyword"]] == [180]
    # 코드를 혼자 쓰는 지역은 그대로 60건.
    public_places.tour_area("부산", "14")
    assert [p["numOfRows"] for k, p in box["calls"] if k == "tour_area"][-1] == 60
