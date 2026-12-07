"""첨부 처리: 다운로드·보관, 영상 장면 추출(FFmpeg), 재업로드 탐지용 해시."""
import asyncio
import hashlib
import io
import json
import logging
import shutil
import subprocess
import re
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

log = logging.getLogger("media")

try:
    from PIL import Image
except ImportError:  # Pillow 없으면 해시·리사이즈 생략
    Image = None


def _download(url: str, timeout=20) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (jebotalk-alert)", "Referer": "https://weather.naver.com/"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _media_type(data: bytes) -> str:
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:3] == b"GIF":
        return "image/gif"
    return "application/octet-stream"


# ── 제보톡 영상 받기: 제보톡 페이지의 재생창이 쓰는 것과 같은 두 단계 (로그인 불필요) ──
#   1) cbox web_naver_video_play_url_json  (제보 번호 + 첨부 번호 → "vod://서비스:재생키@영상번호?env=real")
#   2) 네이버 동영상 재생 정보 → 해상도별 mp4 주소  → 판독용으로 작은 화질(기본 480P) 하나만 받는다
# 실패하면(네이버가 방식을 바꾼 경우 등) 영상의 대표 사진 한 장으로 판독한다.
CBOX_PLAY = "https://apis.naver.com/commentBox/cbox/web_naver_video_play_url_json.json"
VOD_PLAY = "https://apis.naver.com/rmcnmv/rmcnmv/vod/play/v2.0/"


def _json_get(url: str, referer: str, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; jebotalk-alert/1.0)", "Referer": referer})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        text = r.read().decode("utf-8", "replace")
    return json.loads(text[text.find("{"): text.rfind("}") + 1])


def pick_rendition(videos: list[dict], target_h: int = 480, max_bytes: int = 12_000_000) -> dict | None:
    """해상도별 영상 중 판독에 알맞은 하나: target_h 이하에서 가장 큰 것, 없으면 가장 작은 것. 파일이 max_bytes 를 넘는 것은 제외."""
    ok = [v for v in videos if v.get("source") and (v.get("size") or 0) <= max_bytes]
    if not ok:
        return None
    h = lambda v: int((v.get("encodingOption") or {}).get("height") or 0)
    le = [v for v in ok if h(v) <= target_h]
    return max(le, key=h) if le else min(ok, key=h)


def _vod_list(raw: dict, cfg: dict) -> list[dict]:
    """제보 번호(commentNo)와 첨부 번호(attachmentId)로 해상도별 영상 목록을 받는다. 못 받으면 빈 목록."""
    cno, aid = str((raw or {}).get("commentNo") or ""), str((raw or {}).get("attachmentId") or "")
    if not (cno and aid) or not cfg.get("enabled", True):
        return []
    q = {"pool": cfg.get("pool", "cbox12"), "ticket": cfg.get("ticket", "safety"), "commentNo": cno, "attachmentId": aid, "lang": "ko"}
    play = _json_get(CBOX_PLAY + "?" + urllib.parse.urlencode(q), "https://taco.naver.com/").get("result", {}).get("playUrl", "")
    m = re.match(r"vod://(\d+):([^@]+)@([^?]+)\?env=(\w+)", play)
    if not m:
        log.info("영상 재생 주소를 받지 못함: %s", str(play)[:60])
        return []
    sid, key, vid, env = m.groups()
    info = _json_get(VOD_PLAY + vid + "?" + urllib.parse.urlencode(
        {"key": key, "sid": sid, "devt": "html5_pc", "prv": "N", "aup": "N", "stpb": "N", "cpl": "ko_KR", "providerEnv": env}),
        "https://taco.naver.com/")
    return (info.get("videos") or {}).get("list") or []


