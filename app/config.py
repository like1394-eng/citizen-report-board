"""설정 로드. config.yaml 을 읽고 JEBO_CONFIG 환경변수로 다른 파일을 지정할 수 있다."""
import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def load_config(path: str | None = None) -> dict:
    p = Path(path or os.environ.get("JEBO_CONFIG", ROOT / "config.yaml"))
    with open(p, encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    # 상대 경로는 프로젝트 루트 기준
    for key in ("database", "media_dir"):
        if key in cfg and not os.path.isabs(cfg[key]):
            cfg[key] = str(ROOT / cfg[key])
    Path(cfg["media_dir"]).mkdir(parents=True, exist_ok=True)
    Path(cfg["database"]).parent.mkdir(parents=True, exist_ok=True)
    return cfg
