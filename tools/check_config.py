"""설정 파일 비교: 새 버전의 기본 설정(config.default.yaml)에는 있는데 이 PC의 config.yaml 에는 없는 항목을 알려 준다.

    python tools/check_config.py

업데이트 묶음을 풀어도 이 PC의 config.yaml 은 덮어쓰지 않는다 (PC마다 다른 값이 있기 때문). 새로 생긴 설정이 있는지 이 도구로 확인한다.
없는 항목은 기본 설정의 값으로 동작하는 경우가 많지만, 어떤 값인지 확인하고 필요하면 config.yaml 에 옮겨 적는다.
"""
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def missing(default, local, path=""):
    out = []
    if isinstance(default, dict):
        for k, v in default.items():
            p = f"{path}.{k}" if path else str(k)
            if not isinstance(local, dict) or k not in local:
                out.append((p, v))
            else:
                out += missing(v, local[k], p)
    return out


def different(default, local, path=""):
    out = []
    if isinstance(default, dict) and isinstance(local, dict):
        for k, v in default.items():
            if k in local:
                p = f"{path}.{k}" if path else str(k)
                out += different(v, local[k], p)
    elif default != local:
        out.append((path, default, local))
    return out


if __name__ == "__main__":
    d, l = ROOT / "config.default.yaml", ROOT / "config.yaml"
    if not d.exists() or not l.exists():
        sys.exit("config.default.yaml 과 config.yaml 이 둘 다 있어야 비교할 수 있습니다.")
    dv, lv = yaml.safe_load(d.read_text(encoding="utf-8")), yaml.safe_load(l.read_text(encoding="utf-8"))
    miss = missing(dv, lv)
    diff = different(dv, lv)
    print(f"새 기본 설정에는 있는데 이 PC 설정에 없는 항목: {len(miss)}개")
    for p, v in miss:
        print(f"  + {p}: {str(v)[:80]}")
    print(f"\n값이 다른 항목(이 PC에서 일부러 바꾼 것일 수 있음): {len(diff)}개")
    for p, dd, ll in diff[:40]:
        print(f"  ~ {p}: 기본 {str(dd)[:40]} / 이 PC {str(ll)[:40]}")