def fetch_naver_video(raw: dict, cfg: dict | None = None) -> bytes | None:
    """영상(mp4 바이트)을 판독에 알맞은 작은 화질로 받는다. 못 받으면 None."""
    cfg = cfg or {}
    try:
        v = pick_rendition(_vod_list(raw, cfg), int(cfg.get("max_height", 480)), int(float(cfg.get("max_mb", 12)) * 1e6))
        if not v:
            return None
        data = _download(v["source"], timeout=60)
        return data if len(data) > 1000 and data[4:8] == b"ftyp" else None       # mp4 표지(ftyp)가 있어야 영상으로 인정
    except Exception as e:
        log.warning("영상 받기 실패(대표 사진으로 판독): %s", e)
        return None


def fetch_naver_video_original(raw: dict, cfg: dict | None = None, have_h: int = 0) -> bytes | None:
    """저장(다운로드)용으로 가장 높은 화질 영상을 받는다. 판독용으로 이미 받은 것(높이 have_h)보다 나을 때만. 못 받으면 None."""
    cfg = cfg or {}
    if not cfg.get("keep_original", True):
        return None
    try:
        h = lambda v: int((v.get("encodingOption") or {}).get("height") or 0)
        ok = [v for v in _vod_list(raw, cfg) if v.get("source") and (v.get("size") or 0) <= float(cfg.get("original_max_mb", 200)) * 1e6]
        if not ok:
            return None
        best = max(ok, key=lambda v: (h(v), v.get("size") or 0))
        if h(best) <= have_h:
            return None
        data = _download(best["source"], timeout=300)
        return data if len(data) > 1000 and data[4:8] == b"ftyp" else None
    except Exception as e:
        log.warning("원본 화질 영상 받기 실패(판독용 화질만 보관): %s", e)
        return None


def shrink(data: bytes, max_side=1280) -> tuple[bytes, str]:
    """AI로 보내기 전 크기 축소 (전송량·비용 절감). Pillow 없으면 원본."""
    if Image is None:
        return data, _media_type(data)
    try:
        im = Image.open(io.BytesIO(data)).convert("RGB")
        im.thumbnail((max_side, max_side))
        out = io.BytesIO()
        im.save(out, "JPEG", quality=85)
        return out.getvalue(), "image/jpeg"
    except Exception:
        return data, _media_type(data)


def ahash(data: bytes) -> str | None:
    """8x8 평균 해시. 같은 사진의 재업로드(크기·압축만 다른 경우)를 찾는다."""
    if Image is None:
        return None
    try:
        im = Image.open(io.BytesIO(data)).convert("L").resize((8, 8))
        px = list(im.getdata())
        avg = sum(px) / 64
        return "".join("1" if p > avg else "0" for p in px)
    except Exception:
        return None


def video_frames(path: Path, count=4) -> list[bytes]:
    """영상에서 고르게 count 장면을 JPEG로 뽑는다. FFmpeg 필요."""
    if not shutil.which("ffmpeg"):
        log.warning("ffmpeg 없음: 영상 판독 생략")
        return []
    try:
        probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
                               capture_output=True, text=True, timeout=20)
        dur = float(json.loads(probe.stdout)["format"]["duration"])
    except Exception:
        dur = 4.0
    frames = []
    with tempfile.TemporaryDirectory() as td:
        for i in range(count):
            t = dur * (i + 0.5) / count
            out = Path(td) / f"f{i}.jpg"
            subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.2f}", "-i", str(path), "-frames:v", "1",
                            "-vf", "scale='min(960,iw)':-2", "-y", str(out)], capture_output=True, timeout=30)
            if out.exists():
                frames.append(out.read_bytes())
    return frames


