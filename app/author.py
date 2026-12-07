"""제보 작성자 식별 값을 '누구인지는 알 수 없고 같은 사람인지만 알 수 있는' 값으로 바꾼다.

제보톡이 주는 작성자 코드(userIdNo)는 계정과 연결되는 정보라서 그대로 저장하지 않는다.
이 설치에서만 쓰는 비밀 값(salt)을 섞어 해시한 앞부분만 저장한다.
  - 같은 작성자 → 항상 같은 값 (반복 제보를 한 사람으로 세는 데 쓴다)
  - 값만으로 원래 코드를 되돌릴 수 없다 (salt 파일이 없으면 다른 PC에서 같은 값을 만들 수도 없다)
salt 파일(data/author_salt.txt)을 지우면 이후 제보는 이전 제보와 같은 사람인지 비교되지 않는다.
"""
import hashlib
import secrets
from pathlib import Path

_CACHE: dict[str, bytes] = {}


def _salt(db_path: str) -> bytes:
    p = Path(db_path).resolve().parent / "author_salt.txt"
    key = str(p)
    if key not in _CACHE:
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(secrets.token_hex(32), encoding="utf-8")
        _CACHE[key] = p.read_text(encoding="utf-8").strip().encode()
    return _CACHE[key]


def anonymize(raw, db_path: str) -> str | None:
    """작성자 원본 코드 → 되돌릴 수 없는 짧은 값. 코드가 없거나 비었으면 None (그 제보는 건마다 별개로 센다)."""
    raw = ("" if raw is None else str(raw)).strip()
    if not raw or raw.lower() in ("none", "null"):
        return None
    return hashlib.sha256(_salt(db_path) + raw.encode("utf-8")).hexdigest()[:16]
