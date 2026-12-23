"""Run the independent, page-checked benchmark. Only the question goes to Engine."""
import json
import re
import unicodedata
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path

OUT = Path(__file__).resolve().parent / "evaluation"
ALIASES = {
    "净息差": ("净利息收益率", "净息差", "净利息收益率(NIM)", "NIM"),
    "营业收入": ("营业收入", "营收", "营业总收入"),
    "总资产": ("总资产", "资产总额", "资产总计"),
    "拨备覆盖率": ("拨备覆盖率", "不良贷款拨备覆盖率", "贷款减值准备对不良贷款比率"),
    "基本每股收益": ("基本每股收益", "每股基本收益", "归属于本行普通股股东的基本每股收益"),
    "资本充足率": ("资本充足率", "总资本充足率"),
    "不良贷款率": ("不良贷款率", "不良率", "不良贷款比率", "不良贷款比例"),
    "归母净利润": ("归母净利润", "归属于本行股东的净利润", "归属于母公司股东的净利润",
                 "归属于母公司所有者的净利润", "净利润(归属于母公司股东)", "归属于上市公司股东的净利润"),
}
PITFALLS = {
    "Q01": "同一张表还列出净利差 1.78%。净息差应读“净利息收益率”一行。",
    "Q02": "利息净收入只覆盖部分业务。应取全年营业收入，并保留原表的百万元单位。",
    "Q03": "资产总额是年末余额。若误取上年列，会读到 40,571,149 百万元。",
    "Q04": "拨备覆盖率和贷款拨备率的分母不同。行名旁的上标 9 是脚注编号。",
    "Q05": "同页还披露每股股利和每股净资产。基本每股收益的单位是元/股。",
    "Q06": "同页的一级资本充足率为 12.70%，核心一级资本充足率为 11.43%，均需排除。",
    "Q07": "表中有空列。上年末的 1.07% 和同比上升的 0.01 个百分点都容易被误取。",
    "Q08": "同页包含年度与季度数据。还需排除扣非归母净利润 69,819 百万元。",
    "Q09": "比较需覆盖 10 家银行，排除分部贷款数据。工行和建行同为 1.31%，并列次序可互换。",
    "Q10": "各行对归母净利润的行名不同。应剔除少数股东损益，避免混入扣非或仅普通股股东口径。",
}
METHOD = [
    "答案按结构化字段评分。要求返回非空答复，银行代码、名称、指标、单位、披露数值和操作均正确。跨行题还要求全样本无遗漏或重复，最低值题升序、最高值题降序，同值可并列。",
    "原页命中要求银行代码、PDF 页码与人工标注一致，且同一文本行出现对应指标或别名及正确当期值。页码从封面起算。每题每家银行只计一次，其他页的等价证据不计入原页命中。",
    "入选块至多 12 条，基线取无过滤的语义与 BM25 融合前 5 条。两者的候选数量不同，原页覆盖率用于诊断证据定位，不能直接衡量同一截断位置上的算法优劣。答案得分与原页覆盖率分别统计。",
]


def compact(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(value)))


def number(value):
    try:
        n = Decimal(str(value).replace(",", ""))
        return n if n.is_finite() else None
    except InvalidOperation:
        return None


def unit(value):
    return compact(value).replace("人民币", "").replace("每股", "元/股") if value is not None else ""


def row_match(text, metric, value):
    """Read the first numeric cell after a label, allowing a superscript or notes column."""
    names = "|".join(re.escape(a) for a in ALIASES[metric])
    # Anchoring keeps 一级资本充足率 and 扣非净利润 out of their parent metrics.
    label = rf"^\|*(?:{names})(?:\((?:元/股|元|%|\d+)\)|\d{{1,2}}(?=\|))*"
    for line in str(text).splitlines():
        line = compact(re.sub(r"[ \t]+", "|", str(line).strip())).replace(",", "")
        line = re.sub(r"\|+", "|", line)
        match = re.match(label + r"\|*(?:\d{1,2}\|+)?([+-]?\d+(?:\.\d+)?)(?![\d.])", line)
        if match and number(match[1]) == number(value):
            return True
    return False


