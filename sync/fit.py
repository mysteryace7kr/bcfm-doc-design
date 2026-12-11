#!/usr/bin/env python3
"""쪽을 다시 나눠 채운다.

measure.sh 는 재기만 한다. 이쪽은 실제로 고친다 — .body 안의 블록을 전부 꺼내
한 줄로 세운 뒤, A4 한 쪽이 허용하는 높이까지 눌러 담고 넘칠 때만 다음 쪽으로
넘긴다. 제목에서 쪽을 나누지 않는다. 쪽을 일부러 비우지 않는다.

    ./sync/fit.sh 내문서.dc.html          제자리에서 고친다 (.bak 를 남긴다)
    ./sync/fit.sh --dry 내문서.dc.html    고치지 않고 결과만 보여준다

블록 하나를 반드시 새 쪽에서 시작해야 할 때만 그 블록에 data-break="page" 를
붙인다. 그 밖에는 전부 자동이다.

쪽은 98% 까지만 채운다(서식의 채움 맞춤 적정 범위 95~98% 의 위끝). 그다음
묶음 유지(keep_units)가 쪽 경계에 걸린 묶음을 한 쪽으로 모은다.
    --no-keep   묶음 유지를 끈다
    --pages=N   쪽 수 목표. N 쪽 안에 들도록 본문크기·줄간을 함께 맞춘다(13px 아래로는
                줄이지 않는다). 못 맞추면 몇 줄을 줄여야 하는지 알리고 불합격을 준다 —
                원고 줄이기는 사람이 승인한 뒤에만 한다(STYLE.md 「쪽 수를 정해 주면」)

짧은 표(머리행 뺀 8행 이하)는 쪽 경계에서 나누지 않고 통째로 넘긴다(2026-12-07
사용자 결정). 그림(figure)도 나누지 않는다. 지난번에 나눈 표 조각이 나란히 남아
있으면 처음에 다시 합친 뒤 나눈다 — 여러 번 돌려도 머리행이 중간에 찍히지 않는다.
"""
import html as htmlmod
import json
import math
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import hashlib
import urllib.parse

def _find_chrome():
    """크롬(또는 엣지) 실행 파일을 찾는다. 맥·윈도우·리눅스. CHROME_PATH 로 직접 줄 수 있다."""
    env = os.environ.get("CHROME_PATH")
    if env and os.path.exists(env):
        return env
    cands = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]
    for base in (os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)"),
                 os.environ.get("LOCALAPPDATA")):
        if base:
            cands.append(os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"))
    for base in (os.environ.get("PROGRAMFILES(X86)"), os.environ.get("PROGRAMFILES")):
        if base:
            cands.append(os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"))
    for c in cands:
        if os.path.exists(c):
            return c
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome"):
        w = shutil.which(name)
        if w:
            return w
    return cands[0]  # 못 찾으면 맥 경로(종전 동작). 실행 때 오류로 드러난다


def _font_dirs():
    """Pretendard TTF 를 찾을 폴더. PRETENDARD_DIR 로 직접 줄 수 있다."""
    dirs = []
    if os.environ.get("PRETENDARD_DIR"):
        dirs.append(os.environ["PRETENDARD_DIR"])
    dirs.append(os.path.expanduser("~/Library/Fonts"))          # 맥
    dirs.append("/Library/Fonts")
    if os.environ.get("LOCALAPPDATA"):                           # 윈도우(사용자 설치)
        dirs.append(os.path.join(os.environ["LOCALAPPDATA"], "Microsoft", "Windows", "Fonts"))
    dirs.append(os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))  # 윈도우(모든 사용자)
    dirs += [os.path.expanduser("~/.local/share/fonts"), os.path.expanduser("~/.fonts"),
             "/usr/share/fonts", "/usr/local/share/fonts"]     # 리눅스
    return dirs


def _find_font(style):
    name = f"Pretendard-{style}.ttf"
    for d in _font_dirs():
        p = os.path.join(d, name)
        if os.path.exists(p):
            return p
        if os.path.isdir(d) and d.startswith(("/usr", os.path.expanduser("~/.local"))):
            for root, _, files in os.walk(d):
                if name in files:
                    return os.path.join(root, name)
    return None


CHROME = _find_chrome()
EPS = 0.5          # 반올림 오차 여유(px)
SAFETY = 2.0       # 지면 바닥에 남겨 두는 여유(px). 소수점에서 잘리는 것을 막는다
# 쪽을 채우는 상한. 서식의 「채움 맞춤」 적정 범위(95~98%)의 위끝이다. 100% 까지
# 채워 두면 줄간을 최소(1.70)로 내려도 98% 아래로 못 내려온다(2026-12-04 실측 98.8%).
PACK_FILL = 0.98
# 묶음 유지 — 서식의 채움 맞춤이 줄일 수 있는 하한. report.dc.html 의 LO·GAPMIN 과 같다.
LH_MIN = 1.70
GAP_MIN = 0.6
LH_MAX = 2.00
BAND_LO = 0.95
# 이 행 수 이하인 표는 쪽 경계에서 나누지 않고 통째로 다음 쪽으로 넘긴다(머리행 제외).
# 한 쪽보다 큰 표만은 예외로 나눈다. 2026-12-07 사용자 결정(「표가 잘려서 다음 페이지로
# 넘어가지 않게」 — 2026-08 두 번, 10-23 한 번).
SHORT_TABLE_ROWS = 8


def cap(avail):
    """한 쪽에 담을 수 있는 높이."""
    return min(avail - SAFETY, avail * PACK_FILL)
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input",
        "link", "meta", "source", "track", "wbr"}
# 뒤 블록과 떼어 놓지 않는다 — 쪽 맨 아래에 제목만 남는 꼴을 막는다
KEEP_WITH_NEXT_TAGS = {"H1", "H2", "H3", "H4"}
KEEP_WITH_NEXT_CLS = ("kicker", "rule86")


# ── HTML 훑기 ────────────────────────────────────────────────────────────
def skip_tag(s, i):
    """i 가 '<' 를 가리킬 때 그 태그(또는 주석)가 끝난 바로 다음 위치를 준다."""
    if s.startswith("<!--", i):
        k = s.find("-->", i)
        return len(s) if k < 0 else k + 3
    j, q = i + 1, None
    while j < len(s):
        c = s[j]
        if q:
            if c == q:
                q = None
        elif c in "\"'":
            q = c
        elif c == ">":
            return j + 1
        j += 1
    return len(s)


