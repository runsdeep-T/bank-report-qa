"""Recover page-local evidence from the text layer of the annual reports.

Run python extract.py after downloading the reports. No API or OCR service is
used. Coordinates are PDF points; all page references count the cover as page 1.
"""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re

import pymupdf as fitz

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
BUDGET = 900
NUMBER = re.compile(r"^(?:[（(\[+−-]?[\d,.，]+(?:[%％‰]|[）)\]]|倍|万元|亿元|元|个基点|个百分点)?|[-—–－]+|不适用|N/A)$")
DATE = re.compile(r"^(?:19|20)\d\d(?:年(?:度|末|底|初|[1-9]\d?月(?:\d+日)?)?)?$")
UNIT = re.compile(r"(?:单位[：:]|人民币|百万元|亿元人民币|金额以|金额为|金额单位|以[万千百亿]+元|币种[：:]|除另有[说明标注]|除特别[说明标注])")
TITLE = re.compile(r"^(?:第[零一二三四五六七八九十百0-9]+[章节篇部]|[一二三四五六七八九十]+、|\d{1,2}(?:\.\d{1,2}){1,3}\s*[\u4e00-\u9fff]|[（(][一二三四五六七八九十]+[)）])")
COMMON = re.compile(r"^(?:财务(?:数据|指标|概[况要]|报[告表]|摘要)|会计数据和财务指标摘要|[行董监]事?长致[辞词]|公司(?:基本情况|治理|简介)|管理层讨论与分析|风险管理|审计报告|重要(?:事项|提示)|释义|目录|合并(?:资产负债表|利润表|现金流量表|股东权益变动表)|财务报表附注)(?:[（(]续[）)])?$")
FOOT = re.compile(r"^(?:第?\d{1,4}(?:页)?|[/／\\—-]+|[（(]\d+[）)])$")


@dataclass
class Cell:
    left: float
    right: float
    size: float
    text: str


def clean(text):
    text = re.sub(r"[\x00-\x1f\u200b\ufeff]", "", text)
    text = re.sub(r"\s+", " ", text.strip())
    return re.sub(r"(?<=[\u3400-\u9fff\d]) (?=[\u3400-\u9fff])|(?<=[\u3400-\u9fff]) (?=\d)", "", text)


def merge_fragments(group):
    """Join font changes and footnote marks without joining adjacent amounts."""
    out = []
    for _, x, end, size, text in sorted(group, key=lambda a: a[1]):
        if out:
            last = out[-1]
            gap = x - last.right
            # Text engines sometimes put several year headings into one line.
            different_dates = re.search(r"\d{4}年(?:\d+月\d+日|末|度)?$", last.text) and re.fullmatch(r"20\d\d", text)
            if gap < 0.54 * min(size, last.size) and not different_dates:
                if text == last.text and abs(x - last.left) < 0.4:
                    continue
                space = " " if gap > 0.8 and re.search("[a-zA-Z]$", last.text) and re.match("[a-zA-Z]", text) else ""
                last.text += space + text
                last.right = max(last.right, end)
                last.size = max(last.size, size)
                continue
        out.append(Cell(x, end, size, text))
    return out


def read_lines(page):
    """Cluster spans by baseline; strip page decorations only in the margins."""
    spans = []
    # Ignore stale /ActualText entries that replace visible content with text
    # from an unrelated page (e.g. ABC p.171 and ICBC p.280).
    flags = fitz.TEXT_PRESERVE_LIGATURES | fitz.TEXT_PRESERVE_WHITESPACE | fitz.TEXT_IGNORE_ACTUALTEXT
    for block in page.get_text("dict", flags=flags)["blocks"]:
        for line in block.get("lines", []):
            for s in line["spans"]:
                text = clean(s["text"])
                if text:
                    spans.append((s["origin"][1], s["bbox"][0], s["bbox"][2], s["size"], text))
    groups = []
    for span in sorted(spans):
        if not groups or span[0] - groups[-1][0][0] > min(4.1, 0.42 * max(span[3], groups[-1][0][3])):
            groups.append([])
        groups[-1].append(span)
    result = []
    for group in groups:
        cells = merge_fragments(group)
        y = group[0][0]
        if y < page.rect.height * .08 or y > page.rect.height * .92:
            total = "".join(c.text for c in cells)
            if re.search(r"(?:年度报告|年报[告]?|股份有限公司)", total) and max(c.size for c in cells) <= 11.5:
                cells = [c for c in cells if TITLE.search(c.text)]
            elif (("股东情况" in total and ("财务报告" in total or "公司治理" in total))
                  or ("董事长致辞" in total and "财务摘要" in total and "公司简介" in total)):
                continue
            elif len(cells) == 1 and FOOT.fullmatch(total):
                continue
            elif y < 55 and len(cells) > 1 and max(c.size for c in cells) < 11 and "股东" in total:
                continue
        if cells:
            result.append(cells)
    return unwrap_rows(result)


