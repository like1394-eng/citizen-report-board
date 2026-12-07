"""보고서 그래프(PNG). 한글 파일과 PDF 에 같은 그림을 넣는다. Pillow 만 쓴다 (그래프 라이브러리를 새로 설치하지 않게).

색: 전체 제보 = 옅은 회색, 재난 관련 = 남색, 피해 관련 = 주황. 특보 표시 = 빨간 세모(경보)·노란 세모(주의보).
"""
import io
import os

from PIL import Image, ImageDraw, ImageFont

S = 2                                   # 2배로 그리고 줄여서 선명하게
C_TOTAL, C_REL, C_DMG = "#c9ced6", "#2b5797", "#e07b24"
C_AXIS, C_GRID, C_TEXT, C_SUB = "#555555", "#e6e8eb", "#222222", "#666666"
C_WARN, C_ADV = "#d64541", "#e8b100"
C_ADV_TEXT = "#a07800"                  # 노란 글자는 흰 바탕에서 흐려서 글자만 진하게
FONT_DIR = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")


def font(size: int, bold: bool = False):
    for name in (("malgunbd.ttf", "malgun.ttf") if bold else ("malgun.ttf",)):
        try:
            return ImageFont.truetype(os.path.join(FONT_DIR, name), size * S)
        except OSError:
            continue
    return ImageFont.load_default()


def _nice_max(v: float) -> tuple[int, int]:
    """세로축 최댓값과 눈금 간격."""
    if v <= 5:
        return 5, 1
    for step in (2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 5000):
        if v / step <= 6:
            return int(-(-v // step) * step), step
    return int(v), int(v // 5) or 1


def bars(points: list[dict], labels: list[str], marks: list[tuple[int, bool, bool]] | None = None, width: int = 900, height: int = 300,
         label_every: int = 1, legend: bool = True) -> bytes:
    """막대그래프. points: [{total, rel, dmg}], labels: 아래 글자,
    marks: [(막대 번호, 경보 있음, 주의보 있음[, [(특보 이름, 경보 여부), …]])] — 세모는 그 시간 위에(경보 빨강·주의보 노랑, 둘 다면 나란히),
    특보 이름은 그 시간 글자 아래에 한 줄씩 (한 시간에 여러 특보가 나와도 겹치지 않게). 이름이 있으면 그 줄 수만큼 그림이 길어진다."""
    lines = max([len(m[3]) for m in (marks or []) if len(m) > 3] + [0])
    extra = lines * 14 + (6 if lines else 0)
    W, H = width * S, (height + extra) * S
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    f_ax, f_sm = font(13), font(12)
    left, right, top, bottom = 52 * S, 14 * S, (38 if legend else 14) * S, 32 * S
    pw, ph = W - left - right, H - top - bottom - extra * S
    vmax, step = _nice_max(max([p["total"] for p in points] + [1]))
    y = lambda v: top + ph - ph * v / vmax
    for v in range(0, vmax + 1, step):
        d.line([left, y(v), left + pw, y(v)], fill=C_GRID, width=S)
        d.text((left - 6 * S, y(v)), f"{v:,}", font=f_ax, fill=C_SUB, anchor="rm")
    n = max(1, len(points))
    bw = pw / n
    gap = max(1 * S, bw * 0.18)
    for i, p in enumerate(points):
        x0, x1 = left + i * bw + gap / 2, left + (i + 1) * bw - gap / 2
        for v, c in ((p["total"], C_TOTAL), (p["rel"], C_REL), (p["dmg"], C_DMG)):
            if v:
                d.rectangle([x0, y(v), x1, y(0)], fill=c)
        if i % label_every == 0 and i < len(labels):
            d.text(((x0 + x1) / 2, top + ph + 6 * S), labels[i], font=f_ax, fill=C_TEXT, anchor="mt")
    d.line([left, top + ph, left + pw, top + ph], fill=C_AXIS, width=S)
    f_w = font(11)
    for m in marks or []:                                # 한 시간에 경보·주의보가 함께 나오면 빨강·노랑 세모를 나란히
        i, has_warn, has_adv = m[0], m[1], m[2]
        if not 0 <= i < n:
            continue
        cx = left + (i + 0.5) * bw
        for k, (word, strong) in enumerate(m[3] if len(m) > 3 else []):
            f = f_w
            for size in (10, 9, 8):                      # 칸보다 넓으면 글자를 줄인다 (야간 15시간은 칸이 좁다)
                if d.textlength(word, font=f) <= bw - 2 * S:
                    break
                f = font(size)
            d.text((cx, top + ph + 24 * S + k * 14 * S), word, font=f, fill=C_WARN if strong else C_ADV_TEXT, anchor="mt")
        cols = [c for c, on in ((C_WARN, has_warn), (C_ADV, has_adv)) if on]
        for k, c in enumerate(cols):
            x = cx + (k - (len(cols) - 1) / 2) * 14 * S
            d.polygon([(x - 6 * S, top - 2 * S), (x + 6 * S, top - 2 * S), (x, top + 8 * S)], fill=c)
    if legend:
        x = left
        for c, t in ((C_TOTAL, "전체 제보"), (C_REL, "재난 관련"), (C_DMG, "피해 관련")):
            d.rectangle([x, 8 * S, x + 12 * S, 20 * S], fill=c)
            d.text((x + 16 * S, 14 * S), t, font=f_ax, fill=C_TEXT, anchor="lm")
            x += 100 * S
        if marks:
            for c, t in [(c, t) for c, t, on in ((C_WARN, "경보 발표", any(m[1] for m in marks)), (C_ADV, "주의보 발표", any(m[2] for m in marks))) if on]:
                d.polygon([(x, 8 * S), (x + 12 * S, 8 * S), (x + 6 * S, 20 * S)], fill=c)
                d.text((x + 16 * S, 14 * S), t, font=f_ax, fill=C_TEXT, anchor="lm")
                x += 100 * S
    return _png(img, width, height + extra)


def bands(days: list[str], rows: list[tuple[str, list[int]]], width: int = 900) -> bytes:
    """날짜별 특보 띠. rows: [(특보 이름, [날짜마다 0=없음/1=주의보/2=경보])]. 위 막대그래프와 날짜 칸을 맞춘다."""
    rh = 24
    height = 14 + rh * max(1, len(rows)) + 26
    W, H = width * S, height * S
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    f_ax = font(14)
    left, right = 52 * S, 14 * S                       # 막대그래프(bars)와 같은 왼쪽 여백: 날짜 칸이 위아래로 맞는다
    pw = W - left - right
    n = max(1, len(days))
    bw = pw / n
    for r, (name, vals) in enumerate(rows):
        y0 = (8 + r * rh) * S
        d.text((left - 6 * S, y0 + rh * S / 2), name, font=f_ax, fill=C_TEXT, anchor="rm")
        d.rectangle([left, y0 + 2 * S, left + pw, y0 + (rh - 2) * S], fill="#f4f5f7")
        for i, v in enumerate(vals):
            if v:
                d.rectangle([left + i * bw + S, y0 + 2 * S, left + (i + 1) * bw - S, y0 + (rh - 2) * S], fill=C_WARN if v >= 2 else C_ADV)
    yb = (8 + len(rows) * rh + 4) * S
    for i, day in enumerate(days):
        if i % 2 == 0:
            d.text((left + (i + 0.5) * bw, yb), day, font=f_ax, fill=C_SUB, anchor="mt")
    return _png(img, width, height)


def _png(img: Image.Image, width: int, height: int) -> bytes:
    img = img.resize((width * 2, height * 2), Image.LANCZOS)          # 인쇄용으로 2배 해상도 유지
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()
