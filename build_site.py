#!/usr/bin/env python3
"""Build the Kansai 2027 trip website from the Obsidian itinerary note.

Single source of truth: the Markdown note in Obsidian.
Run:  python3 build_site.py          (one-off rebuild)
      python3 build_site.py --watch  (rebuild whenever the note changes)

Output: index.html + data.json next to this script.
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import sys
import time
from collections import Counter
from datetime import date as _date
from html import escape

ROOT = pathlib.Path(__file__).resolve().parent
REFS_ROOT = ROOT.parent.parent / "refs"
DEFAULT_NOTE = pathlib.Path(
    "/Users/richard/Library/CloudStorage/SynologyDrive-HermesAgent/Obsidian/Travel/2027關西_5天4夜_完整版.md"
)
DEFAULT_FOOD_NOTE = pathlib.Path(
    "/Users/richard/Library/CloudStorage/SynologyDrive-HermesAgent/Obsidian/Travel/20261117_關西美食候選清單.md"
)
NOTE = DEFAULT_NOTE
FOOD_NOTE = DEFAULT_FOOD_NOTE
SITE_META = ROOT / "site_meta.json"

FOOD_REGIONS = ["大阪", "京都", "神戶"]
FOOD_REGION_COLORS = {
    "大阪": "#E85D04",
    "京都": "#0072BC",
    "神戶": "#6F2C91",
}
FOOD_NOTE_MAX_LEN = 80

LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^)]+)\)")


# ---------------------------------------------------------------- parsing helpers
def strip_md_links(text: str) -> str:
    return LINK_RE.sub(lambda m: m.group(1), text)


def extract_links(text: str) -> list[dict]:
    return [{"text": m.group(1), "url": m.group(2)} for m in LINK_RE.finditer(text)]


def parse_frontmatter(text: str) -> tuple[dict, str]:
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    raw = text[3:end]
    body = text[end + 4 :]
    meta: dict = {}
    for line in raw.splitlines():
        m = re.match(r"^([a-z_]+):\s*(.*)$", line)
        if m:
            meta[m.group(1)] = m.group(2).strip()
    return meta, body


def parse_table(lines: list[str]) -> list[list[str]]:
    """Parse one or more Markdown tables.

    A row immediately followed by a separator row is a header and must be
    dropped — not just the first header in the file. This keeps a second table
    inside the same Day/Plan from turning its header into an itinerary row.
    """
    rows: list[list[str]] = []
    header_idx: set[int] = set()
    for line in lines:
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            if rows:
                header_idx.add(len(rows) - 1)
            continue
        rows.append(cells)
    return [r for i, r in enumerate(rows) if i not in header_idx]


def section(body: str, start_pat: str, stop_pat: str = r"\n## ") -> str:
    m = re.search(start_pat, body)
    if not m:
        return ""
    rest = body[m.end() :]
    s = re.search(stop_pat, rest)
    return rest[: s.start()] if s else rest


def parse_bullet(text: str) -> dict:
    clean = re.sub(r"^[-*]\s+", "", text.strip())
    links = extract_links(clean)
    plain = LINK_RE.sub("", clean)
    plain = re.sub(r"\*\*(.+?)\*\*", r"\1", plain)
    plain = re.sub(r"\[[ xX]\]\s*", "", plain)
    plain = re.sub(r"[｜|](\s*[｜|])+", "｜", plain)
    plain = re.sub(r"(\s*[｜|/／]\s*)+$", "", plain)
    plain = re.sub(r"\s+([；。，、])", r"\1", plain)
    plain = re.sub(r"^[\s｜|/／]+|[\s｜|/／]+$", "", plain)
    if not plain.strip("｜|/／ 　"):
        plain = ""
    return {"text": plain.strip(), "links": links, "raw": clean}


# ---------------------------------------------------------------- day parsing
DAY_RE = re.compile(r"^### Day (\d+)｜(\d{4}-\d{2}-\d{2})（(.)）\s*(.+)$", re.M)


def split_outside(text: str, sep: str) -> list[str]:
    """Split on sep only when not inside （）()【】「」."""
    out, buf, depth = [], [], 0
    for ch in text:
        if ch in "（(【「":
            depth += 1
        elif ch in "）)】」":
            depth = max(0, depth - 1)
        if ch == sep and depth == 0:
            out.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    out.append("".join(buf))
    return out


NODE_RE = re.compile(r"^- \*\*(.+?)\*\*\s*(.*)$")


def parse_nodes(block: str) -> list[dict]:
    """節點格式：`- **時間** 行程`，下面接 `> [!note]- 移動方式` 與細節行。
    回傳與 parse_table 相同的 row 結構，另加 details（收合內容）。"""
    rows: list[dict] = []
    cur = None
    for ln in block.splitlines():
        m = NODE_RE.match(ln.strip())
        if m and not ln.strip().startswith("- **Day"):
            time = m.group(1).strip()
            act = m.group(2).strip()
            mm = re.search(r"\[📍\]\((https?://(?:www\.google\.com/maps|maps\.google\.com|maps\.app\.goo\.gl|goo\.gl/maps)[^)]+)\)", act)
            if mm:
                act = act.replace(mm.group(0), "").strip()
            optional = "（可選）" in time or "(可選)" in time
            time = time.replace("（可選）", "").replace("(可選)", "").strip()
            cur = {"time": time, "transport": "", "activity": act, "note": "",
                   "optional": optional, "map": mm.group(1) if mm else "", "details": []}
            rows.append(cur)
            continue
        if cur is None:
            continue
        s = ln.strip()
        if s.startswith("> [!note]-"):
            cur["transport"] = s[len("> [!note]-"):].strip()
        elif s.startswith("> "):
            txt = s[2:].strip()
            if txt and txt not in {"—", "-", "–"}:
                cur["details"].append(txt)
    return rows


def parse_meals(block: str, day_no: int) -> list[dict]:
    meals = []
    for line in block.splitlines():
        if not line.startswith("- **Day"):
            continue
        m = re.match(r"- \*\*Day (\d+) (\S+?)｜(.+?)\*\*[:：](.*)$", line)
        if not m or int(m.group(1)) != day_no:
            continue
        slot, area, rest = m.group(2), m.group(3), m.group(4)
        items, extra = [], []
        for part in split_outside(rest, "；"):
            part = part.strip()
            if not part:
                continue
            # a trailing sentence after 。 is a meal-level note, not part of the shop
            head, dot, tail = part.partition("。")
            if dot and tail.strip():
                extra.append(strip_md_links(tail).strip())
                part = head
            nm = re.search(r"\*\*(.+?)\*\*", part)
            name = nm.group(1) if nm else strip_md_links(part)[:18]
            detail = LINK_RE.sub("", part)
            detail = re.sub(r"\*\*.+?\*\*", "", detail)
            detail = re.sub(r"\s+([；。，、])", r"\1", detail)
            detail = re.sub(r"(\s*[｜|/／]\s*)+$", "", detail)
            for _ in range(3):
                detail = re.sub(r"[。；;、\s]*(官方|介紹|預約|Map|地圖|官網)[。；;、\s]*$", "", detail)
            detail = detail.strip(" 　。；;、")
            detail = re.sub(r"^[（(]\s*", "", detail)
            if detail.count("）") > detail.count("（"):
                detail = detail.rstrip("）) ")
                detail = re.sub(r"）(?=(\s*　?\s*點餐)|\s*$)", "", detail, count=1)
            detail = detail.strip(" （）()")
            missing = (detail.count("（") + detail.count("(")) - (detail.count("）") + detail.count(")"))
            if missing > 0:
                detail = detail + "）" * missing
            # 類型｜細節：把「類型」抽成標籤，其餘才是說明
            tm = re.match(r"^([^｜|]{1,14})[｜|](.+)$", detail)
            mtype = ""
            if tm:
                mtype, detail = tm.group(1).strip(), tm.group(2).strip()
            items.append({"name": name, "type": mtype, "detail": detail, "links": extract_links(part)})
        meals.append({"slot": slot, "area": area, "items": items, "note": " ".join(extra)})
    return meals


def clean_cell(text: str) -> str:
    text = strip_md_links(text)
    text = text.replace("**", "")
    return text.strip()


def row_of(r: list[str]) -> dict:
    raw_act = r[2] if len(r) > 2 else ""
    mm = re.search(r"\[📍\]\((https://www\.google\.com/maps/[^)]+)\)", raw_act)
    cells = [clean_cell(c) for c in r]
    # A literal `|` inside a cell splits it into extra columns. Keep those
    # bytes in the note instead of silently dropping the tail of the row.
    if len(cells) > 4:
        cells = cells[:3] + ["／".join(c for c in cells[3:] if c)]
    while len(cells) < 4:
        cells.append("")
    time = cells[0]
    optional = "（可選）" in time or "(可選)" in time
    time = time.replace("（可選）", "").replace("(可選)", "").strip()
    activity = cells[2].replace("📍", "").strip()
    note = cells[3].replace("📍", "").strip()
    return {"time": time, "transport": cells[1], "activity": activity, "note": note,
            "optional": optional, "map": mm.group(1) if mm else ""}


def merge_node_table_rows(table_rows: list[dict], node_rows: list[dict]) -> list[dict]:
    """Keep node rows (with meals/details) and add table-only rows.

    Node format used to win outright, which silently dropped any table in the
    same day. Exact duplicates are merged; distinct rows are all retained and
    the frontend still sorts by time.
    """
    merged: list[dict] = []
    seen: dict[tuple[str, str], dict] = {}
    for row in table_rows + node_rows:
        key = (row.get("time", ""), row.get("activity", ""))
        if key in seen:
            old = seen[key]
            for field in ("transport", "note", "map"):
                if not old.get(field) and row.get(field):
                    old[field] = row[field]
            continue
        seen[key] = row
        merged.append(row)
    return merged


def _attach_meal_sources(days: list[dict]) -> list[dict]:
    """每道餐點補上可點來源（網誌／Tabelog／官方），資料存在 meal_sources.json。"""
    path = ROOT / "meal_sources.json"
    try:
        src = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return days
    def _canon(u: str) -> str:
        """只把 tabelog 的評論／菜單／照片子頁導回店家主頁；其他網域（含地圖 query）原樣保留。"""
        if "tabelog.com" not in u:
            return u
        base = u.split("?")[0].rstrip("/")
        return re.sub(r"/(dtlrvwlst|dtlmenu|dtlphotolst|menu)(/.*)?$", "", base)

    HOST_LABEL = {
        "osakatonkatsu.com": "官網",
        "threads.com": "社群",
        "www.threads.com": "社群",
        "premiumoutlets.co.jp": "商場頁",
        "www.premiumoutlets.co.jp": "商場頁",
    }

    for d in days:
        for m in d.get("meals", []):
            for it in m.get("items", []):
                links = [dict(l) for l in it.get("links", [])]
                for e in (src.get(it["name"]) or []):
                    links.append({"text": e.get("text") or e.get("label") or "來源", "url": e["url"]})

                # 正規化：tabelog 子頁回主頁；官網／商場／社群標籤校正；去重
                out, bykey = [], {}
                RANK = {"官網": 0, "官方": 0, "商場頁": 1, "Tabelog": 2, "預約": 3, "介紹": 4, "網誌": 5}
                for l in links:
                    url = _canon(l["url"])
                    host = url.split("/")[2] if "//" in url else ""
                    if host in HOST_LABEL and l["text"] in ("網誌", "官方", "Tabelog", "介紹"):
                        l["text"] = HOST_LABEL[host]
                    if host.endswith("osakatonkatsu.com"):
                        l["text"] = "官網"
                    l["url"] = url
                    key = url.rstrip("/")
                    if key in bykey:
                        old = bykey[key]
                        if RANK.get(l["text"], 9) < RANK.get(old["text"], 9):
                            old["text"] = l["text"]
                        continue
                    bykey[key] = l
                    out.append(l)

                # 同標籤「總站＋分店頁」只留分店頁
                for label in ("官網", "官方", "商場頁"):
                    same = [l for l in out if l["text"] == label]
                    for a in list(same):
                        if any(b is not a and b["url"].startswith(a["url"].rstrip("/") + "/") for b in same):
                            if a in out:
                                out.remove(a)
                it["links"] = out
    return days


def _attach_meal_desc(days: list[dict]) -> list[dict]:
    """餐點補一句「主打什麼、適合誰」的說明；資料在 meal_desc.json，依店名對應。"""
    path = ROOT / "meal_desc.json"
    try:
        desc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return days
    for d in days:
        for m in d.get("meals", []):
            for it in m.get("items", []):
                it["desc"] = desc.get(it["name"], "")
        for pl in d.get("plans", []):
            for r in pl.get("rows", []):
                for m in r.get("meals", []) or []:
                    for it in m.get("items", []):
                        it["desc"] = desc.get(it["name"], "")
    return days


def parse_days(body: str) -> list[dict]:
    matches = list(DAY_RE.finditer(body))
    days = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else body.find("\n## ", m.end())
        block = body[m.end() : end if end != -1 else len(body)]
        # 用餐行可能在表格下方（`- **Day …`）或節點 callout 內（`> **Day …`）
        # 節點格式要記住「這行用餐屬於哪個節點」，不能靠前端時間錨點猜
        meal_lines, keep, meal_owner = [], [], []
        node_i, intro = -1, []
        for ln in block.splitlines():
            raw = ln.strip()
            if NODE_RE.match(raw) and not re.match(r"^- \*\*Day \d+", raw):
                node_i += 1
            s = re.sub(r"^>\s?", "", raw).strip()
            s2 = re.sub(r"^[-*]\s+", "", s)
            if re.match(r"^\*\*Day \d+", s2) and "｜" in s2:
                meal_lines.append("- " + s2)
                meal_owner.append(node_i)
                continue
            if node_i < 0 and raw.startswith(">") and not raw.startswith("> [!") and s:
                intro.append(s)
            keep.append(ln)
        rest_block = "\n".join(keep)

        plans: list[dict] = []
        decision = []
        plan_headers = list(re.finditer(r"^\*\*(Plan [AB])：(.+?)\*\*$", rest_block, re.M))
        if plan_headers:
            preamble = rest_block[: plan_headers[0].start()]
            decision = [parse_bullet(ln) for ln in preamble.splitlines() if ln.strip().startswith("- ")]
            for j, ph in enumerate(plan_headers):
                p_end = plan_headers[j + 1].start() if j + 1 < len(plan_headers) else len(rest_block)
                chunk = rest_block[ph.end() : p_end]
                tbl_lines = [ln for ln in chunk.splitlines() if ln.strip().startswith("|")]
                rows = parse_table(tbl_lines)
                plans.append({
                    "key": ph.group(1).replace("Plan ", ""),
                    "name": ph.group(2),
                    "rows": [row_of(r) for r in rows],
                    "notes": [],
                })
            # attach following bullets to the plan they belong to
            for j, ph in enumerate(plan_headers):
                p_end = plan_headers[j + 1].start() if j + 1 < len(plan_headers) else len(rest_block)
                chunk = rest_block[ph.end() : p_end]
                for ln in chunk.splitlines():
                    if ln.strip().startswith("- "):
                        plans[j]["notes"].append(parse_bullet(ln))
        else:
            # 節點格式優先：日區塊裡就算多了一張小表格，也不能讓整天節點消失
            node_rows = parse_nodes(rest_block)
            tbl_lines = [ln for ln in rest_block.splitlines() if ln.strip().startswith("|")]
            table_rows = [row_of(r) for r in parse_table(tbl_lines)]
            if node_rows:
                groups: dict[int, list[str]] = {}
                for owner, line in zip(meal_owner, meal_lines):
                    groups.setdefault(owner, []).append(line)
                for owner, lines in groups.items():
                    parsed = parse_meals("\n".join(lines), int(m.group(1)))
                    if 0 <= owner < len(node_rows) and parsed:
                        node_rows[owner]["meals"] = parsed
                plans.append({"key": None, "name": "", "rows": merge_node_table_rows(table_rows, node_rows), "notes": []})
            elif table_rows:
                notes = [parse_bullet(ln) for ln in rest_block.splitlines() if ln.strip().startswith("- ")]
                plans.append({"key": None, "name": "", "rows": table_rows, "notes": notes})
            else:
                plans.append({"key": None, "name": "", "rows": [], "notes": []})

        attached = any(r.get("meals") for p in plans for r in p["rows"])
        days.append({
            "no": int(m.group(1)),
            "date": m.group(2),
            "weekday": m.group(3),
            "title": m.group(4).strip(),
            "plans": plans,
            "decision": decision,
            "intro": intro,
            "meals": [] if attached else parse_meals("\n".join(meal_lines), int(m.group(1))),
        })
    return days


# ---------------------------------------------------------------- other sections
def parse_flights(body: str) -> dict:
    sec = section(body, r"## 1\. 航班與機場交通")
    rows = parse_table([ln for ln in sec.splitlines() if ln.strip().startswith("|")])
    flights = [{"date": r[0], "flight": r[1], "time": r[2], "note": r[3] if len(r) > 3 else ""} for r in rows]
    warnings = []
    for ln in sec.splitlines():
        if "⚠" in ln or "待電子機票確認" in ln:
            warnings.append(parse_bullet(ln))
    return {"rows": flights, "warnings": warnings}


def parse_hotel(body: str) -> dict:
    sec = section(body, r"## 2\. 住宿")
    name = re.search(r"\*\*(.+?)\*\*", sec)
    items = [parse_bullet(ln) for ln in sec.splitlines() if ln.strip().startswith("- ")]
    return {"name": name.group(1) if name else "住宿", "items": items}


def parse_section_notes(body: str, header: str) -> list[dict]:
    """抓某一段落表格之外的 `- ` 說明（含連結），用於總覽航班與交通頁。"""
    sec = section(body, header)
    out = []
    for ln in sec.splitlines():
        if ln.strip().startswith("- ") and not ln.strip().startswith("- [ ]") and "⚠" not in ln and "待電子機票確認" not in ln:
            b = parse_bullet(ln)
            if b.get("text"):
                out.append(b)
    return out


def parse_transport(body: str) -> list[dict]:
    sec = section(body, r"## 4\. 交通與票價速查")
    rows = parse_table([ln for ln in sec.splitlines() if ln.strip().startswith("|")])
    out = []
    for r in rows:
        if len(r) < 4:
            continue
        out.append({"from": clean_cell(r[0]), "way": clean_cell(r[1]), "time": clean_cell(r[2]), "fare": clean_cell(r[3])})
    return out


def parse_transfer(body: str) -> list[dict]:
    sec = section(body, r"### 4\.1 大阪站／梅田轉乘小抄", r"\n## ")
    out = []
    for ln in sec.splitlines():
        if not ln.strip().startswith("- "):
            continue
        b = parse_bullet(ln)
        head, sep, tail = b["text"].partition("：")
        out.append({"title": head, "detail": tail if sep else "", "links": b["links"]})
    return out


def parse_practices(body: str) -> list[str]:
    sec = section(body, r"## 6\. 床蝨與住宿實務")
    return [parse_bullet(ln)["text"] for ln in sec.splitlines() if ln.strip().startswith("- ")]


def parse_limits(body: str) -> list[str]:
    sec = section(body, r"## 0\. 先看這裡", r"\n## 1\.")
    keep = ("限制", "尚未", "重查", "待", "⚠", "未公布")
    out = []
    for ln in sec.splitlines():
        if ln.strip().startswith("> -"):
            t = parse_bullet(ln.replace(">", "", 1))["text"]
            if any(k in t for k in keep):
                out.append(t)
    return out


def parse_tickets(body: str) -> list[dict]:
    sec = section(body, r"## 5\. 景點與門票")
    out = []
    for ln in sec.splitlines():
        if ln.strip().startswith("- "):
            raw = ln.strip()
            if "[[" in raw:          # internal vault links never go public
                continue
            b = parse_bullet(ln)
            name, _, rest = b["text"].partition("：")
            out.append({"name": name, "detail": (rest or b["text"]).strip(), "links": b["links"]})
    return out


def parse_checklist(body: str) -> list[str]:
    sec = section(body, r"## 7\. 行前重查清單")
    return [re.sub(r"^\[[ xX]\]\s*", "", parse_bullet(ln)["text"]) for ln in sec.splitlines() if ln.strip().startswith("- [")]


def parse_open(body: str) -> list[dict]:
    sec = section(body, r"## 8\. 待確認")
    out = []
    for ln in sec.splitlines():
        if ln.strip().startswith("- ["):
            done = bool(re.match(r"- \[[xX]\]", ln.strip()))
            out.append({"text": re.sub(r"^\[[ xX]\]\s*", "", parse_bullet(ln)["text"]), "done": done})
    return out


def parse_taxfree(body: str) -> dict:
    sec = section(body, r"## 12\. 購物退稅與台灣入境申報")
    blocks: list[dict] = []
    intro: list[str] = []
    cur: dict | None = None
    for raw in sec.splitlines():
        line = raw.rstrip()
        if line.startswith("### "):
            cur = {"title": line[4:].strip(), "items": []}
            blocks.append(cur)
        elif cur is None and line.startswith(">"):
            text = re.sub(r"^>\s*", "", line).strip()
            text = re.sub(r"^\d+\.\s*", "", text)
            if text and not text.startswith("[!"):
                intro.append(text)
        elif cur is not None and line.startswith("- "):
            cur["items"].append(line[2:].strip())
    return {"intro": intro, "blocks": [b for b in blocks if b["items"]]}


def md_inline(text: str) -> str:
    s = escape(text)
    s = re.sub(
        r"\[([^\]]+)\]\((https?://[^)\s]+)\)",
        r'<a href="\2" target="_blank" rel="noopener">\1</a>',
        s,
    )
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    return s


def render_taxfree(data: dict) -> str:
    intro = "".join(f"<li>{md_inline(t)}</li>" for t in data.get("intro") or [])
    cards = []
    for block in data.get("blocks") or []:
        items = "".join(f"<li>{md_inline(i)}</li>" for i in block["items"])
        cards.append(f'<div class="taxcard"><h3>{escape(block["title"])}</h3><ul>{items}</ul></div>')
    return (
        '<section id="taxfree"><div class="wrap">\n'
        '  <div class="sec-head"><span class="no">TAX FREE</span><h2>購物退稅與回國申報</h2>'
        '<span class="sub">2026-11 新制 · KIX T1 4F</span></div>\n'
        f'  <ul class="taxintro">{intro}</ul>\n'
        f'  <div class="taxgrid">{"".join(cards)}</div>\n'
        "</div></section>\n\n"
    )


def parse_glossary(body: str) -> list[list[str]]:
    sec = section(body, r"## 附錄：常用日語對照")
    return [r for r in parse_table([ln for ln in sec.splitlines() if ln.strip().startswith("|")]) if len(r) >= 2]


def parse_summary(body: str) -> list[str]:
    sec = section(body, r"## 0\. 先看這裡", r"\n## 1\.")
    out = []
    for ln in sec.splitlines():
        ln = ln.strip()
        if ln.startswith("> -"):
            out.append(parse_bullet(ln.replace(">", "", 1))["text"])
    return out


# ---------------------------------------------------------------- food parsing
def _resolve_food_note(path: pathlib.Path | None = None) -> pathlib.Path:
    if path is not None:
        return path
    local_ref = REFS_ROOT / "data" / DEFAULT_FOOD_NOTE.name
    if FOOD_NOTE == DEFAULT_FOOD_NOTE and local_ref.is_file():
        return local_ref
    return FOOD_NOTE


CAT_GROUPS = [
    ("壽喜燒", ["壽喜燒"]),
    ("涮涮鍋", ["涮涮鍋"]),
    ("神戶牛", ["神戶牛"]),
    ("燒肉", ["燒肉", "內臟"]),
    ("壽司", ["壽司"]),
    ("拉麵", ["拉麵"]),
    ("烏龍麵", ["烏龍"]),
    ("大阪燒", ["大阪燒", "蔥燒"]),
    ("章魚燒", ["章魚燒", "明石燒"]),
    ("麵類", ["蕎麥", "麵類", "茶蕎麥"]),
    ("炸物", ["串炸", "天婦羅", "豬排", "炸"]),
    ("中華", ["中華", "餃子", "肉包"]),
    ("洋食", ["洋食", "漢堡", "咖哩", "牛排", "鐵板"]),
    ("和食", ["鰻魚", "京料理", "定食", "食堂", "海鮮", "蔬食", "湯豆腐", "螃蟹", "河豚", "丼"]),
    ("居酒屋", ["居酒屋", "串燒"]),
    ("咖啡", ["咖啡", "喫茶"]),
    ("甜點", ["甜點", "布丁", "抹茶", "和菓子", "麵包", "鬆餅", "巧克力", "茶房"]),
    ("小吃", ["小吃", "B 級", "關東煮"]),
]


def cat_group(cat: str) -> str:
    """把店家自己的類型字串收斂成固定的篩選分組（順序即優先序）。"""
    if "蕎麥" in cat and "拉麵" in cat:
        return "麵類"
    for group, keys in CAT_GROUPS:
        if any(k in cat for k in keys):
            return group
    return "其他"


def parse_food(path: pathlib.Path | None = None) -> list[dict]:
    """Parse 7-column Markdown tables under H2 headings in the food note.

    Returns [] if the file does not exist or yields 0 valid rows so builds never fail.
    """
    target = _resolve_food_note(path)
    try:
        text = target.read_text(encoding="utf-8")
    except OSError:
        return []

    items: list[dict] = []
    current_region: str | None = None
    in_table = False
    header_seen = False

    for line in text.splitlines():
        stripped = line.strip()
        h2 = re.match(r"^##\s+(.+)$", stripped)
        if h2:
            current_region = h2.group(1).strip()
            in_table = False
            header_seen = False
            continue
        if not current_region:
            continue
        if not stripped.startswith("|"):
            in_table = False
            header_seen = False
            continue

        cells = [c.strip() for c in stripped.strip("|").split("|")]
        if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            continue
        if not in_table:
            in_table = True
            header_seen = True
            continue
        if not header_seen or len(cells) != 7:
            continue

        raw_name, area, category, signature, price, note, raw_source = cells
        if "／" in raw_name:
            name_zh, name_ja = (p.strip() for p in raw_name.split("／", 1))
        else:
            name_zh, name_ja = raw_name.strip(), ""

        sources = [
            {"label": m.group(1).strip(), "url": m.group(2).strip()}
            for m in LINK_RE.finditer(raw_source)
        ]
        primary_source = (
            sources[0]
            if sources
            else {"label": strip_md_links(raw_source).strip(), "url": ""}
        )
        items.append({
            "region": current_region,
            "name_zh": name_zh,
            "name_ja": name_ja,
            "area": area,
            "category": category,
            "cat_group": cat_group(category),
            "signature": signature,
            "price": price,
            "note": note,
            "source_label": primary_source["label"],
            "source_url": primary_source["url"],
            "sources": sources,
        })
    return items


def _load_snapshot_data(snapshot_html: pathlib.Path, meta: dict) -> dict:
    raw_html = snapshot_html.read_text(encoding="utf-8")
    m = re.search(r"^const DATA = (\{.*\});$", raw_html, re.M)
    if not m:
        raise RuntimeError(f"Could not extract embedded DATA from {snapshot_html}")
    base = json.loads(m.group(1).replace("<\\/", "</"))
    base["meta"] = meta
    base["built_at"] = time.strftime("%Y-%m-%d %H:%M")
    return base


# ---------------------------------------------------------------- build
def build_data(food_note: pathlib.Path | None = None) -> dict:
    meta = json.loads(SITE_META.read_text(encoding="utf-8"))
    snapshot_html = REFS_ROOT / "site" / "index.html"
    # A stale snapshot used to win silently whenever it existed. It is now
    # opt-in only, so the Markdown note stays the single source of truth.
    if NOTE == DEFAULT_NOTE and snapshot_html.is_file() and os.environ.get("KANSAI_USE_SNAPSHOT") == "1":
        data = _load_snapshot_data(snapshot_html, meta)
        data["days"] = _attach_meal_desc(data.get("days") or [])
        data["food"] = parse_food(food_note)
        return data

    text = NOTE.read_text(encoding="utf-8")
    fm, body = parse_frontmatter(text)
    credits = json.loads((ROOT / "assets/img/credits.json").read_text(encoding="utf-8"))
    hotel = parse_hotel(body)
    hide = (meta.get("privacy") or {}).get("hide_hotel_rows") or []
    if hide:
        hotel["items"] = [it for it in hotel["items"] if not any(it["text"].startswith(h) for h in hide)]
    return {
        "frontmatter": fm,
        "meta": meta,
        "summary": parse_summary(body),
        "flights": parse_flights(body),
        "flight_notes": parse_section_notes(body, r"## 1\. 航班與機場交通"),
        "transport_notes": parse_section_notes(body, r"## 4\. 交通與票價速查"),
        "limits": parse_limits(body),
        "transfer": parse_transfer(body),
        "practices": parse_practices(body),
        "hotel": hotel,
        "days": _attach_meal_desc(_attach_meal_sources(parse_days(body))),
        "transport": parse_transport(body),
        "tickets": parse_tickets(body),
        "checklist": parse_checklist(body),
        "taxfree": parse_taxfree(body),
        "open": parse_open(body),
        "glossary": parse_glossary(body),
        "food": parse_food(food_note),
        "credits": credits,
        "built_at": time.strftime("%Y-%m-%d %H:%M"),
        "note": NOTE.name,
    }


HTML = r"""<!doctype html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#faf7ef">
<title>__TITLE__</title>
<meta name="description" content="2027 關西 5 天 4 夜家庭行程：大阪梅田基地，京都、神戶。">
<meta name="robots" content="noindex, nofollow">
<meta property="og:type" content="website">
<meta property="og:title" content="2027 關西 5 天 4 夜｜家庭行程">
<meta property="og:description" content="大阪梅田為基地：一天大阪市區、一天京都、一天神戶。二大一小，慢慢走、好好吃。">
<meta property="og:image" content="__SITE_URL__assets/img/hero.jpg">
<meta name="twitter:card" content="summary_large_image">
<link rel="icon" href="assets/rail.svg" type="image/svg+xml">
<link rel="preload" href="assets/fonts/kansai-serif.woff2" as="font" type="font/woff2" crossorigin>
<link rel="stylesheet" href="assets/guide.css">
<script>
  // 在第一幀就決定紙色，離線開檔或禁用儲存時仍能閱讀。
  let preferred;
  try { preferred = localStorage.getItem("kansai-theme"); } catch {}
  document.documentElement.dataset.theme = preferred === "light" || preferred === "dark"
    ? preferred : matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