def unwrap_rows(lines):
    """Two lines of a long label may straddle the baseline of figures."""
    result = []
    i = 0
    while i < len(lines):
        if i + 2 < len(lines):
            a, row, b = lines[i:i + 3]
            if (len(a) == len(b) == 1 and len(row) >= 2 and sum(map(in_column, row)) >= 2
                    and abs(a[0].left - b[0].left) < 30 and not in_column(a[0]) and not in_column(b[0])):
                left, right = min(a[0].left, b[0].left), max(a[0].right, b[0].right)
                label = a[0].text + b[0].text
                split_name = in_column(row[0]) and right < row[0].left + 6 and len(a[0].text) >= 7
                split_change = re.search("增减|百分点|变化|增幅|同期", label)
                if (split_name or split_change) and not any(left + 4 < (c.left + c.right) / 2 < right - 4 for c in row):
                    result.append(sorted([*row, Cell(left, right, a[0].size, label)], key=lambda cell: cell.left))
                    i += 3
                    continue
        result.append(lines[i])
        i += 1
    return result


def in_column(cell):
    return bool(NUMBER.fullmatch(cell.text) or DATE.fullmatch(cell.text))


def line_text(row):
    return " | ".join(c.text for c in row)


def table_runs(lines):
    """Find vertically adjacent numeric rows, then include nearby column headings."""
    seeds = []
    for i, row in enumerate(lines):
        n = sum(map(in_column, row))
        if n >= 2 or (n and len(row) > 1 and len(row[0].text) <= 25 and in_column(row[-1])):
            seeds.append(i)
    runs = []
    for i in seeds:
        new_header = (sum(bool(DATE.fullmatch(c.text)) for c in lines[i]) >= 2 and runs
                      and not any(DATE.fullmatch(c.text) for c in lines[runs[-1][1]]))
        if runs and not new_header and i - runs[-1][1] <= 4 and all(
            len(line_text(row)) <= 56 and not re.search("[。；！]", line_text(row))
            for row in lines[runs[-1][1] + 1:i]
        ):
            runs[-1][1] = i
        else:
            runs.append([i, i])
    last = -1
    for a, b in runs:
        if b == a and (len(lines[a]) < 3 or sum(map(in_column, lines[a])) < 2):
            continue
        for j in range(a - 1, max(a - 6, last, -1), -1):
            txt = line_text(lines[j])
            if len(txt) > 72 or re.search("[。；！？]", txt) or TITLE.match(txt) or COMMON.match(txt):
                break
            if len(lines[j]) > 1 or UNIT.search(txt) or re.search("增[减长幅]|同期|上年|本期|本年|报告期|项目|指标|20[0-9]{2}年|占比|余额|变动", txt):
                a = j
            else:
                break
        last = b
        yield a, b + 1


def align(lines):
    """Map sparse headings onto numeric column positions, keeping every value."""
    # Recurrent row widths determine the grid. Wider exceptions remain intact.
    normal = [r for r in lines if sum(map(in_column, r)) >= 2] or lines
    sizes = Counter(len(r) for r in normal)
    count = max(k for k, n in sizes.items() if n >= max(sizes.values()) * .35)
    template = max((r for r in normal if len(r) == count), key=lambda r: (
        not in_column(r[0]), sum(in_column(c) and not DATE.fullmatch(c.text) for c in r)))
    width = max(map(len, lines))
    aligned = []
    for row in lines:
        if len(row) >= count:
            values = [c.text for c in row] + [""] * (width - len(row))
        else:
            values = [""] * width
            pos = -1
            for i, cell in enumerate(row):
                # Largest numeric columns are right aligned. Headings are often centred.
                def distance(j):
                    anchor = template[j]
                    return min(abs(cell.right - anchor.right),
                               abs(cell.left + cell.right - anchor.left - anchor.right) / 2,
                               abs(cell.left - anchor.left) if j == 0 else float("inf"))
                pos = min(range(pos + 1, count - len(row) + i + 1), key=distance)
                values[pos] = cell.text
        aligned.append(values)
    return aligned


def render(row):
    if sum(bool(item) for item in row) == 1:
        return "".join(row)
    return " | ".join(row).rstrip(" |")