def original_hits(ref, metric, chunks):
    return [h.get("id") for h in chunks
            if str(h.get("code")) == ref["code"] and str(h.get("page")) == str(ref["page"])
            and row_match(h.get("text", ""), metric, ref["value"])]


def evaluate(gold, result, error=None):
    refs, op, metric = gold["references"], gold["operation"], gold["metric"]
    items, hits = result.get("items") or [], result.get("hits") or []
    baseline = (result.get("baseline") or [])[:5]
    codes = [str(i.get("code")) for i in items]
    predicted = {str(i.get("code")): i for i in items}
    errors, detail = [], []
    if error:
        errors.append(f"运行失败（{error}）")
    if not str(result.get("answer") or "").strip():
        errors.append("没有返回文字答案")
    for field, title, expected, valid in (
        ("operation", "操作", op, (op,)),
        ("metric", "指标", metric, ALIASES[metric]),
        ("unit", "单位", gold["unit"], (gold["unit"],)),
    ):
        actual = result.get(field)
        if (unit(actual) if field == "unit" else compact(actual)) not in valid:
            errors.append(f"{title}应为 {expected}，返回 {actual!s}")
    extra = sorted(set(codes) - set(gold["codes"]))
    duplicates = [c for c, n in Counter(codes).items() if n > 1]
    if extra:
        errors.append("多出银行代码 " + "、".join(extra))
    if duplicates:
        errors.append("重复银行代码 " + "、".join(duplicates))
    for ref in refs:
        code = ref["code"]
        item = predicted.get(code)
        issues = []
        if not item:
            issues.append("缺少预测")
        else:
            if item.get("name") != ref["name"]:
                issues.append(f"名称返回 {item.get('name')}")
            if number(item.get("value")) != number(ref["value"]):
                issues.append(f"标准值 {ref['value']}，预测值 {item.get('value')}")
            if unit(item.get("unit")) != gold["unit"]:
                issues.append(f"单位应为 {gold['unit']}，返回 {item.get('unit')}")
            if compact(item.get("metric")) not in ALIASES[metric]:
                issues.append(f"指标应为 {metric}，返回 {item.get('metric')}")
        if issues:
            errors.append(ref["name"] + " " + "，".join(issues))
        detail.append(dict(code=code, name=ref["name"], expected=ref["value"],
                           predicted=item.get("value") if item else None, issues=issues,
                           selected_ids=original_hits(ref, metric, hits),
                           baseline_ids=original_hits(ref, metric, baseline)))
    values = [number(i.get("value")) for i in items]
    ordered = bool(values) and None not in values and values == sorted(values, reverse=op == "max")
    if op != "lookup" and values and not ordered:
        errors.append("比较结果未按" + ("升序" if op == "min" else "降序") + "排列")
    selected = sum(bool(r["selected_ids"]) for r in detail)
    base = sum(bool(r["baseline_ids"]) for r in detail)
    analysis = ("；".join(errors) + "。" if errors else PITFALLS.get(gold["id"], "各项均通过。"))
    missed = [r["name"] for r in detail if not r["selected_ids"]]
    if missed:
        analysis += "入选块未命中" + "、".join(missed) + "的标注原页及对应数据行。"
    return dict(id=gold["id"], question=gold["question"], gold=gold, prediction=result,
                passed=not errors, error=error, problems=errors, analysis=analysis, checks=detail,
                covered=len(set(codes) & set(gold["codes"])), expected=len(refs), ordered=ordered,
                selected_hits=selected, baseline_hits=base)


def summarize(records):
    return dict(questions=len(records), passed=sum(r["passed"] for r in records),
                failures=sum(bool(r["error"]) for r in records),
                references=sum(r["expected"] for r in records),
                selected_hits=sum(r["selected_hits"] for r in records),
                baseline_hits=sum(r["baseline_hits"] for r in records))


def ratio(n, total):
    return f"{n}/{total}（{n / total:.1%}）" if total else "无样本"