</script>
</head>
<body id="top">
<a class="skip-link" href="#overview">跳至行程總覽</a>
<header class="mast">
  <div class="wrap mast__row">
    <a class="brand" href="#top" aria-label="KANSAI 2027，回到頂端">
      <img src="assets/rail.svg" alt="" width="36" height="36">KANSAI <span>2027</span>
    </a>
    <nav id="nav" aria-label="主要導覽">
      <a class="overview-link" href="#overview">總覽</a>
      <details class="day-menu">
        <summary><span id="day-label">每日行程</span></summary>
        <div class="menu-panel" id="day-links"></div>
      </details>
      <div id="guide-links" class="menu-panel">
        <a class="mobile-overview" href="#overview">行程總覽</a>
        <a href="#transport">交通</a><a href="#tickets">門票</a><a href="#taxfree">退稅</a>
        <a href="#checklist">行前清單</a><a href="#food">美食</a><a href="#glossary">日語</a>
      </div>
    </nav>
    <button type="button" class="theme-toggle" aria-label="深色模式" title="切換深淺色">
      <svg class="moon" width="21" height="21" viewBox="0 0 24 24" aria-hidden="true"><path d="M21 13A9 9 0 0 1 11 3a9 9 0 1 0 10 10Z"/></svg>
      <svg class="sun" width="21" height="21" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4.6"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5"/></svg>
    </button>
    <button type="button" class="menu-toggle" aria-controls="guide-links" aria-expanded="false" aria-label="旅行索引">
      <svg width="23" height="23" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 5h18M3 12h18M3 19h18"/></svg>
    </button>
  </div>
