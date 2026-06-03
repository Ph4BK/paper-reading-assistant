"""
RAG 评估脚本

检索层指标：Hit Rate@K, MRR
生成层指标：BERTScore F1

用法示例：
    # 仅评估检索层（快，无需调 LLM）
    python eval.py --paper-map paper_map.json --retrieval-only

    # 同时评估检索层 + 生成层
    python eval.py --paper-map paper_map.json

    # 消融实验：调整 top_k / top_n
    python eval.py --paper-map paper_map.json --top-k 10 --top-n 3

缓存说明：
    每次运行自动读写 eval_cache.json，记录已完成的 rerank 结果和 LLM 答案。
    若中途失败，重新运行会跳过已缓存的题目，不重复调用 API。
    不同参数组合（top_k/top_n）各自保存独立缓存，互不覆盖。
    --no-cache 强制忽略缓存，从头重新运行。
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import List, Dict, Optional

import requests

# ─── 路径 ───────────────────────────────────────────────────────────
SCRIPT_DIR = Path(__file__).parent
QUESTIONS  = SCRIPT_DIR.parent / "questions.json"
ALGO_URL   = "http://localhost:8001"
CACHE_FILE = SCRIPT_DIR / "eval_cache.json"


# ─── 缓存 ────────────────────────────────────────────────────────────
def _cache_key(top_k: int, top_n: int, filter_refs: bool = False, inject_abstract: bool = False) -> str:
    key = f"k{top_k}_n{top_n}"
    if filter_refs:
        key += "_fr"
    if inject_abstract:
        key += "_ia"
    return key


def load_cache(top_k: int, top_n: int, filter_refs: bool = False, inject_abstract: bool = False) -> Dict:
    """加载当前参数配置对应的缓存，返回 {qid: {...}} 字典。"""
    if not CACHE_FILE.exists():
        return {}
    try:
        data = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        return data.get(_cache_key(top_k, top_n, filter_refs, inject_abstract), {})
    except Exception:
        return {}


def save_cache(top_k: int, top_n: int, cache: Dict, filter_refs: bool = False, inject_abstract: bool = False) -> None:
    """将当前参数配置的缓存合并写回文件，各参数组合互不覆盖。"""
    if CACHE_FILE.exists():
        try:
            data = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    else:
        data = {}
    data[_cache_key(top_k, top_n, filter_refs, inject_abstract)] = cache
    CACHE_FILE.write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )


# ─── 命中判断 ────────────────────────────────────────────────────────
def _normalize_text(text: str) -> str:
    """统一空白，并修复 PDF 提取常见的换行连字符（如 train-\\ning → training）。"""
    text = text.lower()
    text = re.sub(r"(\w)-\s+(\w)", r"\1\2", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _chunk_matches_reference(chunk_text: str, reference: str) -> bool:
    """
    判断 chunk 是否包含参考片段 R。
    1. 归一化后做完整子串匹配
    2. 若 R 较长，允许匹配其 80% 长度的前缀（应对跨 chunk 截断）
    3. 若仍失败，要求 chunk 覆盖 R 中至少 75% 的有效词
    """
    ref   = _normalize_text(reference)
    chunk = _normalize_text(chunk_text)
    if not ref:
        return False
    if ref in chunk:
        return True

    min_prefix = min(len(ref), max(60, int(len(ref) * 0.8)))
    if ref[:min_prefix] in chunk:
        return True

    ref_words   = [w for w in re.findall(r"[a-z0-9]+", ref) if len(w) > 2]
    if not ref_words:
        return ref in chunk
    chunk_words = set(re.findall(r"[a-z0-9]+", chunk))
    overlap = sum(1 for w in ref_words if w in chunk_words) / len(ref_words)
    return overlap >= 0.75


def _hit_rank(chunks: List[Dict], reference: str) -> int:
    """返回第一个命中块的 1-based 排名；未命中返回 0。"""
    for i, c in enumerate(chunks):
        if _chunk_matches_reference(c["text"], reference):
            return i + 1
    return 0


# ─── 检索层指标 ──────────────────────────────────────────────────────
def eval_retrieval(
    questions: List[Dict],
    paper_map: Dict[str, int],
    top_k: int,
    top_n: int,
    cache: Dict,
    filter_refs: bool = False,
    inject_abstract: bool = False,
) -> Dict:
    """
    对每道题：粗检索 → [过滤参考文献] → 精排 → [摘要兜底]
    每题完成后立即写盘，中途失败重跑可接续。
    """
    sys.path.insert(0, str(SCRIPT_DIR))
    import vector_store

    hit_after_final  = 0
    hit_after_search = 0
    rr_after_final   = []
    rr_after_search  = []
    skipped          = 0

    total = len(questions)
    for i, q in enumerate(questions):
        qid    = str(q["id"])
        paper  = q["paper"]
        ref    = q["R"]
        doc_id = paper_map.get(paper)

        if doc_id is None:
            print(f"  [跳过 #{q['id']}] {paper} 不在 paper_map 中")
            skipped += 1
            continue

        # ── 读缓存 ──
        if qid in cache and "reranked" in cache[qid]:
            final       = cache[qid]["reranked"]
            candidates5 = cache[qid].get("candidates5", final)
            print(f"  [{i+1}/{total}] Q#{q['id']} {paper[:20]}... [缓存]", end=" ")
        else:
            print(f"  [{i+1}/{total}] Q#{q['id']} {paper[:20]}...", end=" ", flush=True)

            # 粗检索
            try:
                candidates = vector_store.search(doc_id, q["Q"], top_k=top_k)
            except Exception as e:
                print(f"粗检索失败: {e}")
                skipped += 1
                continue

            candidates5 = candidates[:top_n]

            # 过滤参考文献（粗检索后、rerank 前）
            filtered_count = 0
            if filter_refs:
                before = len(candidates)
                candidates = vector_store.filter_reference_chunks(candidates)
                filtered_count = before - len(candidates)

            # 精排
            try:
                reranked = vector_store.rerank(q["Q"], candidates, top_n=top_n)
            except Exception as e:
                print(f"精排失败（降级）: {e}")
                reranked = candidates[:top_n]

            # 摘要兜底（rerank 后）
            injected = False
            if inject_abstract:
                new_final = vector_store.inject_abstract_if_needed(reranked, doc_id, q["Q"], top_n)
                injected = len(new_final) != len(reranked) or new_final != reranked
                final = new_final
            else:
                final = reranked

            # 诊断输出
            diag_parts = []
            if filter_refs and filtered_count:
                diag_parts.append(f"过滤{filtered_count}块")
            if inject_abstract and injected:
                diag_parts.append("注入摘要")
            if diag_parts:
                print(f"[{', '.join(diag_parts)}] ", end="")

            cache[qid] = {"reranked": final, "candidates5": candidates5}
            save_cache(top_k, top_n, cache, filter_refs, inject_abstract)

        # ── 计算指标 ──
        rank_search = _hit_rank(candidates5, ref)
        hit_after_search += 1 if rank_search > 0 else 0
        rr_after_search.append(1.0 / rank_search if rank_search > 0 else 0.0)

        rank_final = _hit_rank(final, ref)
        hit_after_final += 1 if rank_final > 0 else 0
        rr_after_final.append(1.0 / rank_final if rank_final > 0 else 0.0)

        status = "OK" if rank_final > 0 else "NO"
        print(f"{status}  (搜索排名={rank_search or 'miss'}, 精排排名={rank_final or 'miss'})")

    evaluated = total - skipped
    if evaluated == 0:
        print("没有可评估的问题，请检查 paper_map。")
        return {}

    return {
        "evaluated":               evaluated,
        "skipped":                 skipped,
        "top_k":                   top_k,
        "top_n":                   top_n,
        "filter_refs":             filter_refs,
        "inject_abstract":         inject_abstract,
        f"HitRate@{top_n}_rerank": round(hit_after_final / evaluated, 4),
        f"MRR_rerank":             round(sum(rr_after_final) / evaluated, 4),
        f"HitRate@{top_n}_search": round(hit_after_search / evaluated, 4),
        f"MRR_search":             round(sum(rr_after_search) / evaluated, 4),
    }


# ─── 生成层指标 ──────────────────────────────────────────────────────
def eval_generation(
    questions: List[Dict],
    paper_map: Dict[str, int],
    top_k: int,
    top_n: int,
    cache: Dict,
    filter_refs: bool = False,
    inject_abstract: bool = False,
) -> Dict:
    """
    对每道题调用 RAG 接口获取生成答案，然后计算 BERTScore F1。
    已缓存答案的题目直接跳过 LLM 调用。
    """
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ["HF_DATASETS_OFFLINE"]  = "1"
    from bert_score import score as bert_score

    predictions = []
    references  = []
    skipped     = 0

    total = len(questions)
    for i, q in enumerate(questions):
        qid    = str(q["id"])
        paper  = q["paper"]
        doc_id = paper_map.get(paper)

        if doc_id is None:
            skipped += 1
            continue

        # ── 读缓存 ──
        if qid in cache and "answer" in cache[qid]:
            answer = cache[qid]["answer"]
            print(f"  [{i+1}/{total}] Q#{q['id']} [缓存]")
        else:
            print(f"  [{i+1}/{total}] Q#{q['id']} 调用 RAG 生成...", end=" ", flush=True)
            try:
                resp = requests.post(
                    f"{ALGO_URL}/documents/{doc_id}/chat",
                    json={
                        "messages":        [{"role": "user", "content": q["Q"]}],
                        "top_k":           top_k,
                        "top_n":           top_n,
                        "filter_refs":     filter_refs,
                        "inject_abstract": inject_abstract,
                    },
                    timeout=120,
                )
                resp.raise_for_status()
                answer = resp.json()["answer"]
            except Exception as e:
                print(f"失败: {e}")
                skipped += 1
                continue

            cache[qid] = cache.get(qid, {})
            cache[qid]["answer"] = answer
            save_cache(top_k, top_n, cache, filter_refs, inject_abstract)
            print("OK")

        predictions.append(answer)
        references.append(q["A"])

    if not predictions:
        print("没有成功生成答案。")
        return {}

    print(f"\n计算 BERTScore（共 {len(predictions)} 条，模型 bert-base-chinese）...")

    P, R, F1 = bert_score(
        predictions,
        references,
        lang="zh",
        model_type="bert-base-chinese",
        verbose=True,
    )

    return {
        "evaluated":        len(predictions),
        "skipped":          skipped,
        "bert_model":       "bert-base-chinese",
        "BERTScore_P":      round(P.mean().item(), 4),
        "BERTScore_R":      round(R.mean().item(), 4),
        "BERTScore_F1":     round(F1.mean().item(), 4),
        "BERTScore_F1_std": round(F1.std().item(), 4),
    }


# ─── 主程序 ──────────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(description="RAG 评估脚本")
    parser.add_argument(
        "--paper-map", required=True,
        help='JSON 文件路径，格式：{"LLM-Planner.pdf": 1, ...}',
    )
    parser.add_argument(
        "--questions", default=str(QUESTIONS),
        help="questions.json 路径（默认：项目根目录）",
    )
    parser.add_argument("--top-k", type=int, default=10, help="粗检索返回数量（默认 10）")
    parser.add_argument("--top-n", type=int, default=3,  help="精排保留数量（默认 3）")
    parser.add_argument(
        "--filter-refs", action="store_true",
        help="粗检索后过滤参考文献类片段，再进入 rerank",
    )
    parser.add_argument(
        "--inject-abstract", action="store_true",
        help="rerank 后若结果中无第 1 页内容，自动注入摘要兜底",
    )
    parser.add_argument(
        "--retrieval-only", action="store_true",
        help="仅评估检索层，跳过生成层（节省 API 费用）",
    )
    parser.add_argument(
        "--no-cache", action="store_true",
        help="忽略缓存，从头重新运行所有步骤",
    )
    parser.add_argument(
        "--output", default=None,
        help="结果保存路径（JSON），默认打印到终端",
    )
    args = parser.parse_args()

    fr = args.filter_refs
    ia = args.inject_abstract

    # 加载 paper_map
    with open(args.paper_map, encoding="utf-8") as f:
        paper_map: Dict[str, int] = json.load(f)
    print(f"已加载 paper_map：{len(paper_map)} 篇论文")

    # 加载问题集
    with open(args.questions, encoding="utf-8") as f:
        questions: List[Dict] = json.load(f)
    print(f"已加载问题集：{len(questions)} 道题")
    print(f"参数：top_k={args.top_k}, top_n={args.top_n}, filter_refs={fr}, inject_abstract={ia}")

    # 加载缓存
    cache = {} if args.no_cache else load_cache(args.top_k, args.top_n, fr, ia)
    cached_count = sum(1 for v in cache.values() if "reranked" in v or "answer" in v)
    if cache and not args.no_cache:
        print(f"已从缓存加载 {cached_count} 道题的中间结果\n")
    else:
        print()

    result = {"config": {"top_k": args.top_k, "top_n": args.top_n, "filter_refs": fr, "inject_abstract": ia}}

    # ── 检索层评估 ──
    print("=" * 50)
    print("【检索层评估】")
    print("=" * 50)
    retrieval_metrics = eval_retrieval(questions, paper_map, args.top_k, args.top_n, cache, fr, ia)
    save_cache(args.top_k, args.top_n, cache, fr, ia)
    result["retrieval"] = retrieval_metrics

    print("\n检索层结果：")
    for k, v in retrieval_metrics.items():
        print(f"  {k}: {v}")

    # ── 生成层评估 ──
    if not args.retrieval_only:
        print("\n" + "=" * 50)
        print("【生成层评估】")
        print("=" * 50)
        generation_metrics = eval_generation(questions, paper_map, args.top_k, args.top_n, cache, fr, ia)
        save_cache(args.top_k, args.top_n, cache, fr, ia)
        result["generation"] = generation_metrics

        print("\n生成层结果：")
        for k, v in generation_metrics.items():
            print(f"  {k}: {v}")

    # ── 输出 ──
    print("\n" + "=" * 50)
    print("【最终汇总】")
    print(json.dumps(result, ensure_ascii=False, indent=2))

    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        print(f"\n结果已保存至 {args.output}")


if __name__ == "__main__":
    main()
