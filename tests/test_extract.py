#!/usr/bin/env python3
"""extract.py 的判据。

跑法: ClassLive.app/Contents/MacOS/python tests/test_extract.py
      ⚠️ **没有 `pytest` 入口**：本文件只有 `main()`，pytest 一条都收集不到
         （= 静默恒绿）；唯一的批量入口是 `scripts/check.py`，它按文件逐个跑。

语料是作者本机的真实课件（`~/UCD`）。**找不到就跳过那一条并说明，不假装通过。**
本测试**只读**：合成 PPTX 写在 `tempfile.mkdtemp()` 里，绝不碰仓库里的任何文件。

## 每一条都对着一个具体的失败

不凑覆盖率。最要紧的几条：run 粘连、**表格整块丢失**（表格在 `<p:graphicFrame>`
而不在 `<p:sp>`）、版式噪声污染、坏文件静默变空、扫描件静默变空。
⚠️ **别在这里写「共 N 条」** —— 那个数腐坏得比谁都快（本文件已经腐坏过一次）。
"""
from __future__ import annotations

import collections
import pathlib
import shutil
import sys
import tempfile
import zipfile

HERE = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

import extract                                                     # noqa: E402

UCD = pathlib.Path.home() / "UCD"
RESULTS: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok))
    print(f"  {'✅' if ok else '❌'} {name}" + (f"\n      {detail}" if detail else ""))


SKIPPED: list[tuple[str, str]] = []


def skip(name: str, why: str) -> None:
    """跳过一条**依赖本机真实样本**的判据。

    ⚠️⚠️ **必须进统计**（2026-09-28 审查指出）：原来只打印一行，于是
       `~/UCD` 不存在时（换台机器 / CI / 样本被删）依赖真样本的**关键用例全部
       静默跳过**，结算行照样 `0/0 通过`、退出码 0 —— 一个"看起来绿、其实
       什么都没验"的绿。下面结算时会把跳过当成**没通过**处理。
    """
    SKIPPED.append((name, why))
    print(f"  ⚪ {name}（跳过：{why}）")


def first(pattern: str):
    hits = sorted(UCD.rglob(pattern)) if UCD.is_dir() else []
    hits = [h for h in hits if "/.Trash/" not in str(h)]
    return hits[0] if hits else None


def spread_of(blocks) -> collections.Counter:
    per_page = collections.defaultdict(set)
    for b in blocks:
        per_page[b.page].add(b.text)
    c: collections.Counter = collections.Counter()
    for texts in per_page.values():
        for t in texts:
            c[t] += 1
    return c


# ---- 合成 PPTX（内部接缝 `_pptx_blocks` 的测试夹具）----

_NSDECL = ('xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
           'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"')


def _sp(ph_type, text):
    # ph_type=None 表示**没有 <p:ph>** 的纯文本框（真实语料 696 个那一类）
    nv = (f'<p:nvSpPr><p:nvPr><p:ph type="{ph_type}"/></p:nvPr></p:nvSpPr>' if ph_type
          else '<p:nvSpPr><p:nvPr/></p:nvSpPr>')
    return (f'<p:sp>{nv}<p:txBody><a:bodyPr/>'
            f'<a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:txBody></p:sp>')


def _slide(*shapes):
    return ('<?xml version="1.0"?><p:sld ' + _NSDECL +
            '><p:cSld><p:spTree>' + "".join(shapes) + '</p:spTree></p:cSld></p:sld>')