def match_element(s, i, limit):
    """i 가 여는 태그의 '<' 일 때 (이름, 여는태그끝, 안쪽끝, 요소끝)."""
    m = re.match(r"<([a-zA-Z][-a-zA-Z0-9]*)", s[i:])
    if not m:
        raise ValueError("태그가 아니다")
    name = m.group(1).lower()
    open_end = skip_tag(s, i)
    if name in VOID or s[open_end - 2:open_end] == "/>":
        return name, open_end, open_end, open_end

    depth, j = 1, open_end
    while j < limit:
        k = s.find("<", j)
        if k < 0 or k >= limit:
            break
        if s.startswith("<!--", k):
            j = skip_tag(s, k)
            continue
        m2 = re.match(r"</?([a-zA-Z][-a-zA-Z0-9]*)", s[k:])
        if not m2:
            j = k + 1
            continue
        nm = m2.group(1).lower()
        nxt = skip_tag(s, k)
        if nm == name:
            if s[k + 1] == "/":
                depth -= 1
                if depth == 0:
                    return name, open_end, k, nxt
            elif nm not in VOID and s[nxt - 2:nxt] != "/>":
                depth += 1
        j = nxt
    raise ValueError(f"닫는 태그를 못 찾았다: <{name}>")


def top_children(s, lo, hi):
    """[lo,hi) 안의 최상위 요소들. 앞에 붙은 공백·주석은 그 요소에 딸려 간다."""
    out, i, pending = [], lo, lo
    while i < hi:
        k = s.find("<", i)
        if k < 0 or k >= hi:
            break
        if s.startswith("<!--", k) or not re.match(r"<[a-zA-Z]", s[k:k + 2]):
            i = skip_tag(s, k) if s.startswith("<!--", k) else k + 1
            continue
        name, oe, ie, ee = match_element(s, k, hi)
        out.append({"name": name, "html": s[pending:ee], "open": s[k:oe],
                    "inner": s[oe:ie], "inner_start": oe, "inner_end": ie})
        i = pending = ee
    return out, s[pending:hi]


def has_class(open_tag, cls):
    m = re.search(r'class\s*=\s*["\']([^"\']*)["\']', open_tag)
    return bool(m) and cls in m.group(1).split()


# ── 문서 갈라 놓기 ───────────────────────────────────────────────────────
class Doc:
    def __init__(self, path):
        self.path = path
        self.src = open(path, encoding="utf-8").read()
        s = self.src

        i = s.find("<doc-page")
        if i < 0:
            raise SystemExit("<doc-page> 가 없다 — 이 시스템의 문서가 아니다")
        _, dp_open_end, dp_inner_end, dp_end = match_element(s, i, len(s))
        self.head = s[:dp_open_end]
        self.tail = s[dp_inner_end:]

        secs, self.after_secs = top_children(s, dp_open_end, dp_inner_end)
        secs = [x for x in secs if x["name"] == "section" and has_class(x["open"], "page")]
        if not secs:
            raise SystemExit("<section class=\"page\"> 를 못 찾았다")

        self.sec_open = secs[0]["open"]
        self.blocks = []          # 쪽 구분 없이 한 줄로 세운 본문 블록
        self.body_open = None
        self.foot_html = None
        self.sec_indent = re.match(r"\s*", secs[0]["html"]).group(0)

        for sec in secs:
            kids, _ = top_children(s, sec["inner_start"], sec["inner_end"])
            for k in kids:
                if has_class(k["open"], "body"):
                    if self.body_open is None:
                        self.body_open = k["open"]
                        self.body_indent = re.match(r"\s*", k["html"]).group(0)
                    inner, _ = top_children(s, k["inner_start"], k["inner_end"])
                    self.blocks.extend(b["html"] for b in inner)
                elif has_class(k["open"], "foot") and self.foot_html is None:
                    self.foot_html = k["html"]
        if self.body_open is None:
            raise SystemExit('<div class="body"> 를 못 찾았다')
        if self.foot_html is None:
            self.foot_html = '\n  <div class="foot"><span></span><span>1 / 1</span></div>'

    def render(self, pages):
        """쪽별 블록 목록을 받아 문서 전체를 다시 쓴다."""
        n = len(pages)
        parts = []
        for idx, blocks in enumerate(pages, 1):
            foot = re.sub(r"(<span[^>]*>)\s*\d+\s*/\s*\d+\s*(</span>)",
                          lambda m: f"{m.group(1)}{idx} / {n}{m.group(2)}",
                          self.foot_html)
            parts.append(self.sec_indent + self.sec_open
                         + self.body_indent + self.body_open
                         + "".join(blocks)
                         + "\n " + " " * len(self.body_indent.strip("\n")) + "</div>"
                         + foot
                         + "\n</section>")
        return self.head + "\n" + "".join(parts) + self.after_secs + self.tail


# ── 그림 경로 ───────────────────────────────────────────────────────────
ASSET_RE = re.compile(r'(<(?:img|source)\b[^>]*?\bsrc\s*=\s*)(["\'])(.*?)\2', re.I | re.S)


def link_assets(html, src_dir, work):
    """문서가 상대 경로로 부르는 그림을 측정용 작업 폴더에 잇는다.

    측정·PDF 는 문서 사본을 임시 폴더에서 띄운다. 그대로 두면 그림이 안 떠서
    높이 0 으로 재고(실제로는 쪽이 넘친다), PDF 에도 빠진다. 그림마다 임시 이름으로
    바꿔 심볼릭 링크를 걸고, {임시 이름: 원래 경로} 를 돌려준다 — fit.py 는 파일에
    쓰기 전에 이 표로 되돌린다."""
    back = {}

    def sub(m):
        url = m.group(3).strip()
        if not url or re.match(r"(?i)^(?:[a-z][a-z0-9+.-]*:|//|#)", url):
            return m.group(0)
        path = url.split("#")[0].split("?")[0]
        for c in (path, urllib.parse.unquote(path)):
            full = c if os.path.isabs(c) else os.path.join(src_dir, c)
            if os.path.isfile(full):
                break
        else:
            return m.group(0)
        full = os.path.abspath(full)
        token = "__fa_" + hashlib.sha1(full.encode()).hexdigest()[:12] + \
                os.path.splitext(full)[1].lower()
        link = os.path.join(work, token)
        if not os.path.lexists(link):
            os.symlink(full, link)
        back[token] = url
        return f'{m.group(1)}"{token}"'

    return ASSET_RE.sub(sub, html), back


def restore_assets(html, back):
    for token, url in back.items():
        html = html.replace(f'"{token}"', f'"{url}"')
    return html