</header>

<main>
<div class="hero wrap">
  <div class="hero__spread">
    <div class="hero__copy">
      <div class="dateline"><span>2027.02.02 — 02.06</span>5 天 4 夜</div>
      <h1>關西旅行手帖<span class="seal" aria-hidden="true">家族</span></h1>
      <p class="lede">大阪、京都、神戶。<span>一家三口，慢慢走、好好吃。</span></p>
      <div class="hero-actions">
        <a class="primary" href="#day-1">查看行程<svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4v16m-7-7 7 7 7-7"/></svg></a>
        <a href="#checklist"><svg width="19" height="19" viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="4" width="16" height="18" rx="2"/><path d="M9 4V2h6v4H9zm-1 9 3 3 5-6"/></svg>行前清單</a>
      </div>
    </div>
    <img class="panorama" src="assets/img/kansai.webp" width="1836" height="857" fetchpriority="high"
      srcset="assets/img/kansai-1200.webp 1200w, assets/img/kansai.webp 1836w"
      sizes="(max-width: 525px) calc(100vw - 36px), (max-width: 740px) 490px, (max-width: 1364px) 51vw, 699px"
      alt="大阪城、京都五重塔與神戶港塔的關西風景插畫">
  </div>
  <nav class="route" aria-label="五日行程，選取車站前往當日行程">
    <div class="track" aria-hidden="true"><img class="train" src="assets/express.svg" alt="" width="158" height="46"></div>
    <div id="stations"></div>
  </nav>
