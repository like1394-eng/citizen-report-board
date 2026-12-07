"""이 PC에서 프로그램이 쓰는 외부 주소에 접속되는지 한 번에 점검한다. 방화벽 허용을 요청할 때와, 허용 뒤에 확인할 때 쓴다.

    python tools/check_connectivity.py

각 주소에 연결해 보고 '연결됨 / 막힘(이유)'을 표로 보여 준다. 키 값은 보내지 않고, 연결만 확인한다 (서비스가 '인증 오류'를 돌려줘도 연결은 된 것이다).
허용 요청에는 아래 표의 '주소'와 '무엇에 쓰는지'를 그대로 쓰면 된다. 네이버는 사진·영상 보관 주소가 바뀔 수 있어 *.naver.com 과 *.pstatic.net 전체 허용을 권한다.
"""
import socket
import ssl
import sys
import urllib.error
import urllib.request

TARGETS = [
    # (주소, 점검에 쓸 경로, 무엇에 쓰는지, 꼭 필요한가)
    ("apis.naver.com", "/", "제보톡 목록·영상 재생 정보", True),
    ("g-cbox.pstatic.net", "/", "제보 사진", True),
    ("video-phinf.pstatic.net", "/", "제보 영상 대표 사진", True),
    ("b01-kr-naver-vod.pstatic.net", "/", "제보 영상 파일", False),
    ("taco.naver.com", "/", "영상 재생 화면 주소(참조)", False),
    ("apihub.kma.go.kr", "/", "기상청 레이더·강수·적설", True),
    ("apis.data.go.kr", "/", "기상청 특보·태풍·지진 (공공데이터포털)", True),
    ("www.safetydata.go.kr", "/", "긴급재난문자·돌발상황·산사태 예보", True),
    ("api.anthropic.com", "/", "AI 판독 (Claude)", True),
    ("news.google.com", "/", "사건·산불 뉴스 확인", False),
    ("fonts.googleapis.com", "/", "화면 글꼴", False),
]


def check(host: str, path: str, timeout: float = 10) -> tuple[bool, str]:
    try:
        socket.getaddrinfo(host, 443)
    except OSError as e:
        return False, f"주소를 찾지 못함(DNS) {e.__class__.__name__}"
    try:
        req = urllib.request.Request(f"https://{host}{path}", headers={"User-Agent": "Mozilla/5.0 (compatible; jebotalk-alert-check/1.0)"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return True, f"연결됨 (HTTP {r.status})"
    except urllib.error.HTTPError as e:
        return True, f"연결됨 (HTTP {e.code}: 서버가 응답했으니 통로는 열려 있음)"
    except ssl.SSLError as e:
        return False, f"보안 연결 실패 (사내 보안 장비가 가로채는지 확인) {e.__class__.__name__}"
    except (TimeoutError, socket.timeout):
        return False, "응답 없음(시간 초과) - 방화벽에서 막힌 것일 수 있음"
    except urllib.error.URLError as e:
        return False, f"막힘 또는 연결 실패: {e.reason}"
    except OSError as e:
        return False, f"연결 실패 {e.__class__.__name__}"


if __name__ == "__main__":
    bad_required = 0
    print(f"{'주소':<32}{'상태':<12}{'필수':<5}쓰임 / 결과")
    for host, path, use, req in TARGETS:
        ok, msg = check(host, path)
        print(f"{host:<32}{'OK' if ok else '막힘':<12}{'필수' if req else '선택':<5}{use} — {msg}")
        if not ok and req:
            bad_required += 1
    print()
    print("필수 주소가 모두 연결됩니다." if not bad_required else f"필수 주소 {bad_required}곳이 막혀 있습니다. 위 표를 그대로 방화벽 허용 요청에 붙여 넣으세요.")
    sys.exit(1 if bad_required else 0)