# ── 헤드리스 크롬으로 재기 ───────────────────────────────────────────────
class Prober:
    def __init__(self, repo):
        self.repo = repo
        self.work = tempfile.mkdtemp(prefix="fit-")
        self.asset_dir = None     # 문서가 있는 폴더 — 그림의 상대 경로 기준
        self.asset_back = {}      # 임시 이름 → 원래 경로
        # 저장소는 runtime/ 에, 스킬 폴더 사본은 components/ 에 런타임을 둔다.
        for f in ("doc-page.js", "support.js"):
            for d in ("runtime", "components"):
                src = os.path.join(repo, d, f)
                if os.path.exists(src):
                    shutil.copy(src, self.work)
                    break
            else:
                raise SystemExit(f"런타임을 못 찾았다: {f}")
        shutil.copy(os.path.join(repo, "sync", "fit-probe.js"), self.work)

        # 측정용 글꼴 — 이 PC 에 설치된 Pretendard 를 그대로 쓴다. 내려받지 않는다.
        # 네트워크 웹폰트는 헤드리스 크롬에서 제때 안 앉아 대체 글꼴로 재는 사고가
        # 난다(같은 문장이 6% 좁게 잡혀 줄바꿈이 달라진다). 로컬 TTF 로 막는다.
        WEIGHT = {400: "Regular", 500: "Medium", 700: "Bold"}
        self.fonts = []
        for w, style in WEIGHT.items():
            src = _find_font(style)
            if src:
                shutil.copy(src, os.path.join(self.work, f"Pretendard-{w}.ttf"))
                self.fonts.append(w)
        if len(self.fonts) != 3:
            raise SystemExit("측정용 글꼴이 없다 — Pretendard Regular·Medium·Bold(TTF)를 "
                             "설치해야 한다. 맥 ~/Library/Fonts, 윈도우 글꼴 폴더에서 찾는다. "
                             "다른 곳에 두었으면 PRETENDARD_DIR 에 그 폴더를 준다.")

        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        self.port = s.getsockname()[1]
        s.close()
        self.srv = subprocess.Popen(
            [sys.executable, "-m", "http.server", str(self.port), "--bind", "127.0.0.1"],
            cwd=self.work, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def close(self):
        self.srv.terminate()
        shutil.rmtree(self.work, ignore_errors=True)

    # 화면의 .page 는 width:100% + aspect-ratio 라 시트 폭을 따라간다. 인쇄에서는
    # doc-page.js 가 210×297mm 로 못박으므로, 창 크기에 따라 줄바꿈이 달라져
    # 잰 값과 실제 PDF 가 어긋난다. 측정 동안만 인쇄 크기로 고정한다.
    # ::slotted 기본 규칙은 일부러 약하게 잡혀 있어 문서 쪽 규칙이 이긴다.
    PRINT_GEOM = ('<style>doc-page > section.page{width:210mm!important;'
                  'height:297mm!important;aspect-ratio:auto!important}</style>\n')

    def local_fonts(self):
        return "<style>" + "".join(
            f"@font-face{{font-family:'Pretendard';font-style:normal;"
            f"font-weight:{w};src:url(./Pretendard-{w}.ttf) format('truetype');"
            f"font-display:block}}" for w in self.fonts) + "</style>\n"

    def probe(self, html, fs=None, lh=None, splits=None, gap=None):
        name = "__fit__.dc.html"
        # 네트워크 웹폰트는 지연 로딩돼 대체 글꼴로 재는 사고가 난다. 끊고
        # 로컬 TTF 를 물린다 — 같은 서체이므로 자폭이 같고, 오프라인에서도
        # 항상 같은 값이 나온다.
        html = re.sub(r'<link[^>]*fonts\.(?:googleapis|gstatic)\.com[^>]*>', "", html)
        if self.asset_dir:
            html, back = link_assets(html, self.asset_dir, self.work)
            self.asset_back.update(back)
        tag = self.PRINT_GEOM + self.local_fonts()
        # 서식의 「채움 맞춤」(자동 95%)을 끈다. 그 맞춤은 쪽마다 줄간을 따로
        # 적는데, 여기서는 문서 전체 조판값 하나로 쪽을 나누고 판정해야 한다
        # (STYLE.md 합격 기준). 맞춤은 그 뒤 화면·PDF 에서 92%→95% 를 다듬는다.
        tag += "<script>window.__DOC_NOAUTO=true;</script>\n"
        if splits:
            tag += ("<script>window.__FIT_SPLITS=" + json.dumps(splits, ensure_ascii=False)
                    + ";</script>\n")
        if fs is not None:
            # doc-page 의 인라인 style 은 {{ }} 라 로컬에서 무효값이 된다.
            # !important 로 눌러 조판값을 그때그때 바꿔 가며 잰다.
            tag += (f'<style>doc-page{{--body-fs:{fs}px!important;'
                    f'--body-lh:{lh}!important}}</style>\n')
        if gap is not None:
            # 서식의 쪽별 간격(--gap) 을 눌러 잰다 — 묶음 유지가 쓸 수 있는 최소 높이
            tag += f'<style>doc-page > section.page{{--gap:{gap}!important}}</style>\n'
        tag += '<script src="./fit-probe.js"></script>\n'
        html = html.replace("</body>", tag + "</body>", 1) if "</body>" in html else html + tag
        with open(os.path.join(self.work, name), "w", encoding="utf-8") as f:
            f.write(html)
        for _ in range(3):
            dom = subprocess.run(
                [CHROME, "--headless", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
                 "--window-size=1400,2400", "--force-device-scale-factor=1",
                 "--virtual-time-budget=15000", "--dump-dom",
                 f"http://127.0.0.1:{self.port}/{name}"],
                capture_output=True, text=True).stdout
            m = re.search(r'<pre id="__fit">(.*?)</pre>', dom, re.S)
            if m:
                d = json.loads(htmlmod.unescape(m.group(1)))
                if d.get("ok"):
                    if not d.get("fontOk"):
                        continue          # 글꼴이 안 앉았다 — 대체 글꼴로 재면
                                          # 줄바꿈이 달라져 값이 못 쓰게 된다
                    return d
        raise SystemExit("측정 실패 — 크롬이 지면을 못 그렸다")


# ── 쪽 나누기 ────────────────────────────────────────────────────────────
def keep_with_next(b):
    return b["tag"] in KEEP_WITH_NEXT_TAGS or any(c in b["cls"] for c in KEEP_WITH_NEXT_CLS)


def pack(blocks, avail):
    """한 쪽이 허용하는 높이까지 눌러 담는다. 넘칠 때만 다음 쪽으로 넘긴다."""
    pages, cur, used, prev_mb = [], [], 0.0, 0.0
    n, i = len(blocks), 0
    while i < n:
        b = blocks[i]
        if b["break"] and cur:
            pages.append(cur)
            cur, used, prev_mb = [], 0.0, 0.0
            continue

        # 제목이면 뒤따르는 내용까지 한 덩어리로 보고 자리를 잰다
        need = (b["mt"] if not cur else max(prev_mb, b["mt"])) + b["h"]
        j = i
        while j + 1 < n and keep_with_next(blocks[j]) and not blocks[j + 1]["break"]:
            nb = blocks[j + 1]
            need += max(blocks[j]["mb"], nb["mt"]) + nb["h"]
            j += 1

        if cur and used + need > cap(avail):
            pages.append(cur)
            cur, used, prev_mb = [], 0.0, 0.0
            continue

        used += (b["mt"] if not cur else max(prev_mb, b["mt"])) + b["h"]
        cur.append(b)
        prev_mb = b["mb"]
        i += 1
    if cur:
        pages.append(cur)
    return pages



# ── 블록 쪼개기 ─────────────────────────────────────────────────────────
def _norm(t):
    """글자 비교용 — 공백 차이는 무시한다."""
    return re.sub(r"\s+", "", t or "")


# 브라우저가 <x-dc> 를 컴파일하며 요소마다 붙이는 표시. 쪼갠 조각은 브라우저의
# outerHTML 이라 이것이 묻어 나와 파일에 남았고(회차마다 번호가 달라 같은 표의
# 조각끼리도 달라 보였다), 원고에는 없는 것이므로 걷어 낸다.
DC_TPL = re.compile(r'\s+data-dc-tpl="[^"]*"')


def strip_tags(h):
    return re.sub(r"<[^>]+>", " ", h or "")


def body_text(html):
    """표 머리행을 뺀 본문 글자. 표를 나누면 머리행만 한 번 더 생기므로,
    문서 전체를 대조할 때는 머리행을 양쪽에서 빼고 본다. 머리행 자체는
    쪼갤 때마다 text_kept() 가 따로 확인한다."""
    return _norm(strip_tags(re.sub(r"<thead\b.*?</thead>", "", html, flags=re.S | re.I)))


def text_kept(orig_html, r):
    """나눈 두 조각을 합치면 원래 블록과 글자가 똑같아야 한다.

    표만 예외다 — 이어지는 쪽에도 머리행을 다시 얹으므로 그 글자가 한 번 더
    나온다. 뒷조각이 정확히 머리행으로 시작하는지 확인하고 그만큼만 걷어낸
    다음 대조한다. 걷어낼 자리가 어긋나면 대조에 실패하므로 그냥 통과되지 않는다.
    """
    a, b = _norm(strip_tags(r["a"])), _norm(strip_tags(r["b"]))
    head = _norm(r.get("headText") or "")
    if r.get("kind") == "table" and head:
        if not b.startswith(head):
            return False
        b = b[len(head):]
    return a + b == _norm(strip_tags(orig_html))


def table_rows(html):
    """머리행(thead)을 뺀 표의 행 수."""
    body = re.sub(r"<thead\b.*?</thead>", "", html, flags=re.S | re.I)
    return len(re.findall(r"<tr\b", body, flags=re.I))


def keep_whole(b, html, avail):
    """쪽 경계에서 나누지 않고 통째로 넘길 블록인가 — 짧은 표·그림.
    한 쪽보다 큰 것은 넘겨도 안 들어가므로 예외다."""
    if b["h"] > cap(avail):
        return False
    if b["tag"] == "FIGURE":
        return True
    return b["tag"] == "TABLE" and table_rows(html) <= SHORT_TABLE_ROWS


def refit(pr, doc, blocks_html, fs, lh, avail, rounds=6, quiet=False):
    """쪽 경계에 걸린 블록을 나눠 남는 자리를 채운다.

    한 쪽 아래에 3~4줄짜리 문단 하나가 안 들어가서 20mm 넘게 비는 일이 잦다.
    문단·표·인용을 쪽 경계에서 나누면 그 자리가 채워진다. 자를 자리는 브라우저가
    실제 줄상자를 재서 정하고(fit-probe.js), 여기서는 부탁과 검산만 한다.

    글자는 한 자도 늘거나 줄지 않는다 — 나눈 두 조각을 합쳐 원래 블록과 대조하고,
    어긋나면 그 쪼개기를 버린다. 표만은 이어지는 쪽에 머리행을 다시 얹으므로
    그만큼을 감안한다.
    """
    line = fs * lh
    MIN_GAP = line * 2.2          # 두 줄은 들어가야 나눌 값어치가 있다
    made = bad = 0
    refused = set()               # 브라우저가 못 자른다고 한 블록 (내용으로 기억)
    pair_of = {}                  # (앞조각, 뒷조각) → 나누기 전 원래 블록
    pending = None

    for _ in range(rounds):
        meas = pr.probe(doc.render([blocks_html]), fs, lh, pending)
        flat = [k for pg in meas["pages"] for k in pg["kids"]]
        if len(flat) != len(blocks_html):
            raise SystemExit(f"블록 수가 안 맞는다 — 잰 것 {len(flat)}, 읽은 것 {len(blocks_html)}")

        # 지난 회차에 부탁한 결과를 받는다. 번호는 지금 목록 기준이므로,
        # 목록을 건드리기 전에 먼저 내용으로 바꿔 기억해 둔다.
        results = meas.get("splits") or []
        for r in results:
            if not r.get("ok") and 0 <= r["index"] < len(blocks_html):
                refused.add(blocks_html[r["index"]])

        applied = False
        for r in sorted([x for x in results if x.get("ok")], key=lambda x: -x["index"]):
            i = r["index"]
            if not (0 <= i < len(blocks_html)):
                continue
            if not text_kept(blocks_html[i], r):
                refused.add(blocks_html[i])       # 다시 묻지 않는다
                bad += 1
                continue
            lead = re.match(r"\s*", blocks_html[i]).group(0)
            a_html, b_html = lead + DC_TPL.sub("", r["a"]), lead + DC_TPL.sub("", r["b"])
            pair_of[(a_html, b_html)] = blocks_html[i]
            blocks_html[i:i + 1] = [a_html, b_html]
            made += 1
            applied = True
        if applied:
            pending = None
            continue                              # 반영했으니 다시 재고 다시 본다

        for k, raw in zip(flat, blocks_html):
            k["html"] = raw
            k["break"] = 'data-break="page"' in raw or "data-break='page'" in raw
        packed = pack(flat, avail)

        # 쪽 아래가 비었는데 다음 블록이 그보다 크면 나눠 달라고 부탁한다
        req = []
        idx = 0
        for pg in packed:
            idx += len(pg)
            if idx >= len(flat):
                break
            used, prev = 0.0, 0.0
            for j, b in enumerate(pg):
                used += (b["mt"] if j == 0 else max(prev, b["mt"])) + b["h"]
                prev = b["mb"]
            # 안 들어간 것이 제목이면 제목을 자를 게 아니다. 제목은 뒤 블록과
            # 붙어 다니므로, 그 덩어리에서 실제로 자를 수 있는 첫 블록을 찾는다.
            j, consumed, mb = idx, 0.0, prev
            while j < len(flat) and keep_with_next(flat[j]):
                consumed += max(mb, flat[j]["mt"]) + flat[j]["h"]
                mb = flat[j]["mb"]
                j += 1
            if j >= len(flat):
                continue
            tgt = flat[j]
            gap = cap(avail) - used - consumed - max(mb, tgt["mt"])
            if (gap >= MIN_GAP and tgt["h"] > gap and not tgt["break"]
                    and blocks_html[j] not in refused
                    and not keep_whole(tgt, blocks_html[j], avail)):
                req.append({"index": j, "maxPx": round(gap, 1)})
        if not req:
            break
        pending = req

    # 나눠 놓고 보니 두 조각이 같은 쪽에 앉은 것은 되돌린다. 쪽 경계를 못 바꿨으니
    # 나눌 이유가 없고, 한 문단이 둘로 쪼개진 채 남으면 나중에 손보기만 나빠진다.
    for _ in range(3):
        meas = pr.probe(doc.render([blocks_html]), fs, lh)
        flat = [k for pg in meas["pages"] for k in pg["kids"]]
        for k, raw in zip(flat, blocks_html):
            k["html"] = raw
            k["break"] = 'data-break="page"' in raw or "data-break='page'" in raw
        page_of, i = {}, 0
        for pno, pg in enumerate(pack(flat, avail)):
            for _b in pg:
                page_of[i] = pno
                i += 1
        undone = False
        for i in range(len(blocks_html) - 2, -1, -1):
            key = (blocks_html[i], blocks_html[i + 1])
            if key in pair_of and page_of.get(i) == page_of.get(i + 1):
                refused.add(pair_of[key])          # 다시 나누러 오지 않는다
                blocks_html[i:i + 2] = [pair_of[key]]
                made -= 1
                undone = True
        if not undone:
            break

    if made and not quiet:
        note = f"  ⋯ 쪽 경계에 걸린 블록 {made}개를 나눠 남는 자리를 채웠다"
        if bad:
            note += f" (검산에서 {bad}개는 버렸다)"
        print(note)
    return blocks_html, made


# ── 지난 회차의 표 조각 다시 합치기 ──────────────────────────────────────
# fit.sh 를 한 번 돌린 문서를 다시 돌리면, 지난번에 나눈 표 두 조각이 같은 쪽에
# 나란히 앉아 머리행이 표 중간에 한 번 더 찍혔다(2026-12-04 반박 의견서). 나누기
# 전에 그런 조각을 합쳐 원래 표로 돌린 뒤 이번 조판에 맞게 다시 나눈다.
def _table_parts(h):
    t = DC_TPL.sub("", h.strip())
    if not (t.lower().startswith("<table") and t.lower().endswith("</table>")):
        return None
    m_open = re.match(r"<table\b[^>]*>", t, re.I)
    m_head = re.search(r"<thead\b.*?</thead>", t, re.I | re.S)
    if not m_open or not m_head or len(re.findall(r"<tbody\b", t, re.I)) != 1:
        return None
    # 브라우저는 style="width:18%" 를 "width:18%;" 로 고쳐 쓴다 — 세미콜론 차이는 따지지 않는다
    return tuple(_norm(x).replace(';"', '"') for x in (m_open.group(0), m_head.group(0)))


def rejoin_tables(blocks):
    out, n = [], 0
    for h in blocks:
        if out:
            pa, pb = _table_parts(out[-1]), _table_parts(h)
            if pa and pb and pa == pb:
                a = out[-1]
                cut = a.lower().rfind("</tbody>")
                mb = re.search(r"<tbody\b[^>]*>(.*)</tbody>", h, re.I | re.S)
                if cut >= 0 and mb:
                    out[-1] = DC_TPL.sub("", a[:cut] + mb.group(1) + a[cut:])
                    n += 1
                    continue
        out.append(h)
    return out, n


# ── 묶음 유지 ───────────────────────────────────────────────────────────
# 맥락상 이어지는 것은 한 쪽에 둔다(2026-12-04 사용자 결정). 묶음은 부모 블록
# (○ 항목·번호 문단·표제)과 그 뒤에 딸린 블록(▶ · 가.나. · ①② · ※ · ⇨ · 인용)이다.
#  ① 다음 쪽 첫머리에 앞 묶음의 꼬리가 2블록 이하로 남으면 앞 쪽으로 끌어올린다.
#     서식의 채움 맞춤이 줄간(1.70까지)과 쪽 간격(0.6배까지)을 줄여 받아 준다.
#  ② ※ 단서는 바로 앞 블록과 떨어지지 않는다 — 혼자 넘어갔으면 끌어올린다.
#  ③ 끌어올릴 수 없으면 묶음 전체를 다음 쪽으로 넘긴다. 단, 앞 쪽이 줄간 2.00 안에서
#     95% 를 채울 수 있을 때만. 부모만 쪽 바닥에 홀로 남은 경우도 넘긴다.
# 줄바꿈은 바꾸지 않는다 — 블록을 쪽 사이에서 옮기기만 한다.
CHILD_CLS = {"t", "k", "n", "r", "quote", "k2", "n2"}


def is_child(b, prev):
    cls = set((b.get("cls") or "").split())
    if cls & CHILD_CLS:
        return True
    # 「○ 확인된 사실」 같은 표제성 ○ 바로 뒤의 표·그림은 그 ○ 에 딸린다
    return (b.get("tag") in ("TABLE", "FIGURE") and prev is not None
            and "o" in (prev.get("cls") or "").split())


def stack(bs, key="N"):
    used, prev = 0.0, 0.0
    for j, b in enumerate(bs):
        m = b[key]
        used += (m["mt"] if j == 0 else max(prev, m["mt"])) + m["h"]
        prev = m["mb"]
    return used


def keep_units(pr, doc, page_html, fs, lh, avail, quiet=False):
    flat_html = [h for pg in page_html for h in pg]
    src = doc.render([flat_html])
    n_meas = pr.probe(src, fs, lh)
    m_meas = pr.probe(src, fs, min(lh, LH_MIN), gap=GAP_MIN)
    nk = [k for p in n_meas["pages"] for k in p["kids"]]
    mk = [k for p in m_meas["pages"] for k in p["kids"]]
    if not (len(nk) == len(mk) == len(flat_html)):
        raise SystemExit("묶음 유지: 블록 수가 안 맞는다")
    blocks = []
    for i, (a, b, h) in enumerate(zip(nk, mk, flat_html)):
        blocks.append({"i": i, "tag": a["tag"], "cls": a["cls"], "html": h,
                       "N": a, "M": b, "h": a["h"], "mt": a["mt"], "mb": a["mb"],
                       "break": 'data-break="page"' in h})
    for i, b in enumerate(blocks):
        b["child"] = i > 0 and is_child(b, blocks[i - 1])

    pages, k = [], 0
    for pg in page_html:
        pages.append(blocks[k:k + len(pg)])
        k += len(pg)

    # 앞 쪽이 줄간을 2.00 까지 늘려 95% 에 닿으려면 지금(본래 줄간) 몇 % 는 있어야 하나
    min_keep = BAND_LO * lh / LH_MAX + 0.02
    moves = []
    for _ in range(40):
        changed = False
        for p in range(len(pages) - 1):
            cur, nxt = pages[p], pages[p + 1]
            if not nxt or not nxt[0]["child"] or nxt[0]["break"]:
                continue
            tail = []
            for b in nxt:
                if b["child"]:
                    tail.append(b)
                else:
                    break
            head_at = len(cur)
            while head_at > 0 and cur[head_at - 1]["child"]:
                head_at -= 1
            head_at = max(0, head_at - 1)            # 부모 블록까지
            on_cur = cur[head_at:]
            note_only = "n" in nxt[0]["cls"].split() and len(tail) > 2

            pull = tail if len(tail) <= 2 else (tail[:1] if note_only else [])
            if pull and stack(cur + pull, "M") <= cap(avail):
                pages[p] = cur + pull
                pages[p + 1] = nxt[len(pull):]
                moves.append(f"{p + 2}쪽 첫머리 {len(pull)}블록 → {p + 1}쪽으로 끌어올림")
                changed = True
            elif (len(tail) <= 2 or len(on_cur) == 1) and head_at > 0:
                # 묶음 바로 위가 제목(h2·h3)이면 제목도 함께 넘긴다 — 제목만 쪽 바닥에
                # 홀로 남기지 않는다(2026-08 두 번 지적, 12-07 시험으로 확인해 고침)
                cut = head_at
                while cut > 0 and keep_with_next(cur[cut - 1]):
                    cut -= 1
                if cut == 0 or stack(cur[:cut]) / avail < min_keep:
                    continue
                pages[p] = cur[:cut]
                pages[p + 1] = cur[cut:] + nxt
                moves.append(f"{p + 1}쪽 바닥 묶음 {len(cur) - cut}블록 → {p + 2}쪽으로 넘김")
                changed = True
            else:
                continue
            # 넘친 뒤쪽은 다시 담는다
            rest = [b for pg in pages[p + 1:] for b in pg]
            pages = pages[:p + 1] + [pg for pg in pack(rest, avail) if pg]
            break
        if not changed:
            break
    if moves and not quiet:
        print("  ⋯ 묶음 유지: " + " / ".join(moves))
    return [[b["html"] for b in pg] for pg in pages if pg]


# ── 합격 기준 ───────────────────────────────────────────────────────────
# 문서 하나가 "제대로 조판됐다"고 말할 수 있는 조건. 이걸 통과하지 못하면
# 사람이 봐야 한다 — 도구가 더 할 수 있는 게 없다는 뜻이다.
MIN_FILL = 0.92        # 마지막 쪽을 뺀 모든 쪽
MIN_BODY_PX = 13.0     # 인쇄해서 읽는 문서의 하한


def judge(pages, fs, squeezable=(), stretchable=()):
    """합격이면 빈 목록, 아니면 걸린 까닭들. squeezable 은 서식의 채움 맞춤이
    줄간·쪽 간격을 줄여 받아 주는 쪽(묶음 유지로 끌어올린 쪽)이다."""
    why = []
    over = [p["page"] for p in pages if p["usedPx"] > p["availPx"] + EPS
            and p["page"] not in squeezable]
    if over:
        why.append(f"{', '.join(map(str, over))}쪽이 넘쳐 잘린다 — 한 블록이 한 쪽보다 크다")
    loose = [p["page"] for p in pages[:-1] if p["fillPct"] < MIN_FILL * 100
             and p["page"] not in stretchable]
    if loose:
        why.append(f"{', '.join(map(str, loose))}쪽이 {MIN_FILL*100:.0f}% 미만 — "
                   f"나눌 수 없는 표·제목 덩어리가 걸렸다. 그 자리를 사람이 본다")
    if fs < MIN_BODY_PX:
        why.append(f"본문 {fs:g}px — {MIN_BODY_PX:g}px 아래로 줄여야 들어간다는 것은 "
                   f"원고가 긴 것이다. 원고를 줄이거나 쪽수를 늘린다")
    return why


def verdict(pct, over):
    if over:
        return "★ 넘침"
    if pct >= 92:
        return "적정"
    if pct >= 80:
        return "조금 빈다"
    return "비었다"


def table(title, meas_pages, note=""):
    print(f"\n■ {title} — A4 {len(meas_pages)}쪽{note}")
    print(f"  {'쪽':<4}{'채움률':>8}{'남은 여백':>11}   판정")
    for p in meas_pages:
        over = p["usedPx"] > p["availPx"] + EPS
        left = max(0.0, p["availPx"] - p["usedPx"]) / 3.779527559
        print(f"  {p['page']:<4}{p['fillPct']:>7.1f}%{left:>9.0f}mm   "
              f"{verdict(p['fillPct'], over)}")
    avg = sum(p["fillPct"] for p in meas_pages) / len(meas_pages)
    print(f"  평균 {avg:.1f}%")


# ── 조판값(본문크기·줄간) 탐색 ───────────────────────────────────────────
def _range(html, key, fallback):
    """속성 패널 정의(data-props)에서 min·max·step 을 그대로 읽는다.

    서식마다 허용 범위가 다르고(formal 은 12.0~15.0px), 앞으로 바뀔 수도 있다.
    코드에 베껴 두면 어긋나므로 문서에서 읽는다."""
    # key 는 이미 &quot; 로 끝난다(예: &quot;bodySize&quot;). 여기에 &quot; 를 또
    # 붙이면 영영 안 맞아 늘 fallback 으로 떨어졌다(2026-12-03 발견, 12-07 수정).
    m = re.search(re.escape(key) + r":\s*\{[^}]*?&quot;min&quot;:\s*([\d.]+)[^}]*?"
                  r"&quot;max&quot;:\s*([\d.]+)[^}]*?&quot;step&quot;:\s*([\d.]+)", html)
    if not m:
        return fallback
    lo, hi, step = (float(x) for x in m.groups())
    if step <= 0 or hi < lo:
        return fallback
    out, v = [], lo
    while v <= hi + 1e-9 and len(out) < 40:
        out.append(round(v, 3))
        v += step
    return out


def grid_for(doc):
    sizes = _range(doc.src, "&quot;bodySize&quot;", [12.5, 13.0, 13.5, 14.0, 14.5, 15.0, 15.5])
    spacings = _range(doc.src, "&quot;lineSpacing&quot;", [1.70, 1.75, 1.80, 1.85, 1.90, 1.95, 2.00])
    return sizes, spacings


def score(pages, fs, lh, target=None):
    """좋은 조판의 차례 — 쪽수가 적을수록, 그다음 글자가 클수록, 그다음 덜 헐거울수록.

    본문크기를 채움률보다 앞에 둔다. 인쇄해서 사람이 읽는 문서라 2%p 더 채우자고
    본문을 12.5px 로 줄이는 것은 남는 장사가 아니다.

    줄 피치(크기×줄간)가 아니라 **크기 자체**로 견준다. 12.5px/1.95 와
    13.5px/1.80 은 피치가 같지만 읽기는 전혀 다르다 — 글자가 큰 쪽이 낫다.
    """
    # 마지막 쪽은 남는 내용만큼만 차는 꼬리라 판정에서 뺀다. 넣으면 꼬리가
    # 헐겁다는 이유로 본문을 쓸데없이 줄이는 쪽을 고르게 된다.
    fills = [p["fill"] for p in pages]
    body = fills[:-1] or fills
    # 쪽 수 목표를 못 맞추면 글자 크기보다 「덜 넘치는 것」이 먼저다. 그래야 몇 줄을
    # 줄이면 되는지가 가장 작게 나오고, 원고를 줄인 뒤 다시 돌리면 그때 큰 글자를 고른다.
    over = sum(fills[target:]) if target and len(pages) > target else 0.0
    return (len(pages), over, -fs, -lh, -min(body))


def measure_pack(pr, doc, fs, lh, base, blocks=None):
    """주어진 조판값으로 재고 나눈 결과를 돌려준다."""
    bl = doc.blocks if blocks is None else blocks
    src = doc.src if blocks is None else doc.render([bl])
    meas = pr.probe(src, None if base else fs, None if base else lh)
    flat = [k for p in meas["pages"] for k in p["kids"]]
    if len(flat) != len(bl):
        raise SystemExit(f"블록 수가 안 맞는다 — 잰 것 {len(flat)}, 읽은 것 {len(bl)}")
    avail = min(p["availPx"] for p in meas["pages"])
    for k, raw in zip(flat, bl):
        k["html"] = raw
        k["break"] = 'data-break="page"' in raw or "data-break='page'" in raw
    packed = pack(flat, avail)
    pages = []
    for i, pg in enumerate(packed, 1):
        used = 0.0
        prev_mb = 0.0
        for j, b in enumerate(pg):
            used += (b["mt"] if j == 0 else max(prev_mb, b["mt"])) + b["h"]
            prev_mb = b["mb"]
        pages.append({"page": i, "availPx": avail, "usedPx": used,
                      "fillPct": round(used / avail * 100, 1),
                      "fill": used / avail,
                      "html": [b["html"] for b in pg]})
    return pages


def sweep(pr, doc, cur_pages, cur, blocks, avail, no_split, target=None):
    """속성 패널 범위 안에서 더 나은 본문크기·줄간을 찾는다.

    한 쪽 줄이는 것이 첫째 목표다. 높이는 본문크기·줄간에 대체로 비례하므로
    필요한 축소비를 어림한 뒤, **그 안에 드는 것 중 가장 큰 글자부터** 재본다.
    전 조합(49가지)을 다 재면 느려서 여섯 개만 본다.
    """
    sizes, spacings = grid_for(doc)
    # 합격선(13px) 아래는 후보에서 뺀다. 속성 패널 눈금은 12.5px 부터라 그대로 두면
    # 긴 보고서가 12.5px 로 줄고 judge() 에서 불합격이 났다(2026-12-03 인사이동 문서).
    sizes = [x for x in sizes if x >= MIN_BODY_PX] or sizes
    dfs, dlh = cur
    total = sum(p["fill"] for p in cur_pages)      # 내용 전체가 몇 쪽어치인가
    want = max(1, int(total))
    if target and target < len(cur_pages):
        want = target                              # 쪽 수 목표가 있으면 그게 먼저다
    need = want / total if total else 1.0

    base = dfs * dlh
    small = dfs < MIN_BODY_PX      # 이미 13px 아래로 새겨진 문서 — 키우는 것이 먼저다
    cands = []
    for fs in sizes:
        for lh in spacings:
            if (fs, lh) == (dfs, dlh):
                continue
            est = (fs * lh) / base
            if est > need * 1.04 and not small:    # 지금보다 쪽이 늘 만한 것은 뺀다
                continue
            # 이 조판이면 내용이 몇 쪽어치가 되는지 어림. 먼저 쪽수로 묶고,
            # 같은 쪽수 안에서 큰 글자부터 본다. 큰 글자만 훑으면 쪽이 줄어드는
            # 조합을 영영 못 만나고, 작은 것만 훑으면 쓸데없이 작아진다.
            pred = math.ceil(total * est - 1e-9)
            cands.append((pred, -fs, -lh, fs, lh))
    cands.sort()

    best = (score(cur_pages, dfs, dlh, target), dfs, dlh, cur_pages, blocks)
    if small:
        # 13px 아래인 지금 값은 쪽이 적어도 고르지 않는다 — 합격선 안의 후보가 이긴다
        best = ((float("inf"),), dfs, dlh, cur_pages, blocks)
    for n, (_pred, _a, _b, fs, lh) in enumerate(cands):
        if n >= (12 if target else 8):
            break
        # 조판값이 바뀌면 줄바꿈이 달라져 자를 자리도 달라진다. 지금 조판에서 만든
        # 쪼개기를 물려받으면 안 되므로, 후보마다 나누지 않은 원본에서 다시 시작한다.
        bl = list(doc.blocks)
        if not no_split:
            bl, _n = refit(pr, doc, bl, fs, lh, avail, rounds=4, quiet=True)
        pages = measure_pack(pr, doc, fs, lh, base=False, blocks=bl)
        if any(p["fill"] > 1.0 for p in pages):
            continue
        sc = score(pages, fs, lh, target)
        if sc < best[0]:
            best = (sc, fs, lh, pages, bl)
    return best[1], best[2], best[3], best[4]


def apply_typography(html, fs, lh):
    """고른 조판값을 문서에 새긴다 — 로컬 렌더·PDF 와 Claude Design 슬라이더 양쪽.

    네 군데를 함께 고쳐야 한다. @property 의 initial-value 두 개는 속성 패널
    바인딩이 안 붙는 경로(로컬 브라우저·PDF 내보내기)를 맡고, 문서 끝 x-dc
    블록의 data-props 기본값과 renderVals 의 `?? 14` 는 Claude Design 안에서
    {{ bodyFs }} 를 무엇으로 채울지를 정한다. 머리말만 고치면 Claude Design 이
    옛 값으로 되돌려 놓아 쪽 나눔이 어긋난다."""
    out, missed = html, []
    for pat, rep, label in (
        (r"(@property --body-fs \{[^}]*initial-value:)\s*[\d.]+px", rf"\g<1>{fs}px", "@property --body-fs"),
        (r"(@property --body-lh \{[^}]*initial-value:)\s*[\d.]+", rf"\g<1>{lh}", "@property --body-lh"),
        (r"(var\(--body-fs,)\s*[\d.]+px", rf"\g<1>{fs}px", "var(--body-fs) 폴백"),
        (r"(var\(--body-lh,)\s*[\d.]+", rf"\g<1>{lh}", "var(--body-lh) 폴백"),
        (r"(&quot;bodySize&quot;:[^}]*&quot;default&quot;:)\s*[\d.]+", rf"\g<1> {fs}", "속성 패널 bodySize"),
        (r"(&quot;lineSpacing&quot;:[^}]*&quot;default&quot;:)\s*[\d.]+", rf"\g<1> {lh}", "속성 패널 lineSpacing"),
        (r"(this\.props\.bodySize \?\?)\s*[\d.]+", rf"\g<1> {fs}", "renderVals bodySize"),
        (r"(this\.props\.lineSpacing \?\?)\s*[\d.]+", rf"\g<1> {lh}", "renderVals lineSpacing"),
    ):
        new, n = re.subn(pat, rep, out)
        if n == 0:
            missed.append(label)
        out = new
    return out, missed


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    dry = "--dry" in sys.argv
    no_sweep = "--no-sweep" in sys.argv
    no_split = "--no-split" in sys.argv
    no_keep = "--no-keep" in sys.argv
    target = None
    for a in sys.argv[1:]:
        if a.startswith("--pages="):
            try:
                target = int(a.split("=", 1)[1])
            except ValueError:
                raise SystemExit("--pages=N 의 N 은 쪽 수(정수)다")
            if target < 1:
                raise SystemExit("--pages=N 의 N 은 1 이상이다")
    if len(args) != 1:
        raise SystemExit(__doc__)
    path = os.path.abspath(args[0])
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    doc = Doc(path)
    pr = Prober(repo)
    pr.asset_dir = os.path.dirname(path)
    try:
        before = pr.probe(doc.src)
        table(f"{os.path.basename(path)}  ← 지금", before["pages"],
              f"  ·  목표 {target}쪽" if target else "")

        # 0) 지난 회차가 남긴 것을 걷어 낸다 — 브라우저 표시(data-dc-tpl)와,
        #    나란히 남은 표 조각(합쳐 원래 표로 돌린다)
        leaked = sum(len(DC_TPL.findall(b)) for b in doc.blocks)
        doc.blocks = [DC_TPL.sub("", b) for b in doc.blocks]
        doc.blocks, rejoined = rejoin_tables(doc.blocks)
        if leaked or rejoined:
            doc.src = doc.render([doc.blocks])
        if rejoined:
            print(f"\n  ⋯ 지난번에 나눈 표 조각 {rejoined}곳을 다시 합쳤다")

        # 지금 문서에 실제로 박혀 있는 조판값. 눈금의 기본값이 아니라
        # 렌더에서 읽는다 — 한 번 fit 한 문서는 값이 이미 바뀌어 있다.
        dfs, dlh = before["bodyFs"], round(before["bodyLh"], 2)
        fs, lh = dfs, dlh
        avail = min(p["availPx"] for p in before["pages"])

        # 1) 쪽 경계에 걸린 블록을 나눈다. 쪽 아래에 3~4줄짜리 문단 하나가
        #    안 들어가서 20mm 넘게 비는 것이 가장 흔한 낭비다.
        blocks = list(doc.blocks)
        if not no_split:
            blocks, _n = refit(pr, doc, blocks, fs, lh, avail)
        pages = measure_pack(pr, doc, fs, lh, base=no_split and True or False,
                             blocks=None if no_split else blocks)

        # 2) 그래도 마지막 쪽이 헐겁거나 어디든 넘치면 조판값까지 맞춰 본다
        over_target = bool(target) and len(pages) > target
        need_sweep = (not no_sweep and len(pages) > 1
                      and (pages[-1]["fill"] < 0.80 or over_target or fs < MIN_BODY_PX
                           or any(p["fill"] > 1.0 for p in pages)))
        if need_sweep:
            why_sweep = ('목표 ' + str(target) + '쪽에 맞추려고' if over_target else
                         f'본문 {fs:g}px 가 합격선(13px) 아래라' if fs < MIN_BODY_PX else '마지막 쪽이 헐거워')
            print(f"\n  ⋯ {why_sweep}"
                  " 본문크기·줄간을 함께 맞춰 보는 중")
            fs, lh, pages, blocks = sweep(pr, doc, pages, (dfs, dlh),
                                          blocks, avail, no_split, target)

        page_html = [p["html"] for p in pages]
        if not no_keep:
            page_html = keep_units(pr, doc, page_html, fs, lh, avail)
        out = restore_assets(doc.render(page_html), pr.asset_back)
        if (fs, lh) != (dfs, dlh):
            # 문서 전체를 손봐야 한다. @property 는 머리말에 있지만 x-dc 의
            # 속성 기본값(data-props · renderVals 의 ?? 14)은 </doc-page> 뒤에
            # 있고, 그쪽이 {{ bodyFs }} 를 되돌려 놓아 조판이 어긋난다.
            out, missed = apply_typography(out, fs, lh)
            if missed:
                print("  ! 조판값을 못 새긴 곳: " + ", ".join(missed))

        # 글자가 새지 않았는지 문서 전체로 한 번 더 검산한다
        if body_text("".join(doc.blocks)) != \
           body_text("".join(b for pg in page_html for b in pg)):
            raise SystemExit("본문 글자가 달라졌다 — 쪼개기가 잘못됐다. 파일은 건드리지 않았다.")

        after = pr.probe(out)
        # 넘친 것처럼 재지는 쪽도 서식이 줄간(1.70)·간격(0.6배)을 줄이면 들어가는지 본다
        tight = pr.probe(out, fs, min(lh, LH_MIN), gap=GAP_MIN)
        squeezable = {q["page"] for q in tight["pages"]
                      if q["usedPx"] <= q["availPx"] - SAFETY}
        # 묶음을 넘겨 헐거워진 쪽은 서식이 줄간을 2.00 까지 늘려 95% 에 닿는지 본다
        wide = pr.probe(out, fs, max(lh, LH_MAX))
        stretchable = {q["page"] for q in wide["pages"] if q["fillPct"] >= BAND_LO * 100}
        note = f"  ·  본문 {fs:g}px / 줄간 {lh:g}"
        table(f"{os.path.basename(path)}  → 재배치", after["pages"], note)

        if before["pageCount"] != after["pageCount"]:
            print(f"\n  쪽수 {before['pageCount']} → {after['pageCount']}")

        # 합격 기준 — 통과 못 하면 사람이 볼 자리를 짚어 준다
        why = judge(after["pages"], fs, squeezable, stretchable)
        if target and after["pageCount"] > target:
            extra = sum(q["usedPx"] for q in after["pages"][target:])
            why.insert(0, f"목표 {target}쪽을 못 맞췄다 — {after['pageCount']}쪽(본문 {fs:g}px / 줄간 {lh:g}). "
                          f"최소 약 {math.ceil(extra / (fs * lh))}줄(이 조판 기준)을 줄여야 한다. 원고 줄이기 후보를 만들어 "
                          f"승인받는다(STYLE.md 「쪽 수를 정해 주면」)")
        sq = [q["page"] for q in after["pages"]
              if q["usedPx"] > q["availPx"] + EPS and q["page"] in squeezable]
        if sq:
            print(f"\n  ※ {', '.join(map(str, sq))}쪽은 묶음을 지키느라 꽉 찼다 — 서식의 채움 맞춤이 "
                  f"줄간·쪽 간격을 줄여 받는다(화면·PDF 기준)")
        if why:
            print("\n  ✗ 불합격")
            for w in why:
                print(f"    · {w}")
        else:
            print(f"\n  ✓ 합격 — 잘린 쪽 없음 / 마지막 쪽 뺀 모든 쪽 "
                  f"{MIN_FILL*100:.0f}% 이상 / 본문 {fs:g}px / 글자 그대로")

        if dry:
            print("\n  --dry 라 파일은 그대로 두었다.")
            return
        shutil.copy(path, path + ".bak")
        with open(path, "w", encoding="utf-8") as f:
            f.write(out)
        print(f"\n  고쳤다: {path}\n  원본: {path}.bak")
    finally:
        pr.close()


if __name__ == "__main__":
    main()