def _make_pptx(path, slides):
    with zipfile.ZipFile(path, "w") as z:
        for i, xml in enumerate(slides, 1):
            z.writestr(f"ppt/slides/slide{i}.xml", xml)


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="cl_extract_"))
    try:
        print("\n1. PPTX 同段落 run 不粘连")
        f = first("ECON10740__Week2*.pptx")
        if f is None:
            skip("run 不粘", "找不到 ECON10740__Week2*.pptx")
        else:
            texts = [b.text for b in extract.extract(f, ocr=False).blocks]
            check("标题完整成句（含 'Communicating Ideas in Economics'）",
                  any("Communicating Ideas in Economics" in t for t in texts))
            check("没有把相邻 run 粘成 'EconomicsDr. Ciara Whelan'",
                  not any("EconomicsDr." in t for t in texts))

        print("\n2. 标题占位符被标成 title 档（并钉住 kind 表与说明表键集相同）")
        check("⭐ BLOCK_KINDS 与 KIND_MEANING 键集完全相同（新增 kind 不许漏说明）",
              set(extract.BLOCK_KINDS) == set(extract.KIND_MEANING),
              f"只在一侧={set(extract.BLOCK_KINDS) ^ set(extract.KIND_MEANING)}")
        if f is None:
            skip("title 档", "同上，找不到样本")
        else:
            kinds = {b.kind for b in extract.extract(f, ocr=False).blocks}
            check("出现了 kind='title'", "title" in kinds, f"出现的 kind={sorted(kinds)}")

        print("\n3. ⭐ 表格不漏（<p:graphicFrame>）")
        g = first("SDGs.pptx")
        if g is None:
            skip("表格", "找不到 SDGs.pptx")
        else:
            r = extract.extract(g, ocr=False)
            tbl = [b.text for b in r.blocks if b.kind == "table"]
            check("抽到了 kind='table' 的块", bool(tbl), f"共 {len(tbl)} 块")
            check("表格内容真的进来了（含 'End poverty in all its forms everywhere'）",
                  any("End poverty in all its forms everywhere" in t for t in tbl),
                  f"前两块：{tbl[:2]}")

        print("\n3b. ⭐⭐ 嵌套表格不重复计数（2026-09-30 修）")
        # ⚠️⚠️ 来由：`tbl.iter("a:tr")` / `tr.iter("a:tc")` 都是**递归**的 ——
        #    嵌套表格的内层单元格会被数**两遍**（一遍算进外层那一行、一遍自己成行），
        #    而表格块的去向是**术语候选池** → 重复计数会污染它。
        #    ⚠️ 内容**不会**因此丢：内层段落仍在外层单元格的 `_paragraphs(tc)` 里
        #       （那个函数是**故意**递归的，见它自己的 docstring）。
        #    → 所以判据钉的是「**恰好一次**」，不是「有没有」。
        # ⚠️ 变异验证：把 `findall` 换回 `iter` -> 这条红（INNER 数到 3 次、块数 2）。
        # ⚠️ 走内部接缝 `_slide_blocks`（它自己的 docstring 就写着「测试直接打它」），
        #    不用往仓库塞真课件。
        _inner = ("<a:tbl><a:tr><a:tc><a:txBody><a:bodyPr/>"
                  "<a:p><a:r><a:t>INNER</a:t></a:r></a:p>"
                  "</a:txBody></a:tc></a:tr></a:tbl>")
        _xml = _slide(
            "<p:graphicFrame><a:graphic><a:graphicData><a:tbl><a:tr>"
            "<a:tc><a:txBody><a:bodyPr/>"
            "<a:p><a:r><a:t>OUTER_LEFT</a:t></a:r></a:p></a:txBody></a:tc>"
            "<a:tc><a:txBody><a:bodyPr/>" + _inner + "</a:txBody></a:tc>"
            "</a:tr></a:tbl></a:graphicData></a:graphic></p:graphicFrame>")
        _blocks, _ = extract._slide_blocks(extract._parse(_xml.encode()), 1)
        _tblr = [b.text for b in _blocks if b.kind == "table"]
        check("⭐⭐ 嵌套表格：内层文字**只算一次**、块数等于**顶层**行数",
              len(_tblr) == 1 and sum(t.count("INNER") for t in _tblr) == 1,
              f"块={_tblr!r}")
        check("⚠️ 但内层文字**不许丢**（它仍在外层单元格里）",
              any("INNER" in t for t in _tblr), f"块={_tblr!r}")

        print("\n4. ⭐ 版式噪声：跑马灯的跨张数算得对，且不产生被排除的 kind")
        h = first("ECON10790__Chapter 14.pptx")
        if h is None:
            skip("版式噪声", "找不到 ECON10790__Chapter 14.pptx")
        else:
            # 跨张数由**消费者**（prep）算 —— extract 只保证 page 正确。
            # 所以这里验的正是「page 没有错位」这一条代理指标。
            r = extract.extract(h, ocr=False)
            sp = spread_of(r.blocks)
            hdr = [(t, c) for t, c in sp.most_common() if t.startswith("Ch 14")]
            ratio = (hdr[0][1] / r.stats.pages) if hdr else 0.0
            check(f"跑马灯跨张数 >90%（实测 {hdr[0][1] if hdr else 0}/{r.stats.pages}）",
                  ratio > 0.9, f"top={hdr[:2]}")
            bad = sorted({b.kind for b in r.blocks} - set(extract.BLOCK_KINDS))
            check("没有产出 BLOCK_KINDS 之外的 kind", not bad, f"越界={bad}")

        print("\n5. ⭐ 打不开的文件不静默")
        real = first("SOC10020__Picketty*.pdf") or first("*.pdf")
        cases = {
            "空文件": b"",
            "非 PDF（纯文本改名）": b"this is not a pdf at all\n" * 40,
            # ⚠️ 两个小问题（2026-09-28 审查指出）：① `read_bytes()[:8000]` 先把
            #    整个 PDF 读进内存再切片（`open().read(8000)` 就够）；
            #    ② 回退桩 `b"%PDF-1.4"` 是**完整**的一个头、不是"截断的" ——
            #    那测的是"只有头"这种坏输入，与这一档声称的对不上。
            "截断的真 PDF": ((real.open("rb").read(8000) if real
                              else (b"%PDF-1.4\n" + b"%" * 400)[:60])),
        }
        for i, (label, data) in enumerate(cases.items()):
            p = tmp / f"bad{i}.pdf"
            p.write_bytes(data)
            r = extract.extract(p)
            check(f"{label} -> status != 'ok' 且有 error",
                  r.status != "ok" and bool(r.error), f"status={r.status} err={r.error[:60]}")
            # ⚠️ 光有 status 不够：外层 try/except 也会给出非 ok —— 那样就把
            #    「显式判 doc is None」的好处（**说人话的错误**）漏掉了。
            #    所以再钉一条：错误必须是句子，不是 Python 内部结构。
            check(f"{label} -> error 是说人话的句子，不是 Python 异常内脏",
                  "object has no attribute" not in r.error
                  and not r.error.startswith(("AttributeError", "TypeError")),
                  f"err={r.error[:60]}")

        print("\n6. 全空 -> status='empty'（不是 'ok' 空表）")
        only_num = tmp / "blank.pptx"
        _make_pptx(only_num, [_slide(_sp("sldNum", "2"), _sp(None, "   "))])
        r = extract.extract(only_num)
        check("只有页码/空白的课件 -> 'empty'", r.status == "empty",
              f"status={r.status} blocks={len(r.blocks)}")

        print("\n7. 无 <p:ph> 的文本框标成 'textbox'（不再混进 body）")
        lib = first("ECON10740__Library session*.pptx")
        if lib is None:
            skip("textbox 标签", "找不到 Library session 那份")
        else:
            blocks = extract.extract(lib, ocr=False).blocks
            check("有 kind='textbox' 的块", any(b.kind == "textbox" for b in blocks))
            check("图库版权行被标成 textbox 而不是 body",
                  any(b.kind == "textbox" and "licensed under" in b.text for b in blocks))

        print("\n8. stats 能逐因报出跳过了什么（审计用）")
        mixed = tmp / "mixed.pptx"
        _make_pptx(mixed, [_slide(_sp("sldNum", "7"), _sp("title", "Real Title"),
                                  _sp("ftr", "University Name"), _sp("body", "content"))])
        st = extract.extract(mixed).stats
        check("skipped_by_reason 记到 sldNum", st.skipped_by_reason.get("sldNum") == 1,
              f"reasons={st.skipped_by_reason}")
        check("skipped_by_reason 记到 ftr", st.skipped_by_reason.get("ftr") == 1)
        check("被排除的页码/页脚文字没有进 blocks",
              "7" not in [b.text for b in extract.extract(mixed).blocks]
              and "University Name" not in [b.text for b in extract.extract(mixed).blocks])
        check("title/body 照常进来",
              {b.kind for b in extract.extract(mixed).blocks} == {"title", "body"},
              f"kinds={sorted({b.kind for b in extract.extract(mixed).blocks})}")

        print("\n9. ⭐ 扫描件（无文字层的页）走 OCR 且标成 'ocr'")
        if real is None:
            skip("OCR 兜底", "没有可用的扫描件样本")
        else:
            on = extract.extract(real, ocr=True)
            off = extract.extract(real, ocr=False)
            check("开 OCR 时报出了 ocr_pages > 0", on.stats.ocr_pages > 0,
                  f"ocr_pages={on.stats.ocr_pages}")
            check("OCR 出来的块 kind='ocr'", any(b.kind == "ocr" for b in on.blocks))
            check("关 OCR 时同文件字符更少（证明 OCR 真的加了东西）",
                  on.chars > off.chars, f"on={on.chars} off={off.chars}")

        print("\n10. DOCX（2026-09-28 进支持集）")
        W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        docx = tmp / "s.docx"
        with zipfile.ZipFile(docx, "w") as z:
            z.writestr("word/document.xml", f"""<?xml version="1.0"?>
<w:document xmlns:w="{W}"><w:body>
<w:p><w:r><w:t>ECON10740 Exploring Economics</w:t></w:r></w:p>
<w:p><w:r><w:t>Week 3 </w:t></w:r><w:r><w:t>Lecture Notes</w:t></w:r></w:p>
<w:tbl><w:tr><w:tc><w:p><w:r><w:t>SDG</w:t></w:r></w:p></w:tc>
<w:tc><w:p><w:r><w:t>Goal 4</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
<w:p><w:r><w:t>AFTER_THE_TABLE</w:t></w:r></w:p>
</w:body></w:document>""".encode())

        r = extract.extract(docx)
        texts = [b.text for b in r.blocks]
        check("DOCX 抽得到字", r.status == "ok" and r.chars > 0, f"{r.status} {r.chars}")
        check("同段多个 run 不粘连（按 w:p 分）",
              "Week 3 Lecture Notes" in texts, str(texts[:3]))
        check("表格行成块、单元格用 ' | ' 连",
              any(b.kind == "table" and " | " in b.text for b in r.blocks),
              str([b.text for b in r.blocks if b.kind == "table"]))
        # ⭐ 这条是**区分性**的：把实现写成「两次 iter()`（先全部表格再全部段落）」
        #    —— 那是 pptx 那条路的写法 —— 这条就会红。见 `_docx_blocks` 的注释。
        # ⚠️⚠️ 两处都会**抛 ValueError 而不是报 ❌**（2026-09-28 审查指出）：
        #    · `texts.index(…)` 找不到那个标记就抛；
        #    · `max(…)` 在**一个表格块都没有**时抛空序列 —— 而"表格抽不出来"
        #      恰恰就是这条判据要守的那个失败 → 测试**崩掉**，后面所有断言不跑，
        #      汇总行也没有。先算好、判存在性，再比大小。
        _tbl = [i for i, b in enumerate(r.blocks) if b.kind == "table"]
        check("⭐ 顺序保真：表格后面的段落仍在表格之后",
              ("AFTER_THE_TABLE" in texts and bool(_tbl)
               and texts.index("AFTER_THE_TABLE") > max(_tbl)),
              f"tbl={_tbl} texts={texts}")
        check("DOCX 没有页的概念 -> page 一律 1",
              all(b.page == 1 for b in r.blocks))

        bad_docx = tmp / "notzip.docx"
        bad_docx.write_bytes(b"definitely not a zip")
        rb = extract.extract(bad_docx)
        check("非 zip 的 .docx -> unreadable，**异常没逃出去**",
              rb.status == "unreadable" and "ZipFile" in rb.error, f"{rb.status} {rb.error}")

        noxml = tmp / "noxml.docx"
        with zipfile.ZipFile(noxml, "w") as z:
            z.writestr("hello.txt", b"hi")
        rn = extract.extract(noxml)
        check("zip 里没有 word/document.xml -> unreadable",
              rn.status == "unreadable" and "document.xml" in rn.error,
              f"{rn.status} {rn.error}")

        print("\n10a. ⭐ DOCX 嵌套表格不重复计数（2026-12-02）")
        # ⚠️ 与 3b（pptx）同一条教训：`el.iter(w:tr)` + `tr.iter(w:tc)` 都是递归的，
        #    嵌套表格的内层文字会**进两次块**（去向是术语候选池 → 重复加权）。
        #    实测过：外层 tc 里有内层 tbl 时，抽出
        #    `table | OUTER-A INNER-NESTED-TEXT | INNER-NESTED-TEXT | OUTER-B` 与 `table | INNER-NESTED-TEXT`。
        # ⚠️ 变异验证：两处 `findall` 换回 `iter` -> 这条红（块数 2、INNER 数到 2 次）。
        nest = tmp / "nest.docx"
        with zipfile.ZipFile(nest, "w") as z:
            z.writestr("word/document.xml", f"""<?xml version="1.0"?>
<w:document xmlns:w="{W}"><w:body><w:tbl>
<w:tr><w:tc><w:p><w:r><w:t>OUTER-A</w:t></w:r></w:p></w:tc>
<w:tc><w:tbl><w:tr><w:tc><w:p><w:r><w:t>INNER-NESTED-TEXT</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
</w:tc></w:tr>
<w:tr><w:tc><w:p><w:r><w:t>OUTER-B</w:t></w:r></w:p></w:tc></w:tr>
</w:tbl></w:body></w:document>""".encode())
        rn_tbl = [b.text for b in extract.extract(nest).blocks if b.kind == "table"]
        check("⭐ DOCX 嵌套表格：顶层两行两块，内层文字只算一次",
              len(rn_tbl) == 2 and sum(t.count("INNER-NESTED-TEXT") for t in rn_tbl) == 1,
              f"块={rn_tbl!r}")
        check("⚠️ 但内层文字不许丢（仍在外层单元格里）",
              any("INNER-NESTED-TEXT" in t for t in rn_tbl), f"块={rn_tbl!r}")

        print("\n10b. ⭐ 不可信 XML：带 DTD / 实体的成员一律拒收（2026-12-02）")
        # ⚠️⚠️ 触发：`ET.fromstring` 会展开实体 —— 436 字节的三层嵌套实体炸弹能求值出
        #    1 亿字符（1 s），再加一层 10 亿；`_MAX_XML_BYTES` 只看解压后体积，完全挡不住。
        #    课件（docx / pptx）的 OOXML 成员本来没有 DTD，所以判据就是拒收。
        _evil = (b'<!DOCTYPE x [<!ENTITY a "LOL">]><x><y>&a;</y></x>')
        try:
            extract._parse(_evil)
            check("带 DTD 的 XML 被 _parse 拒收", False, "_parse 没抛，实体被展开了")
        except ValueError as e:
            check("带 DTD 的 XML 被 _parse 拒收", "DTD" in str(e) or "实体" in str(e), str(e)[:60])
        except Exception as e:                                        # noqa: BLE001
            check("带 DTD 的 XML 被 _parse 拒收", False, f"抛的是 {type(e).__name__}: {e}")
        # ⭐ 走真入口：几百字节的坏成员**不许**变成整份 unreadable 之外的东西（也不能崩）
        evil_docx = tmp / "evil.docx"
        with zipfile.ZipFile(evil_docx, "w") as z:
            z.writestr("word/document.xml",
                       b'<?xml version="1.0"?><!DOCTYPE d [<!ENTITY e "EXPANDED">]>'
                       b'<w:document xmlns:w="' + W.encode() + b'"><w:body>'
                       b'<w:p><w:r><w:t>&e;</w:t></w:r></w:p></w:body></w:document>')
        re_ = extract.extract(evil_docx)
        check("带 DTD 的 docx -> unreadable，实体没被展开",
              re_.status == "unreadable" and "EXPANDED" not in "".join(b.text for b in re_.blocks),
              f"{re_.status} {re_.error[:60]}")

        print("\n10c. ⭐ 内容控件（w:sdt）里的表格行 / 正文不许丢（2026-12-03 OCR 审查）")
        # ⚠️ Word「重复节」把 `<w:tr>` 包在 `w:sdt/w:sdtContent` 里；10a 改成 `findall` 后裸取直接子节点
        #    会把这些行静默丢掉。正文层的 sdt（块级内容控件）以前就一直被跳过。
        # ⚠️ 变异验证：`_w_children` 换回裸 `findall` / `for el in body` -> 这条红。
        sdt = tmp / "sdt.docx"
        with zipfile.ZipFile(sdt, "w") as z:
            z.writestr("word/document.xml", f"""<?xml version="1.0"?>
<w:document xmlns:w="{W}"><w:body>
<w:sdt><w:sdtContent><w:p><w:r><w:t>BODY-IN-SDT</w:t></w:r></w:p></w:sdtContent></w:sdt>
<w:tbl>
<w:tr><w:tc><w:p><w:r><w:t>ROW-PLAIN</w:t></w:r></w:p></w:tc></w:tr>
<w:sdt><w:sdtContent><w:tr><w:tc><w:p><w:r><w:t>ROW-IN-SDT</w:t></w:r></w:p></w:tc>
<w:sdt><w:sdtContent><w:tc><w:p><w:r><w:t>CELL-IN-SDT</w:t></w:r></w:p></w:tc></w:sdtContent></w:sdt>
</w:tr></w:sdtContent></w:sdt>
</w:tbl></w:body></w:document>""".encode())
        _sb = extract.extract(sdt).blocks
        _st = [b.text for b in _sb if b.kind == "table"]
        check("⭐ sdt 里的表格行与单元格都抽到、各只一次",
              _st == ["ROW-PLAIN", "ROW-IN-SDT | CELL-IN-SDT"], f"块={_st!r}")
        check("⭐ 正文层 sdt 里的段落抽到",
              any(b.text == "BODY-IN-SDT" and b.kind == "body" for b in _sb),
              f"{[(b.kind, b.text) for b in _sb]!r}")

        print("\n10d. ⭐ UTF-16 编码的实体炸弹也要拒收（2026-12-03 OCR 审查）")
        # ⚠️ 实测：带 BOM 的 UTF-16 里 `<!DOCTYPE` 字节间夹 NUL，按字节 `in` 判不中，expat 照样展开实体。
        # ⚠️ 变异验证：去掉 `_parse` 里的 UTF-16 分支 -> 这条红（抽出 AAAA…）。
        _x16 = ('<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE r [<!ENTITY a "AAAA">'
                '<!ENTITY b "&a;&a;&a;">]><r>&b;</r>').encode("utf-16")
        try:
            _r16 = extract._parse(_x16)
            check("UTF-16 带 DTD 的 XML 被 _parse 拒收", False, f"没抛，展开成 {(_r16.text or '')[:20]!r}")
        except ValueError as e:
            check("UTF-16 带 DTD 的 XML 被 _parse 拒收", "DTD" in str(e) or "实体" in str(e) or "编码" in str(e), str(e)[:60])
        _ok16 = ('<?xml version="1.0" encoding="UTF-16"?><r>ok</r>').encode("utf-16")
        try:
            check("⚠️ 正常 UTF-16 XML 仍能解析", extract._parse(_ok16).text == "ok")
        except Exception as e:                                        # noqa: BLE001
            check("⚠️ 正常 UTF-16 XML 仍能解析", False, f"{type(e).__name__}: {e}")

        print("\n11. expand()：文件夹取一层（拖拽落点用）")
        d = tmp / "mats" / "sub"
        d.mkdir(parents=True)
        (tmp / "mats" / "a.pdf").write_bytes(b"")
        (tmp / "mats" / "b.pptx").write_bytes(b"")
        (tmp / "mats" / "c.txt").write_bytes(b"")
        (d / "deep.pdf").write_bytes(b"")           # 第二层：**不该**被取到

        ok1, drop1 = extract.expand([str(tmp / "mats")])
        names = sorted(pathlib.Path(p).name for p in ok1)
        check("文件夹里支持的都被取到", names == ["a.pdf", "b.pptx"], str(names))
        # ⭐ 变异点：把 `iterdir()` 换成 `rglob()` 这条就红。
        check("⭐ 只展开一层，不递归（子文件夹里的不取）",
              "deep.pdf" not in names, str(names))
        check("文件夹本身不算 dropped", drop1 == [], str(drop1))

        empty_dir = tmp / "nothing"
        empty_dir.mkdir()
        (empty_dir / "x.txt").write_bytes(b"")
        ok2, drop2 = extract.expand([str(empty_dir)])
        check("文件夹里一个能抽的都没有 -> 整体进 dropped",
              ok2 == [] and drop2 == [str(empty_dir)], f"{ok2} {drop2}")

        ok3, drop3 = extract.expand([str(docx), "/nope/x.txt", "/nope/y.pdf"])
        check("散文件：不支持的进 dropped",
              str(docx) in ok3 and drop3 == ["/nope/x.txt"], f"{ok3} {drop3}")
        # ⚠️ **不存在的路径只要后缀支持就放行** —— 这是刻意的，不是漏判：
        #    `expand` 只按后缀认（那正是 `is_supported` 的口径），**存在性是
        #    `extract()` 的活**（它会返回 status="unreadable" 并写人话）。
        #    在这里多查一次 `exists()` 就等于把「能不能收」的判据写成两份。
        check("⚠️ 不存在的路径：按后缀放行（存在性归 extract() 管）",
              "/nope/y.pdf" in ok3 and "/nope/y.pdf" not in drop3,
              f"{ok3} {drop3}")
        check("expand 保持输入顺序", [pathlib.Path(p).name for p in
                                     extract.expand(
                                         [str(tmp / "mats" / "b.pptx"),
                                          str(tmp / "mats" / "a.pdf")])[0]]
              == ["b.pptx", "a.pdf"])

        check("is_supported 认 .docx（且它是支持集的唯一定义点）",
              extract.is_supported("x.docx") and not extract.is_supported("x.txt"))

        bad = [n for n, ok in RESULTS if not ok]
        print(f"\n{'=' * 62}")
        print(f"{len(RESULTS) - len(bad)}/{len(RESULTS)} 通过")
        if bad:
            print("失败：")
            for n in bad:
                print(f"  ❌ {n}")
        if SKIPPED:
            print(f"\n⚠️ 另有 {len(SKIPPED)} 条**跳过**（依赖本机真实样本）：")
            for _n, _w in SKIPPED:
                print(f"  ⚪ {_n} —— {_w}")
        # ⚠️⚠️ **"没跑全"与"跑过且通过"必须分开**（2026-09-28 审查指出）：
        #    有跳过（或一条判据都没跑到）时返回非零 —— 否则换台机器跑出来的
        #    `0/0 通过` 会被当成真绿。这条是本仓库「负结果不许读起来像穷尽」
        #    在测试结算行上的同一形状。
        if bad:
            return 1
        if SKIPPED or not RESULTS:
            print("⚠️ 有跳过 / 根本没跑到判据 —— 这次**不足以**当作通过。")
            return 77   # 非零照旧（不许当绿）；77 让 scripts/check.py 认出是「缺样本跳过」而不是失败
        return 1 if bad else 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
