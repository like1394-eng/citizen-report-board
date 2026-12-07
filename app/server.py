"""웹 서버: 상황판 페이지와 API.

GET  /                 상황판
GET  /api/state        현재 상태 (지역 점수, 최근 제보, 수집·판독 상태)
GET  /api/stream       실시간 상태 (Server-Sent Events)
GET  /demo             모의 상황 시연 화면 (가상 제보, 운영 기록 없음)  /  GET /api/demo  시연 자료
POST /api/reports      수동 제보 등록 (multipart: region, text, minutes_ago, files[])
POST /api/decisions    관리자 판정 {"region", "decision": issued|dismissed|reset, "by_user"}
POST /api/incidents    사회재난 사건 표시 {"key", "status": 확인중|사실|오보|종료|삭제|reset, "memo"}
POST /api/feedback     판독이 틀린 제보 표시 {"id", "label": 놓침|오탐|등급오류|reset, "note"}
POST /api/analyzer     판독 모드 변경 {"mode": external|local|hybrid|rules}
GET  /api/regions      시군구 이름 목록
GET  /api/weather      레이더·강우 요약 (지역별 레이더 강도, 관측소별 강수, 갱신 상태)
GET  /api/radar.png    레이더 영상 (상황판 지도 좌표계로 변환한 반투명 PNG)
GET  /api/radar/<관측시각>.png   재생용 지난 레이더 (최근 1시간, /api/weather 의 radar_frames 목록)
GET  /api/report/<번호>/download   제보 한 건의 사진·영상 저장 (여러 개면 zip)
GET  /api/media.zip?region=&minutes=60   최근 제보의 사진·영상 한꺼번에 저장 (zip)
POST /api/close_dashboard   서버 PC의 전체화면 상황판 창 닫기 (서버 PC 자신에서 온 요청만)
POST /api/minimize_dashboard   서버 PC의 전체화면 상황판 창을 작업표시줄로 내리기 (같은 조건)
GET  /media/<file>   보관된 사진·영상 장면
GET  /api/cctv/near?region=&place=[&lat=&lon=]   그 지역 근처 도로 CCTV (가까운 순, 장소 이름이 맞는 카메라 먼저)
GET  /api/weather/link?region=&place=   그 장소의 날씨누리(기상청) 동네 날씨 화면 주소 (가장 가까운 행정동, 실패하면 첫 화면)
GET  /api/building?region=&place=   그 장소(주소·건물 이름)의 건축물대장 표제부 요약 (app/building.py, 동 이름·역 기준이면 state=vague)
GET  /api/vw/tile/<Base|Satellite|Hybrid|midnight>/<z>/<y>/<x>   브이월드 배경지도 타일 (서버가 대신 받아 저장, 키는 화면에 안 나감)
GET  /api/vw/streams?bbox=   보이는 범위의 하천망 (한강홍수통제소, 브이월드)
GET  /api/cctv/points   지도 레이어용 전국 도로 CCTV 위치 목록
GET  /api/cctv/<id>/stream[?fresh=1]   그 CCTV 의 실시간 영상 주소 (2시간 유효, 50분 재사용. fresh=1 이면 새로 받음)
GET  /static/cctv_view.html?id=&name=   CCTV 한 대를 띄우는 새 창 (끊기거나 주소가 만료되기 전에 알아서 다시 연결)
"""
import asyncio
import contextlib
import time
import uuid
from pathlib import Path

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import kma_dong, places, regions
from .config import load_config
from .incidents import STATUSES
from .scoring import LEVELS
from .service import Service

FEEDBACK_LABELS = ("놓침", "오탐", "등급오류")   # 재난인데 아니라고 함 / 재난 아닌데 재난으로 봄 / 재난은 맞지만 유형·심각도가 틀림

STATIC = Path(__file__).parent / "static"