</div>

<section id="overview"><div class="wrap">
  <div class="sec-head"><span class="no">OVERVIEW</span><h2>行程總覽</h2>
    <span class="countdown"><svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 3v4m10-4v4M3 10h18"/></svg><span id="cd"></span></span>
  </div>
  <div class="flight-grid">
    <article class="booking">
      <h3><svg width="24" height="24" viewBox="0 0 24 24" aria-hidden="true"><path d="m3 14 3 1 4-5-7-4 2-2 9 2 4-4c3-2 5 0 3 3l-4 4 2 9-2 2-4-7-5 4 1 3-1.5 1.5-6-6Z"/></svg>往返航班<small>台灣虎航</small></h3>
      <div id="flight-out"></div>
    </article>
    <article class="booking">
      <h3><svg width="24" height="24" viewBox="0 0 24 24" aria-hidden="true"><path d="M2 5v15m20 0V12q0-3-3-3h-8v6M2 15h20"/><circle cx="6.5" cy="10.5" r="2.3"/></svg>梅田住宿<small>4 晚</small></h3>
      <div id="hotel-name"></div>
      <div id="hotel-body"></div>
    </article>
  </div>
  <div id="alerts"></div>
</div></section>

<div id="days"></div>

<section id="transport"><div class="wrap">
  <div class="sec-head"><span class="no">TRAVEL</span><h2>交通與票價速查</h2><span class="sub">大人／小孩（日圓）</span></div>
  <div class="table-wrap"><table><thead><tr><th>區間</th><th>方式</th><th>所需時間</th><th class="num">大人</th><th class="num">小孩</th><th>備註</th></tr></thead><tbody id="transport-body"></tbody></table></div>
  <h3 class="serif">大阪站／梅田轉乘小抄</h3>
  <div class="transfer-grid" id="transfer-body"></div>
  <h3 class="serif">住宿實務</h3>
  <div class="practices" id="practices-body"></div>
</div></section>

<section id="tickets"><div class="wrap">
  <div class="sec-head"><span class="no">TICKETS</span><h2>門票與場館</h2><span class="sub">價格為 2026-11 查得</span></div>
  <div class="tix" id="tickets-body"></div>
</div></section>

__TAXFREE_SECTION__

<section id="checklist"><div class="wrap">
  <div class="sec-head"><span class="no">CHECK</span><h2>行前重查清單</h2><span class="sub">勾選狀態存在這台裝置</span></div>
  <div class="check">
    <div class="progress-label"><span>完成度</span><span id="progress-txt" aria-live="polite"></span></div>
    <div class="bar"><i id="progress-bar"></i></div>
    <div id="checklist-body"></div>
  </div>
  <h3 class="serif">待確認事項</h3>
  <div class="open" id="open-body"></div>
</div></section>

__FOOD_SECTION__

<section id="glossary"><div class="wrap">
  <div class="sec-head"><span class="no">WORDS</span><h2>常用日語對照</h2><span class="sub">站名與地名</span></div>
  <div class="gloss" id="gloss-body"></div>
</div></section>

</main>
<footer><div class="wrap">
  <div class="foot-top">
    <div class="foot-brand">
      <div class="foot-word">KANSAI <span>2027</span></div>
      <p class="foot-sub">2027.02.02 — 02.06　·　大阪進出　·　2 大 1 小</p>
    </div>
    <div class="foot-cols">
      <div><h3>行程</h3><a href="#overview">總覽</a><a href="#day-1">Day 1</a><a href="#day-2">Day 2</a><a href="#day-3">Day 3</a><a href="#day-4">Day 4</a><a href="#day-5">Day 5</a></div>
      <div><h3>資訊</h3><a href="#transport">交通</a><a href="#tickets">門票</a><a href="#taxfree">退稅</a></div>
      <div><h3>補給</h3><a href="#checklist">清單</a><a href="#food">美食</a><a href="#glossary">日語</a></div>
    </div>
  </div>
  <div class="foot-grid">
    <div class="foot-note">
      <h3>旅行備註</h3>
      <p>行程最後更新於 __BUILT__。</p>
      <p>票價、時刻與營業時間為 2026-11 查得資料，出發前 4–6 週需重新確認。</p>
    </div>
    <div class="foot-credits"><h3>圖片授權 · Wikimedia Commons</h3><div class="credits" id="credits"></div></div>
  </div>
  <div class="foot-bottom">
    <span>關西旅行手帖　·　大阪、京都、神戶</span>
    <a class="foot-top-link" href="#top">回到頂端 ↑</a>
  </div>
</div></footer>


<script>
const DATA = __DATA__;
const $ = (s,r=document)=>r.querySelector(s);
const el = (tag, cls, html) => { const n=document.createElement(tag); if(cls)n.className=cls; if(html!=null)n.innerHTML=html; return n; };
const esc = s => String(s ?? "").replace(/[&<>"']/g, c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const safeUrl = u => /^https?:\/\//i.test(String(u||"")) ? esc(u) : "#";
const bold = s => esc(s).replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>').replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
const plain = s => String(s ?? "").replace(/\[([^\]]+)\]\([^)]+\)/g, "$1").replace(/\*\*/g, "").replace(/📍/g, "").trim();
const maps = q => "https://www.google.com/maps/search/?api=1&query="+encodeURIComponent(q);

/* 用出發地的日期倒數，避免切換裝置時區讓日期跳動。 */
const departure = new Date(DATA.days[0].date+"T00:00:00+08:00");
const remaining = Math.ceil((departure - new Date()) / 86400000);
$("#cd").innerHTML = remaining > 0 ? `距出發還有 <b>${remaining}</b> 天`
  : remaining === 0 ? "今天出發" : "大阪進出 · 5 天 4 夜";

