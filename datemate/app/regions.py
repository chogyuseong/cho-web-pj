"""Canonical Korean first-level administrative regions for national searches."""

REGIONS = {
    "서울": ("서울", "서울시", "서울특별시"),
    "부산": ("부산", "부산시", "부산광역시"),
    "대구": ("대구", "대구시", "대구광역시"),
    "인천": ("인천", "인천시", "인천광역시"),
    "광주": ("광주", "광주시", "광주광역시"),
    "대전": ("대전", "대전시", "대전광역시"),
    "울산": ("울산", "울산시", "울산광역시"),
    "세종": ("세종", "세종시", "세종특별자치시"),
    "경기": ("경기", "경기도"),
    "강원": ("강원", "강원도", "강원특별자치도"),
    "충북": ("충북", "충청북도"),
    "충남": ("충남", "충청남도"),
    "전북": ("전북", "전라북도", "전북특별자치도"),
    "전남": ("전남", "전라남도"),
    "경북": ("경북", "경상북도"),
    "경남": ("경남", "경상남도"),
    "제주": ("제주", "제주도", "제주특별자치도"),
}

ALIASES = {alias: region for region, names in REGIONS.items() for alias in names}

# 광주광역시와 전라남도는 '전남광주통합특별시'로 합쳐졌다(2026-12-06 운영에서 확인: 네이버 검색·관광공사·상가정보 주소가 모두 새 이름,
# 관광공사·상가정보 시·도 코드는 12). 화면은 예전처럼 광주·전남을 따로 고르게 두고, 새 주소는 다음 낱말(시·군·구)로 나눈다.
# 광주의 자치구는 다섯이고 전남에는 자치구가 없어(시·군만) 구 이름으로 가를 수 있다.
MERGED_GWANGJU_JEONNAM = ("전남광주통합특별시", "전남광주특별시", "전남광주")
GWANGJU_DISTRICTS = ("동구", "서구", "남구", "북구", "광산구")


def normalize_region(value):
    """시·도 이름 → 우리 지역 이름. 통합특별시 이름만으로는 광주·전남을 가를 수 없어 None(주소는 region_from_address 로)."""
    return ALIASES.get(str(value or "").strip())


def region_from_address(value):
    words = str(value or "").split()
    if not words:
        return None
    if words[0] in MERGED_GWANGJU_JEONNAM:
        if len(words) < 2:
            return None
        return "광주" if words[1] in GWANGJU_DISTRICTS else "전남"
    return normalize_region(words[0])


def same_region(place, region):
    found = normalize_region(place.get("region")) or region_from_address(place.get("address"))
    return found == normalize_region(region)


def korean_coordinates(lat, lon):
    return 33 <= lat <= 39 and 124 <= lon <= 132