def create_app(cfg: dict | None = None) -> Starlette:
    cfg = cfg or load_config()
    svc: Service | None = None

    @contextlib.asynccontextmanager
    async def lifespan(app):
        nonlocal svc
        svc = Service(cfg)
        app.state.svc = svc
        await svc.start()
        yield
        await svc.stop()

    async def index(request):
        # 화면 코드는 새로 받아도 style.css 는 브라우저가 예전 것을 저장해 두고 쓰는 일이 있다 (새 기능이 안 보이는 원인).
        # 스타일 주소에 파일 수정 시각을 붙여, 바뀌면 항상 새 파일을 받게 한다.
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        ver = int(max((STATIC / n).stat().st_mtime for n in ("index.html", "style.css")))
        html = html.replace('href="/static/style.css"', f'href="/static/style.css?v={ver}"')
        return HTMLResponse(html, headers={"Cache-Control": "no-cache"})

    async def state(request):
        return JSONResponse(svc.state())

    async def stream(request: Request):
        q: asyncio.Queue = asyncio.Queue()
        svc.subscribers.add(q)
        svc.notify()

        async def gen():
            try:
                yield "retry: 3000\n\n"
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        payload = await asyncio.wait_for(q.get(), timeout=15)
                        yield f"data: {payload}\n\n"
                    except asyncio.TimeoutError:
                        yield "event: ping\ndata: 1\n\n"  # 연결 유지 (화면이 서버 생존을 확인하는 신호이기도 하다)
            finally:
                svc.subscribers.discard(q)

        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    async def add_report(request: Request):
        form = await request.form()
        text = str(form.get("text") or "").strip()
        region = str(form.get("region") or "").strip()
        files = [f for f in form.getlist("files") if getattr(f, "filename", "")]
        if not region:
            return JSONResponse({"error": "제보 위치(시군구)를 고르세요."}, status_code=400)
        if not text and not files:
            return JSONResponse({"error": "제보 글을 쓰거나 사진·동영상을 첨부하세요."}, status_code=400)
        media = []
        for f in files[:4]:
            data = await f.read()
            kind = "video" if (f.content_type or "").startswith("video/") else "image"
            p = Path(cfg["media_dir"]) / f"upload_{uuid.uuid4().hex}"
            p.write_bytes(data)
            media.append({"path": str(p), "kind": kind})
        minutes = float(form.get("minutes_ago") or 0)
        rid = await svc.on_report({"source_id": f"manual-{uuid.uuid4().hex}", "region_raw": region, "text": text,
                                   "posted_at": time.time() * 1000 - minutes * 60000, "media": media}, origin="manual")
        return JSONResponse({"id": rid})

    async def decide(request: Request):
        body = await request.json()
        region, decision = body.get("region"), body.get("decision")
        if decision not in ("issued", "dismissed", "reset") or not region:
            return JSONResponse({"error": "region 과 decision(issued|dismissed|reset)이 필요합니다."}, status_code=400)
        s = next((x for x in svc.state()["scores"] if x["name"] == region), None)
        svc.db.add_decision({"region": region, "decision": decision, "score": s["score"] if s else None,
                             "level": s["level"] if s else None, "by_user": body.get("by_user", ""),
                             "evidence": s["report_ids"] if s else []})
        svc.notify()
        return JSONResponse({"ok": True, "level": LEVELS[s["level"]] if s else None})

    async def mark_incident(request: Request):
        body = await request.json()
        status = body.get("status")
        try:
            key = int(body.get("key"))
        except (TypeError, ValueError):
            key = None
        if key is None or status not in (*STATUSES, "reset"):
            return JSONResponse({"error": "key 와 status(확인중|사실|오보|종료|삭제|reset)가 필요합니다."}, status_code=400)
        svc.db.add_incident_mark(key, status, str(body.get("memo") or "")[:300], str(body.get("by_user") or ""))
        svc.notify()
        return JSONResponse({"ok": True})

    async def feedback(request: Request):
        body = await request.json()
        try:
            rid = int(body.get("id"))
        except (TypeError, ValueError):
            rid = None
        label = body.get("label")
        if rid is None or label not in (*FEEDBACK_LABELS, "reset") or not svc.db.get_report(rid):
            return JSONResponse({"error": "id 와 label(놓침|오탐|등급오류|reset)이 필요합니다."}, status_code=400)
        svc.db.add_feedback(rid, label, str(body.get("note") or "")[:300], str(body.get("by_user") or ""))
        svc.notify()
        return JSONResponse({"ok": True})

    async def set_analyzer(request: Request):
        body = await request.json()
        try:
            svc.analyzer.set_mode(body.get("mode", ""))
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        svc.notify()
        return JSONResponse(svc.analyzer.describe())

    async def demo_page(request):
        html = (STATIC / "demo.html").read_text(encoding="utf-8")
        ver = int(max((STATIC / n).stat().st_mtime for n in ("demo.html", "style.css")))
        return HTMLResponse(html.replace('href="/static/style.css"', f'href="/static/style.css?v={ver}"'), headers={"Cache-Control": "no-cache"})

    async def demo_data(request):
        """모의 상황 시연 자료: 가상 제보를 메모리에서만 계산한다 (운영 DB를 건드리지 않음)."""
        from .simulate import demo_payload
        return JSONResponse(demo_payload(svc.cfg), headers={"Cache-Control": "no-cache"})

    async def region_names(request):
        return JSONResponse(regions.all_names())

    async def weather(request):
        return JSONResponse(svc.weather.summary())

    # ── 도로 CCTV (app/cctv.py) ──
    async def cctv_near(request):
        q, c = request.query_params, svc.cctv
        region, place = q.get("region", ""), q.get("place", "")
        try:            # 지도에서 카메라를 눌렀을 때: 그 카메라 위치가 기준
            lat, lon = float(q.get("lat")), float(q.get("lon"))
            base = {"lat": lat, "lon": lon, "label": q.get("label") or "누른 카메라", "kind": "camera", "detail": "지도에서 누른 카메라"}
        except (TypeError, ValueError):   # 제보 장소(읍면동·리·역) → 시군구청 → 시군구 경계 중심 (app/places.py)
            base = await asyncio.to_thread(places.basis, region, place, svc.vworld)
        if not base:
            return JSONResponse({"cams": [], "status": c.summary(), "error": "지역 위치를 알 수 없습니다"})
        try:
            n = max(1, min(30, int(q.get("n") or 0))) or None
        except ValueError:
            n = None
        # 같은 지명이 여러 곳이라(고잔동·고잔리) 카메라 '이름 일치'는 사건 시군구 안이거나 기준점 가까이일 때만 앞으로 (app/cctv.rank)
        area = places.area_check(base.get("region") or region)
        precise = base.get("kind") in ("place", "camera")
        return JSONResponse({"cams": c.near(base["lat"], base["lon"], region, place, n, area, precise), "basis": base, "status": c.summary()})

    # ── 날씨누리 바로가기: CCTV 와 같은 기준점(제보 장소 → 시군구청)의 가장 가까운 행정동 날씨 화면 (app/kma_dong.py) ──
    async def weather_link(request):
        q = request.query_params
        base = await asyncio.to_thread(places.basis, q.get("region", ""), q.get("place", ""), svc.vworld)
        return JSONResponse(await asyncio.to_thread(kma_dong.link, base))

    # ── 건물 정보: 제보에 적힌 주소·건물 이름 → 필지 → 건축물대장 표제부 한 줄 (app/building.py). 사건 카드가 화면에 나올 때 부른다 ──
    async def building_info(request):
        q = request.query_params
        base = await asyncio.to_thread(places.basis, q.get("region", ""), q.get("place", ""), svc.vworld)
        return JSONResponse(await asyncio.to_thread(svc.building.for_basis, base, svc.vworld))

    # ── 브이월드 배경지도·하천망 (지역 상세 지도 창, app/vworld.py) ──
    async def vw_tile(request):
        p = request.path_params
        try:
            b, ct = await asyncio.to_thread(svc.vworld.tile, p["layer"], p["z"], p["y"], p["x"])
        except ValueError as e:
            return Response(str(e), status_code=400)
        except Exception as e:  # noqa: BLE001
            return Response(str(e), status_code=503)
        return Response(b, media_type=ct, headers={"Cache-Control": "public, max-age=604800"})

    async def vw_streams(request):
        try:
            minx, miny, maxx, maxy = (float(v) for v in request.query_params.get("bbox", "").split(","))
            d = await asyncio.to_thread(svc.vworld.streams, minx, miny, maxx, maxy)
        except ValueError as e:
            return JSONResponse({"error": str(e) if "범위" in str(e) else "bbox=최소경도,최소위도,최대경도,최대위도 가 필요합니다"}, status_code=400)
        except Exception as e:  # noqa: BLE001
            return JSONResponse({"error": str(e)}, status_code=503)
        return JSONResponse({"streams": d})

    async def cctv_points(request):
        return JSONResponse({"cams": svc.cctv.points(), "updated_at": svc.cctv.updated_at})

    async def cctv_stream(request):
        try:
            d = await asyncio.to_thread(svc.cctv.stream, request.path_params["cid"], request.query_params.get("fresh") == "1")
        except KeyError as e:
            return JSONResponse({"error": str(e.args[0])}, status_code=404)
        except Exception as e:  # noqa: BLE001 — 인증키·한도·ITS 오류를 화면에 그대로 보여 준다
            return JSONResponse({"error": str(e)}, status_code=503)
        return JSONResponse(d, headers={"Cache-Control": "no-store"})

    async def radar_frame(request):
        # 재생용 지난 레이더: 관측 시각이 정해진 그림은 바뀌지 않으므로 브라우저가 오래 저장해도 된다
        png = svc.weather.png_for(request.path_params["obs"])
        if not png:
            return Response("그 시각의 레이더 영상이 없습니다", status_code=404)
        return Response(png, media_type="image/png", headers={"Cache-Control": "public, max-age=7200, immutable"})

    def media_files(r: dict) -> list[tuple[Path, str]]:
        """제보 한 건의 저장용 파일 목록: (실제 파일, 저장 이름). 사진은 원본(있으면), 영상은 mp4. 영상 파일을 못 받은 경우엔 대표 장면 사진."""
        base = Path(cfg["media_dir"])
        out, n = [], 0
        for m in r.get("media") or []:
            name = m.get("orig") or m.get("file")
            if not name or not (base / name).is_file():
                continue
            n += 1
            ext = Path(name).suffix or ".jpg"
            tag = "영상" if m.get("kind") == "video" and ext == ".mp4" else "사진"
            when = time.strftime("%m%d_%H%M", time.localtime((r.get("posted_at") or 0) / 1000))
            out.append((base / name, f"{when}_{r.get('region') or r.get('region_raw') or '미상'}_제보{r['id']}_{tag}{n}{ext}".replace("/", "-").replace(" ", "")))
        return out

    def file_response(files: list[tuple[Path, str]], zip_name: str):
        import io
        import urllib.parse
        import zipfile
        if not files:
            return Response("저장할 사진·영상이 없습니다", status_code=404)
        if len(files) == 1:
            p, name = files[0]
            data, fname = p.read_bytes(), name
            ctype = {".mp4": "video/mp4", ".png": "image/png", ".webp": "image/webp", ".gif": "image/gif"}.get(p.suffix, "image/jpeg")
        else:
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:       # 사진·영상은 이미 압축돼 있어 그대로 묶는다
                for p, name in files:
                    z.write(p, name)
            data, fname, ctype = buf.getvalue(), zip_name, "application/zip"
        return Response(data, media_type=ctype, headers={
            "Content-Disposition": "attachment; filename*=UTF-8''" + urllib.parse.quote(fname), "Cache-Control": "no-store"})

    async def report_download(request):
        r = svc.db.get_report(int(request.path_params["rid"]))
        if not r:
            return Response("그 제보가 없습니다", status_code=404)
        return file_response(media_files(r), f"제보{r['id']}_첨부.zip")

    async def media_zip(request):
        """최근 N분(기본 60) 제보의 사진·영상을 한 번에. ?region=시군구 로 지역만, ?minutes= 로 기간."""
        region = request.query_params.get("region") or None
        try:
            minutes = max(1, min(int(request.query_params.get("minutes") or 60), 1440))
        except ValueError:
            minutes = 60
        files = []
        for r in svc.db.recent_reports(time.time() * 1000 - minutes * 60000, 2000):
            if region and r.get("region") != region:
                continue
            files += media_files(r)
        return file_response(files, f"제보첨부_{(region or '전체')}_{time.strftime('%m%d_%H%M')}_최근{minutes}분.zip".replace(" ", ""))

    async def close_dashboard(request):
        """서버 PC에서 전체화면(키오스크)으로 띄운 상황판 창을 닫는다. 서버 PC 자신(localhost)에서 온 요청만 받는다.
        ops\\open_dashboard.bat 이 쓰는 전용 프로필(jebotalk-dashboard)의 브라우저만 닫고, 평소 쓰는 브라우저는 건드리지 않는다."""
        import os
        import subprocess
        if (request.client.host if request.client else "") not in ("127.0.0.1", "::1", "localhost"):
            return JSONResponse({"error": "서버 PC에서만 쓸 수 있습니다."}, status_code=403)
        if os.name != "nt":
            return JSONResponse({"closed": 0})
        sel = "Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^(msedge|chrome)\\.exe$' -and $_.CommandLine -match 'jebotalk-dashboard' }"

        def run():
            r = subprocess.run(["powershell", "-NoProfile", "-Command", f"@({sel}).Count"], capture_output=True, text=True, timeout=20)
            n = int((r.stdout or "0").strip() or 0)
            if n:       # 응답을 먼저 돌려보낸 뒤 닫히도록 잠깐 기다렸다가 종료
                subprocess.Popen(["powershell", "-NoProfile", "-Command", f"Start-Sleep -Milliseconds 400; {sel} | ForEach-Object {{ Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }}"],
                                 creationflags=0x08000000)
            return n
        try:
            return JSONResponse({"closed": await asyncio.to_thread(run)})
        except Exception:
            return JSONResponse({"closed": 0})

    async def minimize_dashboard(request):
        """서버 PC의 전체화면 상황판 창을 작업표시줄로 내린다 (닫지 않음: 작업표시줄 아이콘을 누르면 다시 올라온다). 서버 PC 자신에서 온 요청만."""
        import os
        import subprocess
        if (request.client.host if request.client else "") not in ("127.0.0.1", "::1", "localhost"):
            return JSONResponse({"error": "서버 PC에서만 쓸 수 있습니다."}, status_code=403)
        if os.name != "nt":
            return JSONResponse({"minimized": 0})
        script = (
            "$sig='[DllImport(\"user32.dll\")] public static extern bool ShowWindow(IntPtr h,int c);';"
            "Add-Type -MemberDefinition $sig -Name W -Namespace N;$n=0;"
            "Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^(msedge|chrome)\\.exe$' -and $_.CommandLine -match 'jebotalk-dashboard' } | ForEach-Object {"
            "$p=Get-Process -Id $_.ProcessId -ErrorAction SilentlyContinue;"
            "if($p -and $p.MainWindowHandle -ne 0){[N.W]::ShowWindow($p.MainWindowHandle,6)|Out-Null;$n++}};$n")

        def run():
            r = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True, timeout=30)
            return int((r.stdout or "0").strip().splitlines()[-1] or 0)
        try:
            return JSONResponse({"minimized": await asyncio.to_thread(run)})
        except Exception:
            return JSONResponse({"minimized": 0})

    async def radar_png(request):
        if not svc.weather.png:
            return Response("레이더 영상이 아직 없습니다", status_code=404)
        return Response(svc.weather.png, media_type="image/png", headers={"Cache-Control": "no-cache"})

    return Starlette(lifespan=lifespan, routes=[
        Route("/", index),
        Route("/demo", demo_page),
        Route("/api/demo", demo_data),
        Route("/api/state", state),
        Route("/api/stream", stream),
        Route("/api/reports", add_report, methods=["POST"]),
        Route("/api/decisions", decide, methods=["POST"]),
        Route("/api/incidents", mark_incident, methods=["POST"]),
        Route("/api/analyzer", set_analyzer, methods=["POST"]),
        Route("/api/feedback", feedback, methods=["POST"]),
        Route("/api/regions", region_names),
        Route("/api/weather", weather),
        Route("/api/vw/tile/{layer}/{z:int}/{y:int}/{x:int}", vw_tile),
        Route("/api/vw/streams", vw_streams),
        Route("/api/cctv/near", cctv_near),
        Route("/api/weather/link", weather_link),
        Route("/api/building", building_info),
        Route("/api/cctv/points", cctv_points),
        Route("/api/cctv/{cid}/stream", cctv_stream),
        Route("/api/radar.png", radar_png),
        Route("/api/report/{rid:int}/download", report_download),
        Route("/api/media.zip", media_zip),
        Route("/api/close_dashboard", close_dashboard, methods=["POST"]),
        Route("/api/minimize_dashboard", minimize_dashboard, methods=["POST"]),
        Route("/api/radar/{obs}.png", radar_frame),
        Mount("/media", StaticFiles(directory=cfg["media_dir"]), name="media"),
        Mount("/static", StaticFiles(directory=STATIC), name="static"),
    ])