const themeButton = $(".theme-toggle");
function setTheme(theme) {
  document.documentElement.dataset.theme = theme;
  themeButton.setAttribute("aria-pressed", String(theme === "dark"));
  $('meta[name="theme-color"]').content = getComputedStyle(document.documentElement).getPropertyValue("--paper").trim();
}
setTheme(document.documentElement.dataset.theme);
themeButton.addEventListener("click", () => {
  const theme = document.documentElement.dataset.theme === "light" ? "dark" : "light";
  setTheme(theme);
  try { localStorage.setItem("kansai-theme", theme); } catch {}
});

/* 五個日期錨點共用一列火車。滑鼠在站內的小幅移動只改圖案的位置。 */
const route = $(".route");
const train = $(".train");
const stationNames = [["臨空城","梅田"],["大阪","心齋橋"],["京都","河原町"],["神戶","北野"],["梅田","返程"]];
const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)");
const stations = DATA.days.map((d, i) => {
  const [city, stop] = stationNames[i] || [d.title, ""];
  const number = String(d.no).padStart(2, "0");
  const date = d.date.slice(5).replace("-", "/");
  const caption = `${esc(city)}<span class="stop-name">${stop ? "・"+esc(stop) : ""}</span>`;
  const a = el("a", "", `<div class="date"><b>DAY ${number}</b>${date}<span>（${esc(d.weekday)}）</span></div><div class="name">${caption}</div>`);
  a.href = "#day-" + d.no;
  const shortcut = el("a", "", `<span>DAY ${number}</span>${caption}`);
  shortcut.href = a.hash;
  $("#day-links").append(shortcut);
  $("#stations").append(a);
  return a;
});
let picked = 0;
let preview = -1;
function arrive(index, shift = 0) {
  if (index !== preview) {
    stations[preview]?.classList.remove("current");
    stations[index].classList.add("current");
    preview = index;
    train.style.setProperty("--station", index / Math.max(1, stations.length - 1));
  }
  train.style.setProperty("--shift", shift + "px");
}
arrive(picked);
stations.forEach((a, i) => {
  a.addEventListener("pointerenter", e => { if (e.pointerType === "mouse") arrive(i); });
  a.addEventListener("pointermove", e => {
    if (e.pointerType !== "mouse" || reduceMotion.matches) return;
    const {left, width} = a.getBoundingClientRect();
    arrive(i, Math.round(((e.clientX - left) / width - .5) * 28));
  });
  a.addEventListener("focus", () => arrive(i));
  a.addEventListener("click", event => {
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    picked = i;
    arrive(i);
  });
});
route.addEventListener("pointerleave", () => {
  const focused = stations.indexOf(document.activeElement);
  arrive(focused < 0 ? picked : focused);
});
route.addEventListener("focusout", e => {
  if (!route.contains(e.relatedTarget)) arrive(picked);
});

/* 桌面和手機共用目的地。讓瀏覽器管理錨點、歷史紀錄與開新分頁。 */
const menuButton = $(".menu-toggle");
const dayMenu = $(".day-menu");
const mast = $(".mast");
function toggleMenu(open) {
  menuButton.setAttribute("aria-expanded", String(open));
  mast.classList.toggle("expanded", open);
}
function closeMenus() {
  toggleMenu(false);
  dayMenu.open = false;
}
menuButton.addEventListener("click", event => {
  dayMenu.open = false;
  toggleMenu(!mast.classList.contains("expanded"));
  if (!event.detail && mast.classList.contains("expanded")) {
    $("#guide-links a").focus();
  }
});
dayMenu.addEventListener("toggle", () => { if (dayMenu.open) toggleMenu(false); });
document.addEventListener("click", e => {
  if (!e.target.closest(".day-menu, .menu-toggle") || e.target.closest("a")) closeMenus();
});
document.addEventListener("focusin", e => {
  if (!dayMenu.contains(e.target)) dayMenu.open = false;
  if (!e.target.closest("#guide-links, .menu-toggle")) toggleMenu(false);
});
matchMedia("(max-width: 900px)").addEventListener("change", closeMenus);
document.addEventListener("keydown", e => {
  if (e.key !== "Escape") return;
  if (dayMenu.open) $("summary", dayMenu).focus();
  if (mast.classList.contains("expanded")) menuButton.focus();
  closeMenus();
});

/* 航班與住宿 */
const FL = DATA.flights || {rows:[],warnings:[]};
FL.rows.forEach((f, index) => {
  const entry = el("div", "flight");
  const [code, ...fare] = f.flight.split(" ");
  entry.innerHTML = `<div class="flight__code"><strong>${esc(code)}</strong> <small>${esc(fare.join(" "))}</small></div>
    <div><div class="flight__time">${esc(f.time)}</div><div class="flight__note">${esc(f.note)}</div></div>
    <span class="flight__date">${index ? "回程" : "去程"} ${esc(f.date.replace(/^2027\//,""))}</span>`;
  $("#flight-out").append(entry);
});
if(FL.warnings && FL.warnings.length){
  $("#flight-out").insertAdjacentHTML("beforeend",
    FL.warnings.map(w=>`<div class="banner"><strong>需確認</strong>　${bold(w.text)} ${w.links.map(l=>`<a href="${safeUrl(l.url)}" target="_blank" rel="noopener">${esc(l.text)}</a>`).join("")}</div>`).join(""));
}
const alerts = $("#alerts");
if(DATA.limits && DATA.limits.length){
  alerts.innerHTML = DATA.limits.map(t=>`<div class="alert"><span class="ico" aria-hidden="true">!</span><div>${bold(t)}</div></div>`).join("");
}
$("#hotel-name").textContent = DATA.hotel.name;
if (DATA.frontmatter?.party) {
  $("#hotel-body").innerHTML = `<div class="kv"><b>同行</b><span>${esc(DATA.frontmatter.party)}</span></div>`;
}
DATA.hotel.items.slice(0,5).forEach(it=>{
  const [k,...rest]=it.text.split("：");
  $("#hotel-body").insertAdjacentHTML("beforeend", `<div class="kv"><b>${esc(k)}</b><span>${esc(rest.join("："))}</span></div>`);
});

/* 已有符合的類別或店家才讓用餐標籤可點選。 */
const foodCards = [...document.querySelectorAll("#food .food-card")];
const cuisines = [...new Set(foodCards.map(card => card.dataset.cat).filter(Boolean))];
const dishNames = {
  "豬饅頭":"豬肉包", "速食":"漢堡", "和菓子":"甜點", "起司塔":"甜點", "炸蝦":"天婦羅",
  "抹茶甜點":"甜點", "とんかつ":"炸物", "回転寿司":"壽司", "串炸":"炸物",
  "すき焼き":"壽喜燒", "すき焼き老舗":"壽喜燒", "首選・和定食":"和食"
};
function mealTag(type) {
  const label = `<span class="mtag">${esc(type)}</span>`;
  if (/飯店|早餐|便利|美食街|自助餐|自費|同品牌/.test(type)) return label;
  const parts = type.split(/[／/]/).map(s => s.trim()).filter(Boolean);
  for (const part of parts) {
    const term = dishNames[part] || part;
    const category = cuisines.find(c => c === term) || cuisines.find(c => term.includes(c));
    if (!category && !foodCards.some(card => card.dataset.q.includes(term.toLowerCase()))) continue;
    const match = esc(category || term);
    return `<button type="button" class="mtag" data-goto="${match}" title="在美食頁篩選「${match}」">${esc(type)}</button>`;
  }
  return label;
}