def table_chunks(lines):
    rows = align(lines)
    first = next((i for i, r in enumerate(lines) if len(r) > 1 and any(in_column(c) and not DATE.fullmatch(c.text) for c in r[1:])), 0)
    header = rows[:min(first, 5)]
    units = []
    for row in rows:
        for text in row:
            if UNIT.search(text) and len(text) < 60 and text not in units:
                units.append(text)
    part = []
    size = 0
    for row in rows:
        rendered = render(row)
        if size + len(rendered) > BUDGET and len(part) > len(header) + 1:
            yield {"type": "table", "text": "\n".join(map(render, part)), "rows": part, "units": "；".join(units[:6])}
            part = header.copy()
            size = sum(len(render(r)) + 1 for r in part)
        part.append(row)
        size += len(rendered) + 1
    if part:
        yield {"type": "table", "text": "\n".join(map(render, part)), "rows": part, "units": "；".join(units[:6])}


def paragraphs(lines):
    """Preserve paragraph breaks. For two-column prose read down each column."""
    if len(lines) >= 5 and sum(len(r) == 2 and min(map(lambda c: len(c.text), r)) > 10 for r in lines) > len(lines) * .55:
        lines = [[c] for k in (0, 1) for row in lines for c in row
                 if (c.left < 280) == (k == 0)]
    part = ""
    for row in lines:
        text = line_text(row)
        if not text:
            continue
        if len(part) + len(text) > BUDGET and len(part) > 0:
            yield {"type": "text", "text": part}
            part = ""
        if part and (part.endswith(("。", "：", "；", "！", "？")) or TITLE.match(text) or len(part.rsplit("\n", 1)[-1]) < 24 or len(row) > 1):
            part += "\n"
        part += text
    if part:
        yield {"type": "text", "text": part}


def chunks(lines):
    start = 0
    for a, b in table_runs(lines):
        yield from paragraphs(lines[start:a])
        yield from table_chunks(lines[a:b])
        start = b
    yield from paragraphs(lines[start:])


def heading(lines, previous):
    top = ["".join(c.text for c in row) for row in lines[:6]]
    if any(re.match(r"^(?:20[0-9]{2}年度)?财务报表附注", t) for t in top):
        return "财务报表附注"
    if any(re.match(r"^截至20[0-9]{2}年.*止年度财务报表", t) for t in top):
        return "财务报表"
    for row in lines[:12]:
        t = "".join(c.text for c in row)
        if len(row) > 2 or not (3 <= len(t) <= 48) or re.search("[,，。；：…]|\.{3,}", t):
            continue
        if COMMON.fullmatch(t) or (TITLE.match(t) and max(c.size for c in row) >= 10.4):
            return t
        if len(row) == 1 and row[0].size >= 14 and re.fullmatch(r"[\u4e00-\u9fff、（）]{4,26}", t):
            return t
    return previous


def process(source):
    code = source["code"]
    pdf = DATA / "reports" / (code + ".pdf")
    if hashlib.sha256(pdf.read_bytes()).hexdigest() != source["sha256"]:
        raise ValueError(f"{code}: PDF 与 sources.json 中的 SHA-256 不符")
    meta = {key: source[key] for key in ("code", "name", "year")}
    pages, records = [], []
    chapter = "封面与重要提示"
    with fitz.open(pdf) as doc:
        if len(doc) != source["pages"]:
            raise ValueError(f"{code}: 页数不符")
        outline = {p: clean(t) for level, t, p in doc.get_toc() if level <= 3 and 2 <= len(t) <= 48 and ".pdf" not in t.lower()}
        # Some outlines point every entry to the cover.
        if len(outline) < 3:
            outline = {}
        for page in doc:
            number = page.number + 1
            lines = read_lines(page)
            pages.append("\n".join(map(line_text, lines)))
            chapter = outline.get(number) or heading(lines, chapter)
            for i, chunk in enumerate(chunks(lines), 1):
                records.append({"id": f"{code}-p{number:04d}-{i:02d}", **meta, "chapter": chapter, "page": number, **chunk})
    path = DATA / "pages" / f"{code}.json"
    path.write_text(json.dumps(pages, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{code}  {len(pages)} 页  {len(records)} 块  {sum(r['type'] == 'table' for r in records)} 表格块", flush=True)
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=4, help="并行处理 PDF 的进程数")
    args = parser.parse_args()
    sources = json.loads((ROOT / "sources.json").read_text(encoding="utf-8"))
    (DATA / "pages").mkdir(exist_ok=True, parents=True)
    staging = DATA / "chunks.jsonl.tmp"
    with ProcessPoolExecutor(max_workers=args.workers) as pool, staging.open("w", encoding="utf-8") as f:
        for records in pool.map(process, sources):
            for record in records:
                f.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
    staging.replace(DATA / "chunks.jsonl")


if __name__ == "__main__":
    main()
