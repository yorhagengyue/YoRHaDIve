"""After tests/record_ui.py NAME tests/long_script.txt: what the three-minute session left behind,
and what happened when, read from the saved files and from data/session.log.

    python tests/check_long.py
"""
from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.stdout.reconfigure(encoding="utf-8")

from run_apps import DEMO, docx_paras, pptx_slides, xlsx_bold_row1, xlsx_cells  # noqa: E402


def pct(v: str) -> str:
    try:
        f = float(v.rstrip("%")) / (100 if v.endswith("%") else 1)
        return f"{round(f * 100)}%"
    except ValueError:
        return v


def main() -> int:
    rows = [json.loads(x) for x in open(ROOT / "data" / "session.log", encoding="utf-8")]
    start = max(i for i, r in enumerate(rows) if r.get("type") == "ready")
    t0 = rows[start]["t"]
    said_at = 0.0
    print("时间线（秒）：")
    for r in rows[start:]:
        k, t = r.get("type"), r["t"] - t0
        if r.get("src") == "script" and k == "said":
            said_at = t
            print(f"{t:6.1f}  人：{r['text'] or '（动了一下鼠标）'}"[:110])
        elif k == "log" and str(r.get("text", "")).startswith("heard as"):
            print(f"{t:6.1f}      听成 {r['text'][9:]}")
        elif k == "paused":
            print(f"{t:6.1f}      停住（{'你说等一下' if r.get('why') == 'asked' else '你动了鼠标'}）")
        elif k == "gear":
            print(f"{t:6.1f}      换到{'云端' if r.get('to') == 'cloud' else '本地'}（{r.get('why')}）")
        elif k == "say":
            print(f"{t:6.1f}      它说：{r['text'][:50]}")
        elif k == "ignored":
            print(f"{t:6.1f}      没当成指令")
        elif k == "task_done" and r.get("path") != "settings":
            print(f"{t:6.1f}      做完（{r.get('outcome')}，{r.get('path')}，{r.get('steps')} 步，{r.get('ms', 0) / 1000:.1f} 秒，说完后 {t - said_at:.1f} 秒）")
        elif k == "error":
            print(f"{t:6.1f}      出错：{r['text'][:60]}")
    print(f"全程 {rows[-1]['t'] - t0:.0f} 秒\n")

    checks: list[tuple[str, bool, str]] = []
    x = DEMO / "进度.xlsx"
    if x.exists():
        try:
            c = xlsx_cells(x)
            table = {c.get(f"A{i}", ("", ""))[0]: (c.get(f"B{i}", ("", ""))[0], pct(c.get(f"C{i}", ("", ""))[0])) for i in range(2, 9) if c.get(f"A{i}", ("", ""))[0]}
            head = [c.get(k, ("", ""))[0] for k in ("A1", "B1", "C1")]
            checks.append(("表头和三行都在", head == ["项目", "负责人", "进度"] and set(table) >= {"界面改版", "接口联调", "测试"}, f"{head} {list(table)}"))
            checks.append(("说错后只改了小张（50%），小李没动（60%）", table.get("测试", ("", ""))[1] == "50%" and table.get("接口联调", ("", ""))[1] == "60%",
                           f"小张 {table.get('测试', ('', '?'))[1]}，小李 {table.get('接口联调', ('', '?'))[1]}"))
            checks.append(("回退后「文档 小陈」那行没了", "文档" not in table, f"行：{list(table)}"))
            checks.append(("第一行加粗", xlsx_bold_row1(x), ""))
            checks.append(("被鼠标打断后继续，小王改成 90% 并保存", table.get("界面改版", ("", ""))[1] == "90%", f"小王 {table.get('界面改版', ('', '?'))[1]}"))
        except (zipfile.BadZipFile, KeyError, PermissionError) as e:
            checks.append(("进度.xlsx 读得出来", False, type(e).__name__))
    else:
        checks.append(("存出了 进度.xlsx", False, f"文件夹里有 {sorted(p.name for p in DEMO.iterdir()) if DEMO.exists() else []}"))
    d = DEMO / "周报.docx"
    if d.exists():
        paras = docx_paras(d)
        text = [t for _, t in paras]
        checks.append(("文档标题是「本周进度」且用了标题样式", bool(paras) and "本周进度" in paras[0][1] and paras[0][0].lower() in ("1", "heading1", "标题1"), f"首段样式 {paras[0][0] if paras else ''!r}"))
        checks.append(("说错的那句没写进去，写的是改口后的", any("测试下周加人" in t for t in text) and not any("测试进度偏慢" in t for t in text), f"{text}"))
        checks.append(("回退后「这句是多余的」没了，别的还在", not any("多余" in t for t in text) and any("界面改版完成八成" in t for t in text), f"{text}"))
    else:
        checks.append(("存出了 周报.docx", False, ""))
    if d.exists():
        text = [t for _, t in docx_paras(d)]
        with zipfile.ZipFile(d) as z:
            body = z.read("word/document.xml").decode("utf-8")
        checks.append(("Excel 的表粘进了 Word", "小王" in body and "接口联调" in body and "<w:tbl>" in body, f"文档里{'有' if '<w:tbl>' in body else '没有'}表格，段落：{text[:6]}"))
    pp = DEMO / "汇报.pptx"
    if pp.exists():
        slides = [" ".join(x) for x in pptx_slides(pp)]
        checks.append(("幻灯片三页：汇报、风险、下周计划", len(slides) == 3 and "本周进度汇报" in slides[0] and "风险" in slides[1] and "下周计划" in slides[2], f"{len(slides)} 页：{[x[:20] for x in slides]}"))
        checks.append(("喊停再回退后，那三行没留下", not any("联调" in x or "加人" in x for x in slides), f"{[x[:30] for x in slides]}"))
    else:
        checks.append(("存出了 汇报.pptx", False, ""))
    for name, ok, detail in checks:
        print(("ok   " if ok else "FAIL ") + name + (f"   [{detail}]" if detail and not ok else ""))
    print(f"\n{sum(ok for _, ok, _ in checks)}/{len(checks)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