/* days */
const dayWrap = $("#days");
const dayMaps = [];
// 列印包括所有細節，結束後只收起原本關閉的項目。
const openedForPrint = new Set();
addEventListener("beforeprint", () => {
  document.querySelectorAll("main details:not([open])").forEach(item => {
    openedForPrint.add(item);
    item.open = true;
  });
});
addEventListener("afterprint", () => {
  openedForPrint.forEach(item => item.open = false);
  openedForPrint.clear();
});
DATA.days.forEach(d=>{
  const sec = el("section","day"); sec.id="day-"+d.no;
  const cfg = Object.assign({}, (DATA.meta.days||{})[String(d.no)] || {});
  sec.style.setProperty("--c", (DATA.meta.day_colors||{})[String(d.no)] || "var(--ink)");
  const gallery = (cfg.gallery||[]).map(slug=>`<figure><img src="assets/img/${slug}.jpg" alt="${esc((DATA.meta.captions||{})[slug]||"")}" loading="lazy"><figcaption>${esc((DATA.meta.captions||{})[slug] || (DATA.credits[slug]||{}).title || "")}</figcaption></figure>`).join("");
  sec.innerHTML = `
    <div class="wrap">
      <div class="day__head">
        <div class="day__no"><small>DAY</small><b>${String(d.no).padStart(2,"0")}</b></div>
        <div class="day__title"><div class="date">${esc(d.date)}（${esc(d.weekday)}）${cfg.label? "　/　"+esc(cfg.label):""}</div><h2>${esc(d.title)}</h2></div>
      </div>
      ${(d.intro&&d.intro.length)?`<div class="day__intro">${d.intro.map(t=>`<p>${bold(t)}</p>`).join("")}</div>`:""}
      ${gallery?`<div class="gallery">${gallery}</div>`:""}
      <div class="day__body"><div class="plan-host"></div></div>
    </div>`;
  const host = sec.querySelector(".plan-host");
  if(d.decision && d.decision.length){
    host.parentElement.insertAdjacentHTML("beforebegin", `<div class="decision"><b>決策與提醒</b><ul>${d.decision.map(n=>`<li>${bold(n.text)}${n.links.map(l=>` <a href="${safeUrl(l.url)}" target="_blank" rel="noopener">${esc(l.text)}</a>`).join("")}</li>`).join("")}</ul></div>`);
  }
  const mealAcc = (m) => {
    const items = m.items || [];
    const first = items.length ? items[0].name : "";
    const pickLabel = (items[0]?.detail || "").startsWith("待訂位") ? "待訂位" : "首選";
    return `<details class="mealacc"><summary>
        <span class="mealacc__slot">${esc(m.slot)}</span>
        <b>${esc(items.length === 1 ? first : (m.area || ""))}</b>
        ${items.length > 1 ? `<span class="mealacc__pick">${pickLabel} ${esc(first)}</span><span class="mealacc__n">${items.length} 個選項</span>` : `<span class="mealacc__n">1 家</span>`}</summary>
      <ol class="mealacc__list">${items.map((it,i)=>`<li>
        <div class="nm">${esc(it.name)}${(i===0 && items.length>1)?`<span class="pick">${pickLabel}</span>`:""}</div>
        ${it.desc?`<div class="dsc">${esc(it.desc)}</div>`:""}
        <div class="dt">${it.type ? mealTag(it.type)+"　" : ""}${esc(it.detail)}</div>
        <div class="lk">${(it.links||[]).map(l=>`<a href="${safeUrl(l.url)}" target="_blank" rel="noopener">${esc(l.text === "官方" ? "官網" : l.text)}</a>`).join("")}</div>
      </li>`).join("")}</ol>
      ${m.note?`<div class="note">${esc(m.note)}</div>`:""}</details>`;
  };
  const renderPlan = (p, idx) => {
    host.querySelectorAll(".plan-body").forEach(n=>n.remove());
    const body = el("div","plan-body");
    const ANCHOR = {
      "1": {"午餐":"11:50", "晚餐":"18:30"},
      "2": {"早餐":"08:30", "午餐":"11:30", "點心":"12:45", "晚餐":"18:30"},
      "3": {"早餐":"07:45", "點心":"10:40", "午餐":"13:00", "晚餐":"17:40"},
      "4": {"早餐":"07:30", "午餐":"11:15", "晚餐":"19:00"},
      "5": {"早餐":"08:00", "午餐":"12:30"}
    };
    const t2m = (t)=>{ const mm=String(t||"").match(/(\d{1,2}):(\d{2})/); return mm ? (+mm[1])*60 + (+mm[2]) : -1; };
    const usedRow = new Set(); const mealForRow = new Map();
    const anchors = ANCHOR[String(d.no)] || {};
    const standalone = [];
    (d.meals||[]).forEach(m=>{
      const anchor = anchors[m.slot];
      let best = -1, bestD = Infinity;
      if(anchor !== undefined){
        const target = t2m(anchor);
        p.rows.forEach((r,k)=>{
          if(usedRow.has(k)) return;
          const st = t2m(r.time);
          if(st < 0) return;
          const dd = Math.abs(st - target);
          if(dd < bestD){ bestD = dd; best = k; }
        });
      }
      if(best >= 0 && bestD <= 25){ usedRow.add(best); mealForRow.set(p.rows[best], m); return; }
      const j = p.rows.findIndex((r,k)=> !usedRow.has(k) && (((r.activity||"")+(r.note||"")).includes(m.slot)));
      if(j >= 0){ usedRow.add(j); mealForRow.set(p.rows[j], m); return; }
      standalone.push({time: anchor || "", activity: m.slot, transport: "", note: "", __meal: m});
    });
    const rowsX = [...p.rows, ...standalone].sort((a,b)=>{
      const x = t2m(a.time), y = t2m(b.time);
      return (x < 0 ? 9999 : x) - (y < 0 ? 9999 : y);
    });
    body.innerHTML = `${p.name?`<div class="plan-name">${esc(p.name)}</div>`:""}
      <ul class="timeline">${rowsX.map((r,i)=>`
        <li class="tl">
          <div class="tl__time">${esc(r.time)}</div>
          <div class="tl__body">
            <div class="tl__act">${bold(r.activity)}${r.map?`<a class="pin" href="${safeUrl(r.map)}" target="_blank" rel="noopener" aria-label="在 Google 地圖開啟 ${esc(plain(r.activity))}" title="Google 地圖"><svg viewBox="0 0 24 24" width="19" height="19" aria-hidden="true"><path d="M20 10c0 5-8 12-8 12S4 15 4 10a8 8 0 1 1 16 0Z"/><circle cx="12" cy="10" r="3"/></svg></a>`:""}${r.optional?'<span class="tag-opt">可選</span>':""}</div>
            ${r.transport && r.transport!=="—" && r.transport!=="細節" ? `<div class="tl__tr"><span class="mode">移動</span>${bold(r.transport)}</div>`:""}
            ${r.note?`<div class="tl__note">${bold(r.note)}</div>`:""}
            ${(()=>{ const ds=r.details||[]; if(!ds.length) return ""; if(ds.length===1) return `<div class="tl__one">${bold(String(ds[0]).replace(/^-\s+/,""))}</div>`; return `<details class="tl__more"><summary>行程細節（${ds.length}）</summary><ul>${ds.map(d=>`<li>${bold(String(d).replace(/^-\s+/,""))}</li>`).join("")}</ul></details>`; })()}
            ${(r.meals&&r.meals.length)?r.meals.map(m=>mealAcc(m)).join(""):((mealForRow.get(r)||r.__meal)?mealAcc(mealForRow.get(r)||r.__meal):"")}
          </div>
        </li>`).join("")}</ul>
      ${p.notes.length?`<details class="notes"><summary>行程細節與提醒（${p.notes.length}）</summary><ul>${p.notes.map(n=>`<li>${esc(n.text)}${n.links.map(l=>` <a href="${safeUrl(l.url)}" target="_blank" rel="noopener">${esc(l.text)}</a>`).join("")}</li>`).join("")}</ul></details>`:""}`;
    host.appendChild(body);
    host.querySelectorAll(".plan-tab").forEach((b,i)=>{b.classList.toggle("on",i===idx); b.setAttribute("aria-pressed", i===idx?"true":"false");});
  };
  if(!d.plans || !d.plans.length){ dayWrap.appendChild(sec); return; }
  if(d.plans.length>1){
    const tabs = el("div","plans");
    d.plans.forEach((p,i)=>{ const b=el("button","plan-tab","Plan "+p.key); b.type="button"; b.setAttribute("aria-pressed", i===0?"true":"false"); b.onclick=()=>{renderPlan(p,i)}; tabs.appendChild(b); });
    host.appendChild(tabs);
  }
  renderPlan(d.plans[0],0);

  /* 每日地圖（Leaflet + OSM，無需 API key）；等 section 進 DOM 後再初始化 */
  const ms = (((DATA.meta.days||{})[String(d.no)]||{}).mapstops) || [];
  if(ms.length){
    const box = el("div","daymap");
    box.innerHTML = `<div class="daymap__head"><b>本日地圖</b><span>點地名在 Google 地圖開啟</span></div>
      <div class="daymap__canvas" id="dm-${d.no}" aria-label="第 ${d.no} 天的地圖" role="region"></div>
      <div class="daymap__chips">${ms.map((st,i)=>`<a href="${safeUrl(st.place_url || maps(st.q))}" target="_blank" rel="noopener"><i>${i+1}</i>${esc(st.n)}</a>`).join("")}</div>`;
    box.id = "map-" + d.no;
    host.after(box);
    const jump = el("a","map-jump","本日地圖 ↓");
    jump.href = "#" + box.id;
    $(".day__head", sec).append(jump);
    dayMaps.push({canvas: $(".daymap__canvas", box), stops: ms});
  }

  dayWrap.appendChild(sec);
});
// 在旅途中只下載捲動到附近的地圖。沒有網路時保留原始地點連結。
function loadLeaflet() {
  const nodes = [];
  if (!$('link[data-leaflet]')) {
    const css = document.createElement("link");
    css.rel = "stylesheet";
    css.dataset.leaflet = "";
    css.href = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.css";
    nodes.push(css);
  }
  if (!window.L) {
    const script = document.createElement("script");
    script.src = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.js";
    nodes.push(script);
  }
  const loaded = nodes.map(node => new Promise((resolve, reject) => {
    node.onload = resolve;
    node.onerror = () => { node.remove(); reject(new Error("leaflet load failed")); };
  }));
  document.head.append(...nodes);
  return Promise.allSettled(loaded).then(results => {
    if (results.every(r => r.status === "fulfilled")) return;
    leaflet = null;
    throw new Error("leaflet load failed");
  });
}
let leaflet;
async function showMap({canvas, stops}) {
  let map;
  function unavailable() {
    map?.remove();
    canvas.className = "daymap__canvas unavailable";
    canvas.removeAttribute("tabindex");
    canvas.textContent = "地圖未載入，仍可使用下方地點連結。";
  }
  try {
    await (leaflet ??= loadLeaflet());
    const pts = stops.filter(st => st.lat && st.lon).map(st => [st.lat, st.lon]);
    if (!pts.length) return unavailable();
    map = L.map(canvas, {scrollWheelZoom:false, zoomAnimation:!reduceMotion.matches, fadeAnimation:!reduceMotion.matches});
    map.fitBounds(pts, {padding:[30,30], maxZoom:14});
    const tiles = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
    });
    let hasTiles = false;
    tiles.once("tileload", () => { hasTiles = true; });
    // 等 Leaflet 完成最後一塊圖磚的事件處理，再移除未載入的地圖。
    tiles.once("load", () => { if (!hasTiles) queueMicrotask(unavailable); });
    tiles.addTo(map);
    if (pts.length > 1) L.polyline(pts, {color:"#19323b", weight:2, dashArray:"4 6"}).addTo(map);
    stops.forEach((st,i) => {
      if (!st.lat || !st.lon) return;
      const icon = L.divIcon({className:"dmk", html:`<span>${i+1}</span>`, iconSize:[22,22], iconAnchor:[11,11]});
      L.marker([st.lat, st.lon], {icon, title:st.n, alt:st.n}).addTo(map)
        .bindPopup(`<a href="${safeUrl(st.place_url || maps(st.q))}" target="_blank" rel="noopener">${esc(st.n)}</a>`);
    });
  } catch {
    unavailable();
  }
}
if ("IntersectionObserver" in window) {
  const nearby = new IntersectionObserver(entries => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      nearby.unobserve(entry.target);
      showMap(dayMaps.find(m => m.canvas === entry.target));
    }
  }, {rootMargin:"0px 0px 350px"});
  dayMaps.forEach(({canvas}) => nearby.observe(canvas));
} else {
  dayMaps.forEach(showMap);
}

