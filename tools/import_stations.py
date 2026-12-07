"""기상청 관측지점정보 CSV 로 AWS 관측소 위치 목록(data/aws_stations.csv)을 만든다.

    python tools/import_stations.py "C:/.../META_관측지점정보_A.csv"
    python tools/import_stations.py A.csv B.csv        # 여러 파일: 위치는 앞 파일 우선, 주소는 비어 있으면 뒤 파일에서 채움
    python tools/import_stations.py A.csv --all        # 기상청 AWS 응답과 대조하지 않고 남한의 모든 현재 지점을 저장

기본 동작: 환경변수 KMA_HUB_KEY 로 AWS 매분자료를 한 번 받아 응답에 나오는 지점번호만 남긴다 (키가 없으면 --all 과 같음).
결과 열: stn, lat, lon, name, address.  만든 뒤 서버를 다시 켜야 적용된다.
되돌리려면 data/aws_stations.csv 를 지운다 (기본 33곳 목록으로 돌아간다).
"""
import argparse
import csv
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.stations_import import build, merge  # noqa: E402
from app.weather import parse_aws  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def aws_ids() -> set[int] | None:
    key = urllib.parse.unquote(os.environ.get("KMA_HUB_KEY", ""))
    if not key:
        return None
    tm = (datetime.now(timezone(timedelta(hours=9))) - timedelta(minutes=4)).strftime("%Y%m%d%H%M")
    url = "https://apihub.kma.go.kr/api/typ01/cgi-bin/url/nph-aws2_min?" + urllib.parse.urlencode(
        {"tm2": tm, "stn": 0, "disp": 1, "help": 0, "authKey": key})
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "jebotalk-alert"}), timeout=30) as r:
        return set(parse_aws(r.read().decode("utf-8", "ignore")))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("csv_files", nargs="+")
    ap.add_argument("--out", default=str(ROOT / "data" / "aws_stations.csv"))
    ap.add_argument("--all", action="store_true")
    a = ap.parse_args()
    ids = None if a.all else aws_ids()
    print("AWS 응답과 대조:", f"{len(ids)}곳" if ids is not None else "하지 않음 (남한의 모든 현재 지점 저장)")
    results = []
    for f in a.csv_files:
        stations, st = build(Path(f).read_bytes(), ids)
        results.append(stations)
        print(f"- {Path(f).name}: {st['data_rows']}줄, 지점번호 {st['stations']}개 → 위치 {len(stations)}곳 "
              f"(주소 있음 {sum(1 for s in stations if s['address'])}곳, 1km 넘게 이동한 지점 {st['moved_over_1km']}곳)")
    stations = merge(*results)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["stn", "lat", "lon", "name", "address"])
        for s in stations:
            w.writerow([s["stn"], s["lat"], s["lon"], s["name"], s["address"]])
    print(f"합친 결과: 위치 {len(stations)}곳 (주소 있음 {sum(1 for s in stations if s['address'])}곳) → {out}")
    if ids is not None:
        miss = sorted(ids - {s["stn"] for s in stations})
        print(f"AWS 응답 중 위치를 못 찾은 {len(miss)}곳: {miss[:20]}{' …' if len(miss) > 20 else ''}")


if __name__ == "__main__":
    main()
