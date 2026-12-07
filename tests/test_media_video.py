"""영상 첨부: 제보톡이 영상 대신 대표 사진(썸네일)만 줄 때도 그 한 장을 판독에 쓰고, 원래 첨부 정보를 남긴다."""
import asyncio
import io
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app.analyzer.media as mdl  # noqa: E402
from app.analyzer.media import pick_rendition, prepare  # noqa: E402
from app.collector.mapping import to_report  # noqa: E402

FIELDS = {"id": "commentNo", "text": "contents", "posted_at": "regTime", "region": "metaInfo.description",
          "media": "attachmentList", "media_url": "imageUrl", "media_type": "type"}


def jpeg_bytes():
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (40, 30), (90, 120, 200)).save(b, "JPEG")
    return b.getvalue()


def test_mapping_keeps_raw_video_attachment():
    item = {"commentNo": 1, "contents": "현재 보문단지", "regTime": "2026-10-20T10:00:00+0900", "metaInfo": {"description": "경북 경주시"},
            "attachmentList": [{"type": "VIDEO", "imageUrl": "https://video-phinf.pstatic.net/x_03.jpg", "videoId": "abc", "nested": {"a": 1}},
                               {"type": "IMAGE", "imageUrl": "https://phinf/x.jpg"}]}
    rep = to_report(item, FIELDS)
    v, i = rep["media"]
    assert v["kind"] == "video" and v["raw"]["videoId"] == "abc" and "nested" not in v["raw"]   # 단순 값만 남김
    assert v["raw"]["commentNo"] == "1"                                                          # 영상 주소를 물을 때 쓸 제보 번호
    assert i["kind"] == "image" and "raw" not in i


def test_video_thumbnail_is_judged_as_one_scene():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "thumb.mp4"
        p.write_bytes(jpeg_bytes())                                  # 이름은 영상이지만 내용은 jpg (제보톡 썸네일과 같은 경우)
        stored, images, desc = asyncio.run(prepare([{"path": str(p), "kind": "video", "raw": {"videoId": "abc"}}], td, 4))
        assert len(images) == 1 and images[0][1] == "image/jpeg"
        assert stored[0]["thumb_only"] and stored[0]["frames"] == [stored[0]["file"]] and stored[0]["raw"]["videoId"] == "abc"
        assert "대표 장면" in desc


def test_pick_rendition_prefers_480_and_skips_huge_files():
    v = lambda h, size: {"source": f"u{h}", "size": size, "encodingOption": {"height": h}}
    vids = [v(270, 8e5), v(480, 2e6), v(720, 4e6), v(1080, 7e6)]
    assert pick_rendition(vids)["source"] == "u480"                                   # 480 이하 중 가장 큰 것
    assert pick_rendition([v(720, 4e6), v(1080, 7e6)])["source"] == "u720"            # 480 이하가 없으면 가장 작은 것
    assert pick_rendition([v(480, 50e6)], 480, 12_000_000) is None                    # 너무 큰 파일은 받지 않음
    assert pick_rendition([]) is None


def test_real_video_is_used_and_failure_falls_back_to_thumbnail():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "t.jpg"
        p.write_bytes(jpeg_bytes())
        item = {"path": str(p), "kind": "video", "raw": {"attachmentId": "9", "commentNo": "8"}}
        real_fetch, real_frames = mdl.fetch_naver_video, mdl.video_frames
        try:
            # 1) 실제 영상 받기 성공 + 장면 4컷
            mdl.fetch_naver_video = lambda raw, cfg=None: b"\x00\x00\x00ftypmp42" + b"0" * 2000
            mdl.video_frames = lambda path, count=4: [jpeg_bytes()] * 4
            stored, images, desc = asyncio.run(prepare([dict(item)], td, 4))
            assert len(images) == 4 and "장면 4컷" in desc and not stored[0].get("thumb_only") and stored[0].get("ahash")
            # 2) 영상 받기 실패 → 대표 사진 한 장
            mdl.fetch_naver_video = lambda raw, cfg=None: None
            stored, images, desc = asyncio.run(prepare([dict(item)], td, 4))
            assert len(images) == 1 and stored[0]["thumb_only"] and "대표 장면" in desc
            # 3) 영상은 받았지만 장면을 못 뽑음 → 대표 사진 한 장
            mdl.fetch_naver_video = lambda raw, cfg=None: b"\x00\x00\x00ftypmp42" + b"0" * 2000
            mdl.video_frames = lambda path, count=4: []
            stored, images, desc = asyncio.run(prepare([dict(item)], td, 4))
            assert len(images) == 1 and stored[0]["thumb_only"]
        finally:
            mdl.fetch_naver_video, mdl.video_frames = real_fetch, real_frames


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