/* transport */
const tb=$("#transport-body");
DATA.transport.forEach(r=>{
  const m=String(r.fare||"").match(/^\s*(¥?[\d,]+)\s*[／/]\s*(¥?[\d,]+)\s*(.*)$/);
  const a=m?m[1]:(r.fare||"—"), c=m?m[2]:"—", note=m?m[3].replace(/^[（(]|[）)]$/g,""):"";
  const tr=el("tr");
  tr.innerHTML=`<td data-label="區間">${esc(r.from)}</td><td data-label="方式">${esc(r.way)}</td><td data-label="所需時間">${esc(r.time)}</td><td class="fare num" data-label="大人">${esc(a)}</td><td class="fare num" data-label="小孩">${esc(c)}</td><td class="note" data-label="備註">${esc(note)}</td>`;
  tb.appendChild(tr);
});
if((DATA.transport_notes||[]).length){
  const ul=el("ul","sec-notes");
  ul.innerHTML=DATA.transport_notes.map(n=>`<li>${bold(n.text)}${(n.links||[]).map(l=>` <a href="${safeUrl(l.url)}" target="_blank" rel="noopener">${esc(l.text)}</a>`).join("")}</li>`).join("");
  tb.closest(".table-wrap").insertAdjacentElement("afterend", ul);
}
if((DATA.flight_notes||[]).length){
  const box=el("details","acc-notes");
  box.innerHTML=`<summary>航班・機場交通（${DATA.flight_notes.length}）</summary><ul class="sec-notes">${DATA.flight_notes.map(n=>`<li>${bold(n.text)}${(n.links||[]).map(l=>` <a href="${safeUrl(l.url)}" target="_blank" rel="noopener">${esc(l.text)}</a>`).join("")}</li>`).join("")}</ul>`;
  $("#flight-out").insertAdjacentElement("afterend", box);
}

/* tickets */
const tix=$("#tickets-body");
DATA.tickets.forEach(t=>{ const d=el("div","t"); d.innerHTML=`<div class="n">${esc(t.name)}</div><div class="d">${esc(t.detail)}</div>${t.links.map(l=>`<a href="${safeUrl(l.url)}" target="_blank" rel="noopener">${esc(l.text)}</a>`).join(" ")}`; tix.appendChild(d); });

/* checklist */
const key="kansai2027-check";
let saved={};
try{ saved=JSON.parse(localStorage.getItem(key)||"{}") || {}; }catch(e){ saved={}; }
const h=(s)=>{ let x=0; for(let i=0;i<s.length;i++){ x=(x*31+s.charCodeAt(i))|0; } return "c"+(x>>>0).toString(36); };
const cb=$("#checklist-body");
DATA.checklist.forEach((t)=>{
  const id=h(t);
  const l=el("label"); l.innerHTML=`<input type="checkbox" data-id="${id}" ${saved[id]?"checked":""}><span>${esc(t)}</span>`;
  cb.appendChild(l);
});
function syncProgress(){
  const boxes=[...cb.querySelectorAll("input")];
  const done=boxes.filter(b=>b.checked).length;
  $("#progress-txt").textContent=`${done} / ${boxes.length}`;
  $("#progress-bar").style.width=(boxes.length?done/boxes.length*100:0)+"%";
  const state={}; boxes.forEach(b=>state[b.dataset.id]=b.checked);
  try{ localStorage.setItem(key,JSON.stringify(state)); }catch(e){}
}
cb.addEventListener("change",syncProgress); syncProgress();

/* open items */
const ob=$("#open-body");
DATA.open.forEach(o=>{ const d=el("div","row"); d.innerHTML=`<span class="badge ${o.done?"done":"todo"}">${o.done?"已定":"待定"}</span><span>${esc(o.text)}</span>`; ob.appendChild(d); });

/* transfer + practices */
const tb2=$("#transfer-body");
(DATA.transfer||[]).forEach(t=>{ const d=el("div","transfer"); d.innerHTML=`<div class="t">${esc(t.title)}</div>${t.detail?`<div class="d">${esc(t.detail)}</div>`:""}${t.links.map(l=>`<a href="${safeUrl(l.url)}" target="_blank" rel="noopener" >${esc(l.text)}</a>`).join(" ")}`; tb2.appendChild(d); });
const pb=$("#practices-body");
(DATA.practices||[]).forEach((t,i)=>{ const d=el("div"); d.innerHTML=`<span class="n">${i+1}</span><span>${esc(t)}</span>`; pb.appendChild(d); });

/* food filter & search (pure client-side, zero network requests) */
(function initFood(){
  const root = $("#food");
  if(!root) return;
  if (!foodCards.length) return;
  const count = $("#food-count");
  const empty = $("#food-empty");
  const search = $("#food-search");
  const regionBtns = [...root.querySelectorAll(".food-chip[data-region]")];
  const catBtns = [...root.querySelectorAll(".food-chip[data-cat]")];
  // 小螢幕以系統選單呈現同一份分類，與用餐卡的捷徑同步。
  const category = el("select", "food-select");
  category.setAttribute("aria-label", "美食類型");
  catBtns.forEach(btn => category.add(new Option(btn.textContent, btn.dataset.cat)));
  $(".food-row", root).insertBefore(category, search);
  let region = "全部";

  function apply(resetScroll = true) {
    const readingResults = resetScroll && root.getBoundingClientRect().top < mast.offsetHeight - 4;
    const tokens = search.value.toLowerCase().split(/\s+/).filter(Boolean);
    let shown = 0;
    for (const card of foodCards) {
      const {region: area, cat, q} = card.dataset;
      const visible = (region === "全部" || area === region)
        && (category.value === "全部類型" || cat === category.value)
        && tokens.every(token => q.includes(token));
      card.hidden = !visible;
      if (visible) shown++;
    }
    count.textContent = `顯示 ${shown} / ${foodCards.length}`;
    empty.hidden = shown > 0;
    if (readingResults) root.scrollIntoView({block: "start"});
  }

  function updateFilters() {
    for (const btn of [...regionBtns, ...catBtns]) {
      const on = btn.dataset.region === region || btn.dataset.cat === category.value;
      btn.classList.toggle("on", on);
      btn.setAttribute("aria-pressed", String(on));
    }
    apply();
  }
  regionBtns.forEach(btn => btn.addEventListener("click", () => {
    region = btn.dataset.region;
    updateFilters();
  }));
  catBtns.forEach(btn => btn.addEventListener("click", () => {
    category.value = btn.dataset.cat;
    updateFilters();
  }));
  category.addEventListener("change", updateFilters);
  search.addEventListener("input", () => apply());
  search.addEventListener("keydown", e => {
    if (e.isComposing || e.keyCode === 229 || e.key !== "Escape" || !search.value) return;
    e.preventDefault();
    search.value = "";
    apply();
  });

  dayWrap.addEventListener("click", e => {
    const term = e.target.closest(".mtag[data-goto]")?.dataset.goto;
    if (!term) return;
    const isCategory = cuisines.includes(term);
    region = "全部";
    category.value = isCategory ? term : "全部類型";
    search.value = isCategory ? "" : term;
    updateFilters();
    if (location.hash !== "#food") location.hash = "#food";
    else root.scrollIntoView({block:"start"});
  });
  apply(false);
})();

/* glossary */
const gb=$("#gloss-body");
DATA.glossary.forEach(([jp,zh])=>{ const d=el("div"); d.innerHTML=`<span class="jp">${esc(jp)}</span><span class="zh">${esc(zh)}</span>`; gb.appendChild(d); });

/* credits */
const cr=$("#credits");
const used=new Set([...document.querySelectorAll('.gallery img')].map(i=>i.getAttribute('src').split('/').pop().replace('.jpg','')).concat(['hero']));
Object.entries(DATA.credits).filter(([slug])=>used.has(slug)).forEach(([slug,c])=>{
  const d=el("div"); d.innerHTML=`${esc(slug)} · ${esc((c.artist||"").slice(0,60))} · ${esc(c.license||"")} · <a href="${c.page}" target="_blank" rel="noopener">Commons</a>`; cr.appendChild(d);
});