def markdown(report):
    s = report["summary"]
    out = ["# 2025 年银行年报问答评测", "",
           f"共 {s['questions']} 题，结构化答案正确率为 **{ratio(s['passed'], s['questions'])}**，"
           f"其中 {s['failures']} 题出现运行错误。", "",
           "| 检索结果 | 标注原页覆盖率 |", "|---|---:|",
           f"| 最终入选块 | {ratio(s['selected_hits'], s['references'])} |",
           f"| 未过滤融合 Top 5 | {ratio(s['baseline_hits'], s['references'])} |", "",
           "## 评分口径", "", *[f"- {line}" for line in report["method"]], "",
           "## 逐题核对", ""]
    for r in report["results"]:
        g, p = r["gold"], r["prediction"]
        status = "通过" if r["passed"] else "未通过"
        out += [f"### {r['id']}　{r['question']}　{status}", "",
                f"**标准答案**　{g['answer']}", "", f"**系统回答**　{p.get('answer') or '无'}", "",
                f"**口径**　{g['basis']}", "",
                f"**核对**　银行覆盖 {r['covered']}/{r['expected']}，"
                f"入选块命中原页 {r['selected_hits']}/{r['expected']}，"
                f"融合前 5 条命中原页 {r['baseline_hits']}/{r['expected']}。", "",
                "| 银行 | 标准值 | PDF 原页 | 预测值 | 预测引用页 | 入选块命中 | 基线命中 |",
                "|---|---:|---:|---:|---:|---|---|"]
        pred = {str(i["code"]): i for i in p.get("items", []) if "code" in i}
        for ref, check in zip(g["references"], r["checks"]):
            item = pred.get(ref["code"], {})
            value = str(item.get("value", "—")) + str(item.get("unit", ""))
            out.append(f"| {ref['name']} | {ref['value']}{g['unit']} | {ref['page']} | {value} | "
                       f"{item.get('page', '—')} | {'是' if check['selected_ids'] else '否'} | "
                       f"{'是' if check['baseline_ids'] else '否'} |")
        if g["operation"] != "lookup":
            names = " → ".join(str(i.get("name")) for i in p.get("items", []))
            out += ["", f"**返回顺序**　{names or '无'}"]
        for title, key in (("入选块", "hits"), ("融合基线", "baseline")):
            ids = "、".join("`" + str(h.get("id")) + "`" for h in (p.get(key) or [])[:5 if key == "baseline" else None])
            out += ["", f"**{title}**　{ids or '无'}"]
        out += ["", f"**{'易错点' if r['passed'] else '误差分析'}**　{r['analysis']}", ""]
    out += ["逐块原文、来源章节、检索分数及逐行核对记录见同目录 [results.json](results.json)。", ""]
    return "\n".join(out)


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--first-run", action="store_true", help="复现首次评测，保留原有的季度处理方式")
    initial = ap.parse_args().first_run
    stem = "first-run" if initial else "results"
    gold = json.loads((OUT / "gold.json").read_text(encoding="utf-8"))
    init_error = None
    try:
        from engine import Engine
        engine = Engine(initial=initial)
    except Exception as exc:
        init_error = f"{type(exc).__name__} {exc}"
    records = []
    for q in gold:
        try:
            if init_error:
                record = evaluate(q, {}, init_error)
            else:
                prediction = engine.ask(q["question"])
                record = evaluate(q, prediction)
        except Exception as exc:
            record = evaluate(q, {}, f"{type(exc).__name__} {exc}")
        records.append(record)
        print(q["id"], "PASS" if record["passed"] else "FAIL", record["analysis"], flush=True)
        # Write a consistent checkpoint after every question, even if the next one fails.
        report = dict(method=METHOD, summary=summarize(records), results=records)
        (OUT / (stem + ".json")).write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n",
                                          encoding="utf-8")
        (OUT / (stem + ".md")).write_text(markdown(report).replace("results.json",stem+".json"), encoding="utf-8")
    print(json.dumps(summarize(records), ensure_ascii=False))


if __name__ == "__main__":
    main()
