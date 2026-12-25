"""Readable paired result drawn from model receipts, validated copy and independent QA."""
from .publication import safe_text


def state(ok):
    return "通过" if ok else "未通过"


def assessment(summary, ratings, a, b, source, before, after, budget):
    labels = {"A":"Luna", "B":"三模型", "tie":"持平"}
    costs = summary["cost_usd"]
    lines = [
        "# IPO Insight v2.0 配对验收", "",
        "两组使用同一份原始 PDF 和相同的财务底稿。A 组由 Luna 独立完成。"
        "B 组由 Luna 筛查、Terra 专项复核、Sol 分析核心观点，再由独立的 Luna 请求对照原文审查。"
        "当前结果只用于研究。", "", "## 验收结果", "",
        "| 版本 | 研究 | 证据 | 展示 | 分析单元有出处 | PPT 页数 | 原生图表 |",
        "| --- | --- | --- | --- | ---: | ---: | ---: |",
    ]
    for arm, proof in (("A",a),("B",b)):
        gates = summary["gates"][arm]
        lines.append(f"| {labels[arm]} | {state(gates['research'])} | {state(gates['evidence'])} | "
                     f"{state(gates['presentation'])} | {proof['bound_units']}/{proof['required_units']} | "
                     f"{proof['slides']} | {proof['native_charts']} |")
    lines.extend(["",
        "出处统计包括分析页主结论、正文要点和图表展项。研究底稿和公司介绍另行审查，不并入该分母。", ""])
    for item in source.get("shared_percentage_headers",{}).values():
        proof = item["proof"]
        lines.extend([
            f"PDF 第 {proof['page']} 页有 {len(set(item['displayed']))} 个展示值引用了跨列百分号。"
            "部分原始列标签未识别这个共用单位。程序保留了原始标签，并独立核对原页年份、百分号位置、"
            f"逐行数字和全部 {len(proof['observation_ids'])} 个有效观测值的单位、符号与期间。", ""])
    lines.extend([
        f"两组使用相同的 {a['verified_series_cells']} 个去重财务序列单元格。"
        f"其中 {source['uniquely_located']} 个通过第二套 PDF 解析器精确定位到唯一行名与完整数值序列。"
        f"有 {len(source['manual_review'])} 行需要查看原页。", "",
        f"正文中有 {source['narrative']['total']} 处数字或日期引用，按出现次数统计。"
        f"其中 {source['narrative']['uniquely_located']} 处可在第二次解析中按上下文或整行定位，"
        f"{len(source['narrative']['manual_review'])} 处需查看原页。"
        "精确定位只证明原文位置，期间、合并口径、单位、审计状态和经济含义仍需单独核对。",
        "", "本次没有独立人工标注集，暂不报告整体财务准确率或重大矛盾召回率。"
        "一份文件也无法估计跨项目平均成本和自动完成率。", "", "## 匿名换序评审", "",
        "| 顺序 | 研究表现较好 | 叙事表现较好 |", "| --- | --- | --- |",
    ])
    for rating in ratings:
        lines.append(f"| {' → '.join(rating['order'])} | {labels[rating['research']]} | "
                     f"{labels[rating['narrative']]} |")
    for i, rating in enumerate(ratings, 1):
        lines.extend(["",f"**第 {i} 次评审**  " + safe_text(rating["reasons"])])
    lines.extend(["", ("两次评审都没有判定三模型组退步。" if summary["consistent_non_regression"]
                      else "至少一次评审认为 Luna 基线在某项表现更好，暂不能认定新版本没有退步。")
                  + "两次评审使用同一模型。这一结果不能代替人工投研评审。",
                  "", "## 哪些判断发生了变化", ""])
    for i, page in before.story.items():
        revised = after.story[i]
        if page == revised:
            continue
        refs = ", ".join(map(str, page["pdf"]))
        lines.extend([f"### 分析页 {i}  ·  PDF {refs}", ""])
        for name, item in (("Luna",page),("三模型",revised)):
            lines.extend(["**"+name+"**  "+safe_text(item["title"]), "", safe_text(item["takeaway"]), ""])
            if "implication" in item:
                lines.extend([safe_text(item["implication"]), ""])
    lines.extend(["## 费用与用量", "",
                  "| 范围 | 请求 | 用量估算 / 美元 | 保守占用 / 美元 |", "| --- | ---: | ---: | ---: |"])
    for k,label in (("baseline","Luna 成品及其依赖阶段"), ("incremental_B","三模型额外分析和比较"),
                    ("combined_successful_pair","生成本次两套成品"),("all_attempts","全部尝试，含失败和重试")):
        row = costs[k]
        lines.append(f"| {label} | {row['requests']} | {row['estimate']:.6f} | {row['committed']:.6f} |")
    lines.extend(["", "| 模型 | 输入 | 其中缓存命中 | 输出含推理 | 保守占用 / 美元 |",
                  "| --- | ---: | ---: | ---: | ---: |"])
    for model, row in costs["by_model"].items():
        records = [r for r in budget["entries"] if r["model"] == model]
        counts = [sum(r[k] or 0 for r in records) for k in ("inputs","cached_input","outputs")]
        lines.append(f"| {model} | {counts[0]:,} | {counts[1]:,} | {counts[2]:,} | "
                     f"{row['committed']:.6f} |")
    lines.extend(["",f"共用 US$5 上限，按账本剩余 {costs['available']:.6f} 美元。"
                  "缓存写入未单列时，估算采用普通输入价，保守金额采用默认写入价。"
                  "未收到可核对回执的请求保留整笔预留。最终金额以供应商账单为准。",
                  "", "原始 PDF 的 SHA-256 为 " + summary["source"] + "。", ""])
    return "\n".join(lines)
