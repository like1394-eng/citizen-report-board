"""브이월드 장소 찾기(app/vworld.py)와 기준점 연결(app/places.py) 시험. 외부 접속 없이 호출 부분을 가짜로 바꿔 끼운다.
    python tests/test_vworld.py
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import places  # noqa: E402
from app.vworld import VWorld  # noqa: E402


def _vw(tmp):
    os.environ["X_VW_TEST"] = "dummy"
    return VWorld({"vworld": {"api_key_env": "X_VW_TEST", "cache": str(Path(tmp) / "c.json")}})


def test_facility_found_in_region_and_cached():
    with tempfile.TemporaryDirectory() as tmp:
        vw = _vw(tmp)
        calls = []

        def fake(url, params):
            calls.append(params["query"] if "query" in params else params["address"])
            if params.get("type") == "place":
                return {"result": {"items": [{"title": "리틀야구장", "point": {"x": "126.9498", "y": "35.9617"}},
                                              {"title": "리틀야구장(먼 곳)", "point": {"x": "129.0", "y": "35.0"}}]}}
            return {"result": {"point": {"x": "127.37", "y": "36.14"}}}
        vw._get = fake
        h = vw.locate("전북특별자치도 익산시", 35.94859, 126.95768, ["리틀야구장"])
        assert h and h["label"] == "리틀야구장" and abs(h["lat"] - 35.9617) < 1e-6
        assert vw.locate("전북특별자치도 익산시", 35.94859, 126.95768, ["리틀야구장"]) and len(calls) == 1   # 두 번째는 저장해 둔 것
        r = vw.locate("충청남도 금산군", 36.1089, 127.488, ["교촌1길"])                                     # 도로명은 주소 변환
        assert r and calls[-1] == "충청남도 금산군 교촌1길"
        none = vw.locate("전북특별자치도 익산시", 35.9, 126.9, ["없는곳"])
        assert none is None
        assert vw.locate("전북특별자치도 익산시", 35.94859, 126.95768, ["야구장"]) is None and calls[-1] != "야구장"   # 너무 흔한 낱말은 안 찾음
        calls.clear()
        vw.locate("전북특별자치도 익산시", 35.94859, 126.95768, ["익산리틀야구장"])                              # 지역 이름이 붙은 낱말
        assert calls == [] or calls[-1] == "리틀야구장"                                                       # 저장된 '리틀야구장'을 그대로 씀
        calls.clear()
        vw.locate("인천광역시 남동구", 37.4473, 126.7314, ["남동공단"])                                       # 떼면 흔한 말('공단')만 남는 낱말은 그대로
        assert calls and calls[0] == "남동공단" and "공단" not in calls, calls


def test_far_result_rejected_and_failure_falls_back():
    with tempfile.TemporaryDirectory() as tmp:
        vw = _vw(tmp)
        vw._get = lambda url, params: {"result": {"items": [{"title": "산방산", "point": {"x": "128.54", "y": "34.86"}}]}}   # 거제: 제주에서 100km+
        assert vw.locate("제주특별자치도 서귀포시", 33.25, 126.56, ["산방산"]) is None
        def boom(url, params):
            raise RuntimeError("브이월드 오류 INCORRECT_KEY")
        vw._get = boom
        assert vw.locate("제주특별자치도 서귀포시", 33.25, 126.56, ["산방산2"]) is None and "INCORRECT_KEY" in vw.last_error


def test_basis_uses_vworld_only_for_words_missing_in_dictionary():
    with tempfile.TemporaryDirectory() as tmp:
        vw = _vw(tmp)
        seen = []
        vw.locate = lambda area, lat, lon, toks, **kw: (seen.append(toks), {"lat": 35.9617, "lon": 126.9498, "label": "리틀야구장"})[1]
        b = places.basis("전북 익산시", "전북 익산시 야구장(리틀구장 인근)", vw)
        assert b["detail"] == "제보 장소 (브이월드 검색)" and b["label"] == "리틀야구장" and seen
        seen.clear()
        b = places.basis("충남 천안시", "천안시 두정역 일대", vw)       # 역은 사전이 이미 찾음 → 브이월드를 부르지 않는다
        assert b["label"] == "두정역" and not seen
        b = places.basis("전북 정읍시", "전북 정읍시 도로변", vw)        # 일반 단어만 → 시군구청
        assert b["kind"] == "hall"


def test_tile_validation_and_disk_cache():
    import urllib.request
    with tempfile.TemporaryDirectory() as tmp:
        vw = VWorld({"vworld": {"api_key_env": "X_VW_TEST", "cache": str(Path(tmp) / "c.json"), "tiles": str(Path(tmp) / "tiles")}})
        os.environ["X_VW_TEST"] = "dummy"
        for bad in (("Foo", 14, 1, 1), ("Base", 3, 0, 0), ("Base", 14, 99999, 1), ("Base", 14, -1, 1)):
            try:
                vw.tile(*bad)
            except ValueError:
                pass
            else:
                raise AssertionError(bad)
        fetched = []

        class R:
            def __init__(self, b): self.b = b
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return self.b
        real = urllib.request.urlopen
        urllib.request.urlopen = lambda req, timeout=0: (fetched.append(req.full_url), R(PNG))[1]
        try:
            b, ct = vw.tile("Base", 14, 6434, 13969)
            b2, _ = vw.tile("Base", 14, 6434, 13969)          # 두 번째는 저장해 둔 파일
        finally:
            urllib.request.urlopen = real
        assert ct == "image/png" and b == b2 and len(fetched) == 1 and "/Base/14/6434/13969.png" in fetched[0]


PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 300
HTML = "<!DOCTYPE HTML><html lang=\"ko\"><body>브이월드 서비스 중단 안내 (시스템 점검)</body></html>".encode("utf-8") * 20


def test_tile_maintenance_page_is_not_saved_and_bad_cache_is_refetched():
    """2026-11-27 브이월드 점검 때 안내 웹페이지가 200 으로 와서 지도 조각으로 저장됐다 → 그림이 아니면 저장하지 않고, 이미 저장된 것은 다시 받는다."""
    import urllib.request
    with tempfile.TemporaryDirectory() as tmp:
        vw = VWorld({"vworld": {"api_key_env": "X_VW_TEST", "cache": str(Path(tmp) / "c.json"), "tiles": str(Path(tmp) / "tiles")}})
        os.environ["X_VW_TEST"] = "dummy"

        class R:
            def __init__(self, b): self.b = b
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return self.b
        body = {"b": HTML}
        real = urllib.request.urlopen
        urllib.request.urlopen = lambda req, timeout=0: R(body["b"])
        f = Path(tmp) / "tiles" / "Satellite" / "14" / "13969_6434.jpeg"
        try:
            try:
                vw.tile("Satellite", 14, 6434, 13969)
            except RuntimeError:
                pass
            else:
                raise AssertionError("점검 안내 웹페이지를 지도 조각으로 받아들임")
            assert not f.exists()                                  # 저장하지 않음
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(HTML)                                    # 예전 방식으로 잘못 저장돼 있던 것
            body["b"] = b"\xff\xd8\xff\xe0" + b"j" * 300           # 점검이 끝나 진짜 그림이 옴
            b, ct = vw.tile("Satellite", 14, 6434, 13969)
            assert ct == "image/jpeg" and b[:3] == b"\xff\xd8\xff" and f.read_bytes() == b   # 다시 받아 바꿔 저장
        finally:
            urllib.request.urlopen = real


def test_streams_limits_area_and_thins_points():
    with tempfile.TemporaryDirectory() as tmp:
        vw = _vw(tmp)
        try:
            vw.streams(120.0, 30.0, 131.0, 40.0)
        except ValueError as e:
            assert "범위" in str(e)
        else:
            raise AssertionError("너무 넓은 범위를 막지 못함")
        ring = [[126.0 + i * 0.0001, 35.0 + (i % 7) * 0.0001] for i in range(6000)]
        vw._get = lambda url, params: {"result": {"featureCollection": {"features": [
            {"properties": {"riv_nm": "만경강", "cat_nam": "국가하천"}, "geometry": {"type": "MultiPolygon", "coordinates": [[ring]]}}]}}}
        out = vw.streams(126.0, 35.0, 126.5, 35.5, max_pts=1000)
        assert out[0]["name"] == "만경강" and sum(len(r) for r in out[0]["rings"]) <= 1100      # 점을 솎아 화면으로 보내는 양을 줄인다


def test_gunwi_is_daegu_now_and_admin_names_join_dictionary():
    from app import regions
    r = regions.resolve("대구 군위군")
    assert r["lat"] is not None and r["name"] == "대구 군위군"                                    # 2023 편입 후 이름이 좌표 없이 빠지던 문제
    b = places.basis("대구 군위군", "군위군 효령면")
    assert b["kind"] == "place" and b["label"] == "효령면"


def test_event_region_in_text_beats_reporting_region():
    from app import regions
    assert [m["name"] for m in regions.mentioned("홍천군 두촌면 역내리 두촌교")] == ["강원 홍천군"]
    assert regions.mentioned("고성군 어딘가") == []                                   # 여러 시도에 있는 이름은 시도 없이는 추측하지 않음
    assert [m["name"] for m in regions.mentioned("강원 고성군 토성면")] == ["강원 고성군"]
    b = places.basis("강원 평창군", "홍천군 두촌면 역내리 두촌교")                      # 평창에서 올렸지만 사건은 홍천
    assert b["moved"] and b["region"] == "강원 홍천군" and b["reported"] == "강원 평창군" and b["label"] == "역내리"
    assert "글에 적힌 지역" in b["detail"]
    b = places.basis("강원 평창군", "평창군 대관령면")                                  # 군청에서 43km여도 평창군 안이면 인정
    assert not b["moved"] and b["label"] == "대관령면"
    b = places.basis("강원 평창군", "평창군 홍천군 경계 도로")                          # 제보 지역 이름이 글에도 있으면 그대로
    assert not b["moved"] and b["region"] == "강원 평창군"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
