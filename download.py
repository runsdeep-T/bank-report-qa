"""从巨潮资讯下载固定版本的年报。已通过校验的本地副本可直接复用。"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time
from urllib.parse import urlsplit

import fitz
import requests

ROOT = Path(__file__).resolve().parent
MANIFEST = ROOT / "sources.json"
REPORTS = ROOT / "data" / "reports"


def verify(path: Path, row: dict) -> None:
    """校验文件指纹与 PDF 页数，防止错误页、摘要和不同版本混入。"""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        if stream.read(5) != b"%PDF-":
            raise ValueError("文件不是 PDF，可能是网络错误页")
        stream.seek(0)
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != row["sha256"]:
        raise ValueError("文件指纹与 sources.json 不一致，需复核原文版本")
    with fitz.open(path) as doc:
        if doc.needs_pass or len(doc) != row["pages"]:
            raise ValueError("文件加密或总页数发生变化")


def fetch(row: dict, folder: Path, check_only: bool = False) -> str:
    code, url = row["code"], row["url"]
    if not re.fullmatch(r"[0-9]{6}", code):
        raise ValueError("证券代码需为六位数字")
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname != "static.cninfo.com.cn":
        raise ValueError("请使用巨潮资讯 PDF 链接")
    path = folder / f"{code}.pdf"
    if check_only:
        verify(path, row)
        return "已核验"
    if path.is_file():
        try:
            verify(path, row)
            return "复用本地文件"
        except ValueError:
            pass
    folder.mkdir(parents=True, exist_ok=True)
    headers = {"Referer": "https://www.cninfo.com.cn/", "User-Agent": "BankReportQA/1.0"}
    for attempt in range(3):
        temp = None
        try:
            with requests.get(url, stream=True, timeout=(12, 90), headers=headers) as response:
                response.raise_for_status()
                with tempfile.NamedTemporaryFile(dir=folder, suffix=".pdf", delete=False) as out:
                    temp = Path(out.name)
                    for block in response.iter_content(1024 * 256):
                        out.write(block)
            verify(temp, row)
            os.replace(temp, path)
            return "已下载并核验"
        except (requests.RequestException, ValueError) as error:
            if attempt == 2:
                raise RuntimeError(f"{url} 下载或校验失败，{error}") from error
            time.sleep(2 ** attempt)
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)
    raise RuntimeError("下载失败")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="只验证本地文件，完全离线")
    parser.add_argument("--codes", nargs="+", help="仅下载指定代码，如 601988 600036")
    parser.add_argument("--output", type=Path, default=REPORTS, help="目标目录，默认 data/reports")
    parser.add_argument("--workers", type=int, default=3, choices=range(1, 7), help="并发数")
    args = parser.parse_args()
    rows = json.loads(MANIFEST.read_text(encoding="utf-8"))
    if len({r["code"] for r in rows}) != len(rows):
        parser.error("sources.json 含重复证券代码")
    if args.codes:
        missing = set(args.codes) - {r["code"] for r in rows}
        if missing:
            parser.error("清单未收录 " + ", ".join(sorted(missing)))
        rows = [r for r in rows if r["code"] in args.codes]
    failed = total = 0
    with ProcessPoolExecutor(max_workers=1 if args.check else args.workers) as pool:
        jobs = {pool.submit(fetch, row, args.output, args.check): row for row in rows}
        for job in as_completed(jobs):
            row = jobs[job]
            try:
                status = job.result()
                total += row["pages"]
                print(f'{row["code"]} {row["name"]} · {row["year"]} 年 · {row["pages"]} 页 · {status}')
            except Exception as error:
                failed += 1
                print(f'{row["code"]} {row["name"]} · 失败 · {error}')
    print(f"核验通过 {len(rows)-failed}/{len(rows)} 份，共 {total} 页")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
