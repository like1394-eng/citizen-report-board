"""관측지점정보 CSV 변환 시험.
    python tests/test_stations_import.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.stations_import import build, decode  # noqa: E402

HEAD = "지점,시작일,종료일,지점명,지점주소,관리관서,위도,경도,노장해발고도(m),기압계(관측장비지상높이(m)),기온계(관측장비지상높이(m)),풍속계(관측장비지상높이(m)),강우계(관측장비지상높이(m))"


def csv_bytes(*lines) -> bytes:
    # 실제 파일처럼: 첫 줄은 비어 있고, 중간에도 빈 줄, 한글 인코딩 CP949
    return ("\r\n" + HEAD + "\r\n\r\n" + "\r\n".join(lines) + "\r\n").encode("cp949")


def test_decodes_cp949_and_utf8():
    assert "지점" in decode(csv_bytes("1,2000-01-01,,가,,,37,127,,,,,"))
    assert "지점명" in decode(("﻿" + HEAD).encode("utf-8"))


def test_only_current_south_rows_and_latest_start():
    raw = csv_bytes(
        "90,1968-01-01,,속초,,속초기상대,38.2509,128.5647,,,,,1.4",         # 현재 운영, 위치 같음
        "90,2006-12-08,,속초,,강릉,38.2509,128.5647,,,,,",                  # 같은 지점의 다른 줄 (더 늦은 시작일)
        "450,2011-08-19,,주교,,,37.1000,127.0000,,,,,",                      # 이동한 지점: 이전 위치
        "450,2021-05-04,,주교,,,37.1500,127.0600,,,,,",                      # 이동한 지점: 최신 위치 → 이것을 써야 함
        "100,1971-07-15,2006-11-07,대관령,,,37.6869,128.7587,,,,,",          # 종료됨 → 제외
        "3,1900-01-01,,선봉,,,42.3167,130.4000,,,,,",                        # 북한 → 제외
        "777,2010-01-01,,위치없음,,,,,,,,,",                                 # 위경도 없음 → 제외
        "888,2010-01-01,,바다밖,,,0,0,,,,,",                                 # 범위 밖 → 제외
    )
    out, st = build(raw)
    by = {s["stn"]: s for s in out}
    assert set(by) == {90, 450}
    assert by[450]["lat"] == 37.15 and by[450]["lon"] == 127.06 and by[450]["name"] == "주교"   # 최신 시작일 줄
    assert by[90]["name"] == "속초" and (by[90]["lat"], by[90]["lon"]) == (38.2509, 128.5647)
    assert st["moved_over_1km"] == 1                                         # 주교만 위치가 1km 넘게 다름
    assert st["stations"] == 6                                               # 90, 450, 100, 3, 777, 888


def test_only_ids_filters_to_aws_stations():
    raw = csv_bytes("90,1968-01-01,,속초,,,38.25,128.56,,,,,", "108,1900-01-01,,서울,,,37.57,126.96,,,,,", "999,1900-01-01,,다른망,,,36.0,128.0,,,,,")
    out, _ = build(raw, only_ids={90, 108, 42})
    assert [s["stn"] for s in out] == [90, 108]                              # 42 는 파일에 없어도 오류가 아님


def test_address_is_kept_and_filled_from_other_rows_and_files():
    from app.stations_import import merge
    raw_a = csv_bytes(
        "90,1968-01-01,,속초,강원도 속초시 조양동,,38.25,128.56,,,,,",           # 선택된 줄에 주소 있음
        "93,2016-10-01,,북춘천,,,37.9474,127.7544,,,,,",                         # 최신 줄에 주소 없음
        "93,2016-09-30,,북춘천,강원도 춘천시 신북읍,,37.9475,127.7547,,,,,",     # → 다른 현재 줄의 주소로 채움
        "100,2006-11-07,,대관령,,,37.67,128.71,,,,,",                            # 주소가 어디에도 없음
    )
    raw_b = csv_bytes("100,2006-11-07,,대관령(B),강원도 평창군 대관령면,,37.99,128.99,,,,,",   # 위치가 다름: 앞 파일이 우선이어야 함
                      "108,2010-08-16,,서울,서울특별시 종로구 송월동,,37.57,126.96,,,,,")
    a, _ = build(raw_a)
    b, _ = build(raw_b)
    by = {s["stn"]: s for s in a}
    assert by[90]["address"] == "강원도 속초시 조양동"
    assert by[93]["address"] == "강원도 춘천시 신북읍" and by[93]["lat"] == 37.9474   # 좌표는 최신 줄, 주소는 다른 줄에서
    assert by[100]["address"] == ""
    m = {s["stn"]: s for s in merge(a, b)}
    assert m[100]["address"] == "강원도 평창군 대관령면" and (m[100]["lat"], m[100]["name"]) == (37.67, "대관령")   # 주소만 B 에서, 위치·이름은 A
    assert m[108]["address"] == "서울특별시 종로구 송월동"                                                       # B 에만 있는 지점도 포함
    assert sorted(m) == [90, 93, 100, 108]


def test_clear_error_for_wrong_file():
    for bad, word in [(b"", "비어"), ("a,b,c\r\n1,2,3\r\n".encode("utf-8"), "필요한 열")]:
        try:
            build(bad)
            assert False
        except ValueError as e:
            assert word in str(e)


def test_matches_known_document_coordinates():
    """문서에서 위경도를 확인한 지점(app/aws_stations_seed.csv)의 좌표와 같은 곳을 가리키는지: 같은 형식의 줄로 재현."""
    import csv
    seed = list(csv.DictReader(open(Path(__file__).resolve().parent.parent / "app" / "aws_stations_seed.csv", encoding="utf-8")))
    raw = csv_bytes(*[f"{r['stn']},2000-01-01,,{r['name'] or '이름없음'},,,{r['lat']},{r['lon']},,,,," for r in seed])
    out, _ = build(raw)
    assert len(out) == len(seed) and {s["stn"] for s in out} == {int(r["stn"]) for r in seed}


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
