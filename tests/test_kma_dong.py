"""날씨누리 바로가기(app/kma_dong.py) 시험: 격자 변환·주소 만들기·실패하면 첫 화면. 외부 서버에 접속하지 않는다.
    python tests/test_kma_dong.py
"""
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import kma_dong, places  # noqa: E402


def test_dfs_grid_matches_kma():
    # 기상청 격자: 서울 시청 60,127 (단기예보 안내서) · 날씨누리가 돌려준 남동구청 56,124 · 제주시청 53,38 · 울릉 127,127
    assert kma_dong.dfs_xy(37.5665, 126.9780) == (60, 127)
    assert kma_dong.dfs_xy(37.4473, 126.7314) == (56, 124)
    assert kma_dong.dfs_xy(33.4996, 126.5312) == (53, 38)
    assert kma_dong.dfs_xy(37.4844, 130.9057) == (127, 127)


def test_link_uses_nearest_dong_and_basis_point():
    calls = []

    def fake(lat, lon):
        calls.append((lat, lon))
        return {"code": "2820058300", "name": "인천광역시 남동구 만수6동"}
    kma_dong._CACHE.clear()
    base = places.basis("인천 남동구")
    d = kma_dong.link(base, fetch=fake)
    assert d["url"].startswith(kma_dong.HOME + "#dong/2820058300/"), d
    parts = d["url"].split("#", 1)[1].split("/")
    assert parts[0] == "dong" and abs(float(parts[2]) - base["lat"]) < 1e-5 and abs(float(parts[3]) - base["lon"]) < 1e-5
    assert urllib.parse.unquote(parts[4]) == "인천광역시 남동구 만수6동" and parts[5] == "SCH" and urllib.parse.unquote(parts[6]) == base["label"]
    kma_dong.link(base, fetch=fake)                        # 같은 곳은 다시 묻지 않는다
    assert len(calls) == 1


def test_failures_open_home():
    kma_dong._CACHE.clear()
    assert kma_dong.link(None)["url"] == kma_dong.HOME
    base = places.basis("제주 제주시")

    def boom(lat, lon):
        raise OSError("연결 안 됨")
    assert kma_dong.link(base, fetch=boom)["url"] == kma_dong.HOME
    assert kma_dong.link(base, fetch=lambda la, lo: None)["url"] == kma_dong.HOME


def test_slash_in_names_does_not_break_url():
    u = kma_dong.page_url("1111051500", 37.5, 127.0, "서울 종로구/청운동", "A/B")
    assert u.split("#", 1)[1].count("/") == 6


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