/* 標記閱讀中的章節，讓固定頁首保留當天的資訊。 */
const chapters = [...document.querySelectorAll("section[id]")];
const navLinks = [...document.querySelectorAll("#nav a")];
let highlighted;
function markChapter() {
  const edge = mast.offsetHeight + 64;
  let chapter;
  for (const section of chapters) {
    if (section.getBoundingClientRect().top > edge) break;
    chapter = section;
  }
  if (chapter === highlighted) return;
  highlighted = chapter;
  navLinks.forEach(a => {
    if (chapter && a.hash === "#" + chapter.id) a.setAttribute("aria-current", "location");
    else a.removeAttribute("aria-current");
  });
  const i = stations.findIndex(a => a.hash === "#" + chapter?.id);
  $("#day-label").textContent = i < 0 ? "每日行程" : `第 ${DATA.days[i].no} 天`;
  if (i >= 0) { picked = i; arrive(i); }
}
window.addEventListener("scroll", markChapter, {passive:true});
window.addEventListener("resize", markChapter);
markChapter();
</script>
</body></html>
"""


def _safe_http_url(url: str) -> str:
    return url if re.match(r"^https?://", url or "", re.I) else "#"


def _inline_bold(text: str) -> str:
    return re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escape(text))


def render_food_section(food: list[dict]) -> str:
    total = len(food)
    if total == 0:
        return (
            '<section id="food"><div class="wrap">\n'
            '  <div class="sec-head"><span class="no">FOOD</span><h2>美食候選</h2><span class="sub">0 家</span></div>\n'
            '  <div class="food-unsynced">美食清單尚未同步</div>\n'
            '</div></section>'
        )

    top_cats = [cat for cat, _ in Counter(it["cat_group"] for it in food if it["cat_group"]).most_common()]

    region_chips = [
        '<button type="button" class="food-chip on" data-region="全部" aria-pressed="true">全部</button>'
    ]
    for reg in FOOD_REGIONS:
        color = FOOD_REGION_COLORS.get(reg, "var(--teal)")
        region_chips.append(
            f'<button type="button" class="food-chip" data-region="{escape(reg, quote=True)}" '
            f'style="--rc:{color}" aria-pressed="false">'
            f'<span class="food-chip__dot" aria-hidden="true"></span>{escape(reg)}</button>'
        )

    cat_chips = [
        '<button type="button" class="food-chip on" data-cat="全部類型" aria-pressed="true">全部類型</button>'
    ]
    for cat in top_cats:
        cat_chips.append(
            f'<button type="button" class="food-chip" data-cat="{escape(cat, quote=True)}" '
            f'aria-pressed="false">{escape(cat)}</button>'
        )

    cards_html: list[str] = []
    for it in food:
        reg = it["region"]
        color = FOOD_REGION_COLORS.get(reg, "var(--teal)")
        area = it["area"]
        tag_text = f"{reg} · {area}" if area and area != "—" else reg
        note = it["note"]
        is_long_note = len(note) > FOOD_NOTE_MAX_LEN
        if is_long_note:
            short_note = note[:FOOD_NOTE_MAX_LEN] + "…"
            note_html = (
                f'<div class="food-note food-note--trunc" title="{escape(note, quote=True)}">'
                f'<span class="food-note__short">{_inline_bold(short_note)}</span>'
                f'<span class="food-note__full">{_inline_bold(note)}</span>'
                f'</div>'
            )
            card_title_attr = f' title="{escape(note, quote=True)}"'
        else:
            note_html = f'<div class="food-note">{_inline_bold(note)}</div>' if note else ""
            card_title_attr = ""

        ja_html = f'<div class="food-ja">{escape(it["name_ja"])}</div>' if it["name_ja"] else ""
        sig = it["signature"]
        sig_title = f' title="{escape(sig, quote=True)}"' if len(sig) > 36 else ""

        sources = it.get("sources") or []
        if sources:
            def _label(s):
                lb = (s.get("label") or "").strip()
                if any(k in lb for k in ("新增", "既有", "補查", "分享頁", "整理")):
                    return "參考"
                return lb or "參考"
            links_html = "".join(
                f'<a href="{escape(_safe_http_url(s["url"]), quote=True)}" target="_blank" rel="noopener">{escape(_label(s))}</a>'
                for s in sources
            )
        elif it.get("source_label"):
            links_html = f'<span>{escape(it["source_label"])}</span>'
        else:
            links_html = ""

        haystack = " ".join(
            part for part in (it["name_zh"], it["name_ja"], sig, note) if part
        ).lower()

        cards_html.append(
            f'<article class="food-card" tabindex="0" style="--rc:{color}" '
            f'data-region="{escape(reg, quote=True)}" '
            f'data-cat="{escape(it["cat_group"], quote=True)}" '
            f'data-q="{escape(haystack, quote=True)}"{card_title_attr}>'
            f'<div class="food-card__head">'
            f'<div class="food-names"><div class="food-zh">{escape(it["name_zh"])}</div>{ja_html}</div>'
            f'<span class="food-tag" title="{escape(tag_text, quote=True)}">'
            f'<span class="food-tag__dot" aria-hidden="true"></span>'
            f'<span class="food-tag__txt">{escape(tag_text)}</span></span>'
            f'</div>'
            f'<div class="food-cat">{escape(it["category"])}</div>'
            f'<div class="food-sig"{sig_title}>{escape(sig)}</div>'
            f'{note_html}'
            f'<div class="food-foot">'
            f'<span class="food-price">{escape(it["price"])}</span>'
            f'<span class="food-links">{links_html}</span>'
            f'</div>'
            f'</article>'
        )

    return (
        '<section id="food"><div class="wrap">\n'
        f'  <div class="sec-head"><span class="no">FOOD</span><h2>美食候選</h2>'
        f'<span class="sub">{total} 家・依區域與類型篩選</span></div>\n'
        '  <div class="food-bar" role="region" aria-label="美食篩選">\n'
        '    <div class="food-row">\n'
        f'      <div class="food-chips" role="group" aria-label="依區域篩選">{"".join(region_chips)}</div>\n'
        '      <input type="search" id="food-search" class="food-search" placeholder="搜尋店名或招牌" aria-label="搜尋店名或招牌" autocomplete="off">\n'
        f'      <div class="food-count" id="food-count" aria-live="polite">顯示 {total} / {total}</div>\n'
        '    </div>\n'
        f'    <div class="food-chips" role="group" aria-label="依類型篩選">{"".join(cat_chips)}</div>\n'
        '  </div>\n'
        f'  <div class="food-grid" id="food-grid">\n    ' + "\n    ".join(cards_html) + "\n  </div>\n"
        '  <div class="food-empty" id="food-empty" hidden>沒有符合的店，試試其他關鍵字</div>\n'
        '</div></section>'
    )


def render(data: dict) -> str:
    html = HTML
    food = data.get("food") or []
    food_section = render_food_section(food)
    replacements = (data["meta"].get("privacy") or {}).get("replacements") or {}
    for src, dst in replacements.items():
        food_section = food_section.replace(src, dst)
    html = html.replace("__TITLE__", "2027 關西 5 天 4 夜｜家庭行程")
    html = html.replace("__BUILT__", escape(data["built_at"]))
    html = html.replace("__SITE_URL__", data["meta"].get("site_url", ""))
    html = html.replace("__FOOD_SECTION__", food_section)
    html = html.replace("__TAXFREE_SECTION__", render_taxfree(data.get("taxfree") or {}))
    public_meta = {k: v for k, v in data["meta"].items() if k not in ("privacy", "site_url")}
    public_data = {k: v for k, v in data.items() if k != "food"}
    payload = json.dumps({**public_data, "meta": public_meta}, ensure_ascii=False, separators=(",", ":"))
    for src, dst in replacements.items():
        payload = payload.replace(src, dst)
    payload = payload.replace("</", "<\\/")
    return html.replace("__DATA__", payload)


def validate_data(data: dict) -> None:
    """Fail the build on empty or structurally broken output.

    The parser is deliberately tolerant, so a missing note or a renamed table
    used to still produce a plausible-looking but empty site. These are hard
    stops; warnings stay in the printed summary.
    """
    errors: list[str] = []
    days = data.get("days") or []
    if not days:
        errors.append("no days parsed")
    seen_nos: set[int] = set()
    total_rows = 0
    total_meals = 0
    for d in days:
        no = d.get("no")
        if no in seen_nos:
            errors.append(f"duplicate Day {no}")
        seen_nos.add(no)
        try:
            _date.fromisoformat(d.get("date", ""))
        except ValueError:
            errors.append(f"Day {no}: invalid date {d.get('date')!r}")
        rows = [r for p in d.get("plans") or [] for r in p.get("rows") or []]
        total_rows += len(rows)
        if not rows:
            errors.append(f"Day {no}: no timeline rows")
        for r in rows:
            if not str(r.get("time", "")).strip():
                errors.append(f"Day {no}: row without time ({r.get('activity', '')[:20]})")
        for m in d.get("meals") or []:
            total_meals += len(m.get("items") or [])
            for it in m.get("items") or []:
                if not str(it.get("name", "")).strip():
                    errors.append(f"Day {no}: meal item without name")
        for p in d.get("plans") or []:
            for r in p.get("rows") or []:
                for m in r.get("meals") or []:
                    total_meals += len(m.get("items") or [])
    if total_rows == 0:
        errors.append("no timeline rows at all")
    if total_meals == 0:
        errors.append("no meal items parsed")
    if not data.get("food"):
        errors.append("no food items parsed (check the food note path)")
    if not data.get("checklist"):
        errors.append("no checklist items parsed")
    if not (data.get("taxfree") or {}).get("blocks"):
        errors.append("no taxfree blocks parsed (check section 12 headings)")
    if errors:
        raise ValueError("build validation failed:\n- " + "\n- ".join(errors))
    print(f"validated · {len(days)} days · {total_rows} rows · {total_meals} meal items")


def build() -> None:
    data = build_data()
    validate_data(data)
    (ROOT / "_shots").mkdir(exist_ok=True)
    (ROOT / "_shots/data.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    (ROOT / "index.html").write_text(render(data), encoding="utf-8")
    days = len(data["days"])
    stops = sum(len(p["rows"]) for d in data["days"] for p in d["plans"])
    food_cnt = len(data.get("food") or [])
    print(
        f"built index.html · {days} days · {stops} timeline rows · "
        f"{len(data['checklist'])} checklist items · {food_cnt} food items"
    )


if __name__ == "__main__":
    build()
    if "--watch" in sys.argv:
        stamp = NOTE.stat().st_mtime
        print(f"watching {NOTE.name} … Ctrl-C to stop")
        try:
            while True:
                time.sleep(2)
                if NOTE.stat().st_mtime != stamp:
                    stamp = NOTE.stat().st_mtime
                    try:
                        build()
                        print("rebuilt at", time.strftime("%H:%M:%S"))
                    except Exception as exc:  # noqa: BLE001
                        print("build failed:", exc)
        except KeyboardInterrupt:
            pass
