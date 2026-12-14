"""site/method.md(공부 노트) → site/method.html. 공부 노트 화면이 불러와 <article id="note"> 안만 붙인다. md를 고치면 이 스크립트를 다시 실행한다.
주소로 직접 열면(예전 링크 등) 스타일 없는 조각 대신 사이트의 공부 노트 화면(/#method)으로 넘어간다."""
import sys
from pathlib import Path

import markdown

d = Path(__file__).resolve().parent / "site"
import re
src = (d / "method.md").read_text()
try:  # 자료 기간 자리표시자({{DATA_START_KO}}·{{DATA_END_KO}}) ← results/today.json header(배포 때마다 갱신되므로 날짜를 손으로 적지 않는다)
    import json
    _h = json.load(open(d.parent / "results" / "today.json"))["header"]
    _ko = lambda x: f"{int(x[:4])}년 {int(x[5:7])}월 {int(x[8:10])}일"
    src = src.replace("{{DATA_START_KO}}", f"{int(_h['start'][:4])}년").replace("{{DATA_END_KO}}", _ko(_h["end"]))
except Exception as e:  # noqa: BLE001
    print("자료 기간 치환 실패:", e, file=sys.stderr)
src = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", src)  # 한글 조사 앞 ** 굵게 처리
html = markdown.markdown(src, extensions=["tables", "sane_lists", "md_in_html"])
html = re.sub(r"<p>(<img [^>]*src=\"([^\"]+)\"[^>]*>)</p>\s*<p><em>(.*?)</em></p>", r'<figure class="nfig"><a class="zoom" target="_blank" href="\2" title="크게 보기">\1</a><figcaption>\3</figcaption></figure>', html, flags=re.S)
html = html.replace("<img ", '<img loading="lazy" ')
for h in re.findall(r"<h2>(.*?)</h2>", html):
    m = re.match(r"(\d+)\.", h)
    hid = f"n{m.group(1)}" if m else "n0"
    html = html.replace(f"<h2>{h}</h2>", f'<h2 id="{hid}">{h}</h2>', 1)
html = html.replace("<table>", '<div class="tablebox"><table class="grid small">').replace("</table>", "</table></div>")
html = html.replace("<a href=", '<a target="_blank" rel="noopener noreferrer" href=')
page = (
    '<!doctype html>\n<html lang="ko">\n<head>\n<meta charset="utf-8">\n'
    '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
    '<meta name="robots" content="noindex, nofollow">\n'
    '<meta http-equiv="refresh" content="0; url=./#method">\n'
    '<title>공부 노트 · 농산물 시세 예측</title>\n'
    '<link rel="icon" href="favicon.svg" type="image/svg+xml">\n'
    '<link rel="stylesheet" href="style.css">\n</head>\n<body>\n'
    '<main class="wrap"><p class="card-sub"><a href="./#method">농산물 시세 예측 — 공부 노트 화면으로 가기</a></p>\n'
    f'<article id="note" class="card prose">\n{html}\n</article></main>\n</body>\n</html>\n'
)
(d / "method.html").write_text(page)
print("method.html", len(html))