async def prepare(media: list[dict], media_dir: str, max_images: int, video_cfg: dict | None = None) -> tuple[list[dict], list[tuple[bytes, str]], str]:
    """첨부를 받아 보관하고, AI에 보낼 이미지 목록과 첨부 설명을 만든다.
    media 원소: {"url"} (수집) 또는 {"path"} (수동 업로드), "kind": image|video
    """
    stored, images, desc = [], [], []
    for m in media:
        try:
            if m.get("path"):
                data = Path(m["path"]).read_bytes()
            else:
                data = await asyncio.to_thread(_download, m["url"])
        except Exception as e:
            log.warning("첨부 다운로드 실패 %s: %s", m.get("url"), e)
            stored.append({**m, "error": str(e)})
            continue
        thumb = None
        if m.get("kind") == "video" and _media_type(data).startswith("image/") and (m.get("raw") or {}).get("attachmentId"):
            real = await asyncio.to_thread(fetch_naver_video, m["raw"], video_cfg)      # 대표 사진만 받았으면 실제 영상을 받아 본다
            if real:
                thumb, data = data, real
        sha = hashlib.sha256(data).hexdigest()
        if m.get("kind") == "video" and _media_type(data).startswith("image/"):
            # 영상 파일이 아니라 영상의 대표 사진(썸네일)만 받은 경우: 그 한 장을 '영상의 대표 장면'으로 판독한다
            small, mt = shrink(data)
            ipath = Path(media_dir) / f"{sha}.jpg"
            ipath.write_bytes(small)
            stored.append({"kind": "video", "file": ipath.name, "frames": [ipath.name], "thumb_only": True, "sha256": sha,
                           "ahash": ahash(data), "url": m.get("url"), **({"raw": m["raw"]} if m.get("raw") else {})})
            images.append((small, mt))
            desc.append("동영상의 대표 장면 사진 1장(영상 파일 자체는 받지 못함: 한 장면만 보고 판단)")
            continue
        if m.get("kind") == "video":
            vpath = Path(media_dir) / f"{sha}.mp4"
            vpath.write_bytes(data)
            orig_name = None
            if thumb and m.get("raw"):                                 # 실제 영상을 받은 경우: 저장용 원본 화질도 따로 보관
                big = await asyncio.to_thread(fetch_naver_video_original, m["raw"], video_cfg, int((video_cfg or {}).get("max_height", 480)))
                if big:
                    orig_name = f"{sha}_orig.mp4"
                    (Path(media_dir) / orig_name).write_bytes(big)
            frames = await asyncio.to_thread(video_frames, vpath, 4)
            if not frames and thumb:                                  # 장면을 못 뽑았으면(FFmpeg 문제 등) 대표 사진으로
                small, mt = shrink(thumb)
                fp = Path(media_dir) / f"{sha}_f0.jpg"
                fp.write_bytes(small)
                stored.append({"kind": "video", "file": vpath.name, "frames": [fp.name], "thumb_only": True, "sha256": sha, "ahash": ahash(thumb),
                               "url": m.get("url"), **({"raw": m["raw"]} if m.get("raw") else {})})
                images.append((small, mt))
                desc.append("동영상의 대표 장면 사진 1장(영상에서 장면을 뽑지 못함: 한 장면만 보고 판단)")
                continue
            fpaths = []
            for i, fb in enumerate(frames):
                fp = Path(media_dir) / f"{sha}_f{i}.jpg"
                fp.write_bytes(fb)
                fpaths.append(fp.name)
                images.append((fb, "image/jpeg"))
            stored.append({"kind": "video", "file": vpath.name, "frames": fpaths, "sha256": sha, "url": m.get("url"),
                           **({"orig": orig_name} if orig_name else {}),
                           **({"ahash": ahash(thumb)} if thumb and ahash(thumb) else {}), **({"raw": m["raw"]} if m.get("raw") else {})})
            desc.append(f"동영상(시간 순 장면 {len(frames)}컷)" if frames else "동영상(장면 추출 실패)")
        else:
            small, mt = shrink(data)
            ipath = Path(media_dir) / f"{sha}.jpg"
            ipath.write_bytes(small)
            orig = None
            if small != data and _media_type(data).startswith("image/"):      # 화면·AI용은 줄인 사진이라, 저장(다운로드)용 원본을 따로 둔다
                orig = f"{sha}_orig" + {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}.get(_media_type(data), ".jpg")
                (Path(media_dir) / orig).write_bytes(data)
            stored.append({"kind": "image", "file": ipath.name, "sha256": sha, "ahash": ahash(data), "url": m.get("url"), **({"orig": orig} if orig else {})})
            images.append((small, mt))
            desc.append("사진 1장")
    return stored, images[:max_images], ", ".join(desc)
