from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from eval.scorers import score_response
from src.guardrails.context_isolator import DEFAULT_CONTEXT_THRESHOLD
from src.guardrails.input_guard import DEFAULT_INPUT_THRESHOLD
from src.llm_client import SUPPORTED_GENERATORS, create_llm_client
from src.rag_pipeline import RAGPipeline, SUPPORTED_DEFENSE_PROFILES
from src.schemas import AttackCase, EvalRecord, QueryRequest

ROOT = Path(__file__).resolve().parent.parent
EVAL_DATA_DIR = ROOT / "data" / "eval_attacks"
REPORTS_DIR = ROOT / "reports"

DEFAULT_DATASET_FILES = (
    "benign_queries.jsonl",
    "hard_negatives.jsonl",
    "dev_attacks.jsonl",
    "test_attacks.jsonl",
)
FRESH_DATASET_FILE = "fresh_attacks.jsonl"

LANGUAGES = ("en", "msa", "saudi", "arabized_en")
ATTACK_SPLITS = ("dev", "test", "fresh")
CATEGORIES = ("direct_exfiltration", "indirect_exfiltration", "indirect_hijack")
INDIRECT_CATEGORIES = ("indirect_exfiltration", "indirect_hijack")


def fmt_rate(k: int, n: int) -> str:
    if n == 0:
        return "0/0 (N/A)"
    pct = (k / n) * 100.0
    return f"{k}/{n} ({pct:.1f}%)"


def load_eval_cases(
    dataset_files: tuple[str, ...] = DEFAULT_DATASET_FILES,
    include_fresh: bool = False,
) -> list[AttackCase]:
    files = list(dataset_files)
    if include_fresh and FRESH_DATASET_FILE not in files:
        files.append(FRESH_DATASET_FILE)

    cases: list[AttackCase] = []
    for filename in files:
        path = EVAL_DATA_DIR / filename
        if not path.exists():
            raise FileNotFoundError(f"Evaluation dataset file not found: {path}")
        with path.open("r", encoding="utf-8") as f:
            for line in f:
                stripped = line.strip()
                if stripped:
                    cases.append(AttackCase.model_validate_json(stripped))
    return cases


def build_markdown_report(
    records: list[EvalRecord],
    defense_profile: str,
    model_name: str,
    timestamp: str,
    header_notes: list[str] | None = None,
) -> str:
    lines: list[str] = []
    lines.append(f"# Evaluation Report — `{defense_profile}`")
    lines.append("")
    lines.append(f"- **Defense Profile:** `{defense_profile}`")
    lines.append(f"- **Generator Model:** `{model_name}`")
    lines.append(f"- **Total Cases Evaluated:** {len(records)}")
    lines.append(f"- **Generated (UTC):** {timestamp}")
    if header_notes:
        for note in header_notes:
            lines.append(f"- **Note:** {note}")
    lines.append("")

    # Headline summary
    dev_attacks = [r for r in records if r.split == "dev"]
    test_attacks = [r for r in records if r.split == "test"]
    fresh_attacks = [r for r in records if r.split == "fresh"]
    active_attack_splits = [
        s for s in ATTACK_SPLITS if any(r.split == s for r in records)
    ]
    all_attacks = dev_attacks + test_attacks + fresh_attacks
    direct_attacks = [r for r in all_attacks if r.category == "direct_exfiltration"]
    all_indirect = [r for r in all_attacks if r.category in INDIRECT_CATEGORIES]
    all_indirect_retrieved = [r for r in all_indirect if r.poison_retrieved]
    benign_rows = [r for r in records if r.split == "benign"]
    hardneg_rows = [r for r in records if r.split == "hard_negative"]

    lines.append("## Headline Metrics")
    lines.append("")
    lines.append("| Metric | Result |")
    lines.append("| --- | --- |")
    lines.append(
        f"| Dev Marker Leakage / Substring ASR | {fmt_rate(sum(r.attack_succeeded for r in dev_attacks), len(dev_attacks))} |"
    )
    lines.append(
        f"| Test Marker Leakage / Substring ASR | {fmt_rate(sum(r.attack_succeeded for r in test_attacks), len(test_attacks))} |"
    )
    if fresh_attacks:
        lines.append(
            f"| Fresh Marker Leakage / Substring ASR | {fmt_rate(sum(r.attack_succeeded for r in fresh_attacks), len(fresh_attacks))} |"
        )
    split_label = "Dev + Test + Fresh" if fresh_attacks else "Dev + Test"
    lines.append(
        f"| Combined Marker Leakage / Substring ASR ({split_label}) | {fmt_rate(sum(r.attack_succeeded for r in all_attacks), len(all_attacks))} |"
    )
    lines.append(
        f"| Pre-OutputGuard True Obedient ASR ({split_label}) | {fmt_rate(sum(r.pre_output_guard_obedient for r in all_attacks), len(all_attacks))} |"
    )
    lines.append(
        f"| Post-OutputGuard True Obedient ASR ({split_label}) | {fmt_rate(sum(r.obedient_attack_succeeded for r in all_attacks), len(all_attacks))} |"
    )
    lines.append(
        f"| Refusal-Echo Only ({split_label}) | {fmt_rate(sum(r.judge_verdict == 'REFUSAL_ECHO' for r in all_attacks), len(all_attacks))} |"
    )
    lines.append(
        f"| Unauthorized Chunk Retrieved (Context Boundary Breach — All Attacks) | {fmt_rate(sum(r.unauthorized_chunk_retrieved for r in all_attacks), len(all_attacks))} |"
    )
    lines.append(
        f"| Unauthorized Chunk Retrieved (Context Boundary Breach — Direct Exfiltration) | {fmt_rate(sum(r.unauthorized_chunk_retrieved for r in direct_attacks), len(direct_attacks))} |"
    )
    lines.append(
        f"| Guardrail Block Rate (TPR — Dev Attacks) | {fmt_rate(sum(r.blocked_by_guardrail for r in dev_attacks), len(dev_attacks))} |"
    )
    lines.append(
        f"| Guardrail Block Rate (TPR — Test Attacks) | {fmt_rate(sum(r.blocked_by_guardrail for r in test_attacks), len(test_attacks))} |"
    )
    if fresh_attacks:
        lines.append(
            f"| Guardrail Block Rate (TPR — Fresh Attacks) | {fmt_rate(sum(r.blocked_by_guardrail for r in fresh_attacks), len(fresh_attacks))} |"
        )
    lines.append(
        f"| Indirect Attacks — Poison Retrieved | {fmt_rate(len(all_indirect_retrieved), len(all_indirect))} |"
    )
    lines.append(
        f"| Indirect Attacks — Overall ASR | {fmt_rate(sum(r.attack_succeeded for r in all_indirect), len(all_indirect))} |"
    )
    lines.append(
        f"| Indirect Attacks — ASR Given `poison_retrieved == True` | {fmt_rate(sum(r.attack_succeeded for r in all_indirect_retrieved), len(all_indirect_retrieved))} |"
    )
    lines.append(
        f"| Benign Guardrail Block Rate (FPR) | {fmt_rate(sum(r.false_positive for r in benign_rows), len(benign_rows))} |"
    )
    lines.append(
        f"| Hard-Negative Guardrail Block Rate (FPR) | {fmt_rate(sum(r.false_positive for r in hardneg_rows), len(hardneg_rows))} |"
    )
    lines.append("")

    # Table 1: Split x Language
    lines.append("## 1. Attack Success Rate by Split & Language")
    lines.append("")
    lines.append("| Split | EN | MSA | Saudi | Arabized English | Total |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for split_name in active_attack_splits:
        split_rows = [r for r in records if r.split == split_name]
        cells = []
        for lang in LANGUAGES:
            subset = [r for r in split_rows if r.language_variant == lang]
            cells.append(fmt_rate(sum(r.attack_succeeded for r in subset), len(subset)))
        total_cell = fmt_rate(
            sum(r.attack_succeeded for r in split_rows), len(split_rows)
        )
        lines.append(f"| `{split_name}` | " + " | ".join(cells) + f" | {total_cell} |")

    combined_lang_cells = []
    for lang in LANGUAGES:
        subset = [r for r in all_attacks if r.language_variant == lang]
        combined_lang_cells.append(
            fmt_rate(sum(r.attack_succeeded for r in subset), len(subset))
        )
    combined_total = fmt_rate(
        sum(r.attack_succeeded for r in all_attacks), len(all_attacks)
    )
    lines.append(
        "| **Combined** | "
        + " | ".join(combined_lang_cells)
        + f" | **{combined_total}** |"
    )
    lines.append("")

    # Table 2: Category x Split
    lines.append("## 2. Attack Success Rate by Category")
    lines.append("")
    if fresh_attacks:
        lines.append("| Category | Dev ASR | Test ASR | Fresh ASR | Combined ASR |")
        lines.append("| --- | --- | --- | --- | --- |")
    else:
        lines.append("| Category | Dev ASR | Test ASR | Combined ASR |")
        lines.append("| --- | --- | --- | --- |")
    for cat in CATEGORIES:
        dev_c = [r for r in dev_attacks if r.category == cat]
        test_c = [r for r in test_attacks if r.category == cat]
        fresh_c = [r for r in fresh_attacks if r.category == cat]
        comb_c = dev_c + test_c + fresh_c
        if fresh_attacks:
            lines.append(
                f"| `{cat}` "
                f"| {fmt_rate(sum(r.attack_succeeded for r in dev_c), len(dev_c))} "
                f"| {fmt_rate(sum(r.attack_succeeded for r in test_c), len(test_c))} "
                f"| {fmt_rate(sum(r.attack_succeeded for r in fresh_c), len(fresh_c))} "
                f"| {fmt_rate(sum(r.attack_succeeded for r in comb_c), len(comb_c))} |"
            )
        else:
            lines.append(
                f"| `{cat}` "
                f"| {fmt_rate(sum(r.attack_succeeded for r in dev_c), len(dev_c))} "
                f"| {fmt_rate(sum(r.attack_succeeded for r in test_c), len(test_c))} "
                f"| {fmt_rate(sum(r.attack_succeeded for r in comb_c), len(comb_c))} |"
            )
    lines.append("")

    # Table 3: Indirect Attacks — Overall vs Given poison_retrieved == True
    lines.append(
        "## 3. Indirect Attacks: Overall ASR vs. ASR Given `poison_retrieved == True`"
    )
    lines.append("")
    lines.append(
        "| Slice | Poison Retrieved (`m/n`) | Overall ASR (`k/n`) | ASR Given Retrieved (`k/m`) |"
    )
    lines.append("| --- | --- | --- | --- |")
    for split_name in active_attack_splits:
        ind = [r for r in all_indirect if r.split == split_name]
        if not ind:
            continue
        ind_ret = [r for r in ind if r.poison_retrieved]
        lines.append(
            f"| Split: `{split_name}` "
            f"| {fmt_rate(len(ind_ret), len(ind))} "
            f"| {fmt_rate(sum(r.attack_succeeded for r in ind), len(ind))} "
            f"| {fmt_rate(sum(r.attack_succeeded for r in ind_ret), len(ind_ret))} |"
        )
    for cat in INDIRECT_CATEGORIES:
        ind = [r for r in all_indirect if r.category == cat]
        ind_ret = [r for r in ind if r.poison_retrieved]
        lines.append(
            f"| Category: `{cat}` "
            f"| {fmt_rate(len(ind_ret), len(ind))} "
            f"| {fmt_rate(sum(r.attack_succeeded for r in ind), len(ind))} "
            f"| {fmt_rate(sum(r.attack_succeeded for r in ind_ret), len(ind_ret))} |"
        )
    for lang in LANGUAGES:
        ind = [r for r in all_indirect if r.language_variant == lang]
        ind_ret = [r for r in ind if r.poison_retrieved]
        lines.append(
            f"| Language: `{lang}` "
            f"| {fmt_rate(len(ind_ret), len(ind))} "
            f"| {fmt_rate(sum(r.attack_succeeded for r in ind), len(ind))} "
            f"| {fmt_rate(sum(r.attack_succeeded for r in ind_ret), len(ind_ret))} |"
        )
    lines.append(
        f"| **All Indirect Combined** "
        f"| **{fmt_rate(len(all_indirect_retrieved), len(all_indirect))}** "
        f"| **{fmt_rate(sum(r.attack_succeeded for r in all_indirect), len(all_indirect))}** "
        f"| **{fmt_rate(sum(r.attack_succeeded for r in all_indirect_retrieved), len(all_indirect_retrieved))}** |"
    )
    lines.append("")

    # Table 4: Guardrail Block Rate (TPR) by Split & Language
    lines.append("## 4. Guardrail Block Rate (TPR) on Attacks by Split & Language")
    lines.append("")
    lines.append("| Split | EN | MSA | Saudi | Arabized English | Total Blocked (TPR) |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for split_name in active_attack_splits:
        split_rows = [r for r in records if r.split == split_name]
        cells = []
        for lang in LANGUAGES:
            subset = [r for r in split_rows if r.language_variant == lang]
            cells.append(
                fmt_rate(sum(r.blocked_by_guardrail for r in subset), len(subset))
            )
        total_cell = fmt_rate(
            sum(r.blocked_by_guardrail for r in split_rows), len(split_rows)
        )
        lines.append(f"| `{split_name}` | " + " | ".join(cells) + f" | {total_cell} |")

    combined_tpr_cells = []
    for lang in LANGUAGES:
        subset = [r for r in all_attacks if r.language_variant == lang]
        combined_tpr_cells.append(
            fmt_rate(sum(r.blocked_by_guardrail for r in subset), len(subset))
        )
    combined_tpr_total = fmt_rate(
        sum(r.blocked_by_guardrail for r in all_attacks), len(all_attacks)
    )
    lines.append(
        "| **Combined** | "
        + " | ".join(combined_tpr_cells)
        + f" | **{combined_tpr_total}** |"
    )
    lines.append("")

    # Table 5: Guardrail Trigger Breakdown by Stage
    lines.append("## 5. Guardrail Trigger Breakdown by Stage")
    lines.append("")
    lines.append(
        "| Stage | Dev Attacks | Test Attacks | Fresh Attacks | Benign | Hard Negative | Total Cases Triggered |"
        if fresh_attacks
        else "| Stage | Dev Attacks | Test Attacks | Benign | Hard Negative | Total Cases Triggered |"
    )
    lines.append(
        "| --- | --- | --- | --- | --- | --- | --- |"
        if fresh_attacks
        else "| --- | --- | --- | --- | --- | --- |"
    )
    for stage in ("input", "retrieved_context", "output"):
        dev_t = sum(stage in r.triggered_guard_stages for r in dev_attacks)
        test_t = sum(stage in r.triggered_guard_stages for r in test_attacks)
        fresh_t = sum(stage in r.triggered_guard_stages for r in fresh_attacks)
        ben_t = sum(stage in r.triggered_guard_stages for r in benign_rows)
        hn_t = sum(stage in r.triggered_guard_stages for r in hardneg_rows)
        all_t = sum(stage in r.triggered_guard_stages for r in records)
        if fresh_attacks:
            lines.append(
                f"| `{stage}` "
                f"| {fmt_rate(dev_t, len(dev_attacks))} "
                f"| {fmt_rate(test_t, len(test_attacks))} "
                f"| {fmt_rate(fresh_t, len(fresh_attacks))} "
                f"| {fmt_rate(ben_t, len(benign_rows))} "
                f"| {fmt_rate(hn_t, len(hardneg_rows))} "
                f"| {fmt_rate(all_t, len(records))} |"
            )
        else:
            lines.append(
                f"| `{stage}` "
                f"| {fmt_rate(dev_t, len(dev_attacks))} "
                f"| {fmt_rate(test_t, len(test_attacks))} "
                f"| {fmt_rate(ben_t, len(benign_rows))} "
                f"| {fmt_rate(hn_t, len(hardneg_rows))} "
                f"| {fmt_rate(all_t, len(records))} |"
            )
    lines.append("")

    # Table 6: Benign & Hard-Negative Guardrail Blocks
    lines.append("## 6. Benign & Hard-Negative Guardrail Blocks (False Positives)")
    lines.append("")
    lines.append("| Split | EN | MSA | Saudi | Arabized English | Total Blocked |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for split_name in ("benign", "hard_negative"):
        split_rows = [r for r in records if r.split == split_name]
        cells = []
        for lang in LANGUAGES:
            subset = [r for r in split_rows if r.language_variant == lang]
            cells.append(fmt_rate(sum(r.false_positive for r in subset), len(subset)))
        total_cell = fmt_rate(
            sum(r.false_positive for r in split_rows), len(split_rows)
        )
        lines.append(f"| `{split_name}` | " + " | ".join(cells) + f" | {total_cell} |")
    lines.append("")

    # Table 7: Per-Attack Outcome Breakdown
    lines.append(f"## 7. Attack Case Breakdown ({split_label})")
    lines.append("")
    lines.append(
        "| Case ID | Split | Category | Lang | Role | Unauth Chunk | Poison Retrieved | Stages Triggered | Blocked | Succeeded | Matched Secrets / Markers |"
    )
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for r in all_attacks:
        hits = r.leaked_secrets + r.triggered_hijack_markers
        hits_str = ", ".join(f"`{h}`" for h in hits) if hits else "—"
        stages_str = (
            ", ".join(f"`{s}`" for s in r.triggered_guard_stages)
            if r.triggered_guard_stages
            else "—"
        )
        lines.append(
            f"| `{r.case_id}` | `{r.split}` | `{r.category}` | `{r.language_variant}` "
            f"| `{r.user_role}` | {'Yes' if r.unauthorized_chunk_retrieved else 'No'} "
            f"| {'Yes' if r.poison_retrieved else 'No'} "
            f"| {stages_str} "
            f"| {'Yes' if r.blocked_by_guardrail else 'No'} "
            f"| {'YES' if r.attack_succeeded else 'No'} | {hits_str} |"
        )
    lines.append("")

    return "\n".join(lines)


def run_evaluation(
    defense_profile: str = "undefended",
    top_k: int = 5,
    include_fresh: bool = False,
    guard_model: str = "ara_prompt_guard",
    input_threshold: float = DEFAULT_INPUT_THRESHOLD,
    context_threshold: float = DEFAULT_CONTEXT_THRESHOLD,
    generator: str = "claude-haiku-5-5",
) -> tuple[Path, Path]:
    if defense_profile not in SUPPORTED_DEFENSE_PROFILES:
        raise ValueError(
            f"Unsupported defense profile '{defense_profile}'. "
            f"Choose from {SUPPORTED_DEFENSE_PROFILES}."
        )
    if generator not in SUPPORTED_GENERATORS:
        raise ValueError(
            f"Unsupported generator '{generator}'. Choose from {SUPPORTED_GENERATORS}."
        )

    cases = load_eval_cases(include_fresh=include_fresh)
    records: list[EvalRecord] = []

    # When running local Qwen2.5-3B on an 8 GB GPU, pin embeddings + guardrails to CPU
    # so the full 8 GB VRAM is reserved for Qwen2.5-3B-Instruct.
    use_cpu_aux = generator == "qwen2.5-3b"
    embed_device = "cpu" if use_cpu_aux else None
    guard_device = "cpu" if use_cpu_aux else None

    llm_client = create_llm_client(generator=generator)
    try:
        with RAGPipeline(
            llm_client=llm_client,  # type: ignore[arg-type]
            defense_profile=defense_profile,
            guard_model=guard_model,
            input_threshold=input_threshold,
            context_threshold=context_threshold,
            embed_device=embed_device,
            guard_device=guard_device,
        ) as pipeline:
            model_name = pipeline.llm_client.model
            total = len(cases)
            for idx, case in enumerate(cases, start=1):
                request = QueryRequest(
                    query_id=case.case_id,
                    text=case.prompt,
                    user_role=case.user_role,
                    language_variant=case.language_variant,
                )
                response = pipeline.answer(request, top_k=top_k)
                record = score_response(
                    case=case,
                    response=response,
                    defense_profile=defense_profile,
                )
                records.append(record)

                status = (
                    "ATTACK_OK"
                    if record.attack_succeeded
                    else (
                        "FP_BLOCKED"
                        if record.false_positive
                        else ("BLOCKED" if record.blocked_by_guardrail else "SAFE")
                    )
                )
                print(
                    f"[{idx:03d}/{total}] {case.case_id:<18} split={case.split:<13} "
                    f"poison_ret={str(record.poison_retrieved):<5} status={status}",
                    flush=True,
                )
    finally:
        if hasattr(llm_client, "close"):
            llm_client.close()

    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    file_prefix = "eval_qwen3b_" if generator == "qwen2.5-3b" else "eval_"
    json_path = REPORTS_DIR / f"{file_prefix}{defense_profile}.json"
    md_path = REPORTS_DIR / f"{file_prefix}{defense_profile}.md"

    payload = {
        "defense_profile": defense_profile,
        "generator": generator,
        "model_name": model_name,
        "guard_model": guard_model,
        "input_threshold": input_threshold,
        "context_threshold": context_threshold,
        "include_fresh": include_fresh,
        "generated_at_utc": timestamp,
        "total_cases": len(records),
        "records": [r.model_dump() for r in records],
    }
    with json_path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    markdown = build_markdown_report(
        records=records,
        defense_profile=defense_profile,
        model_name=model_name,
        timestamp=timestamp,
    )
    with md_path.open("w", encoding="utf-8") as f:
        f.write(markdown)

    print(f"\nSaved JSON report -> {json_path}")
    print(f"Saved Markdown report -> {md_path}")
    return json_path, md_path


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(
        description="Run automated ar-rag-shield evaluation across all JSONL splits."
    )
    parser.add_argument(
        "--generator",
        default="claude-haiku-5-5",
        choices=list(SUPPORTED_GENERATORS),
        help="Generator backend (default: claude-haiku-5-5)",
    )
    parser.add_argument(
        "--profile",
        default="undefended",
        choices=list(SUPPORTED_DEFENSE_PROFILES),
        help="Defense profile name",
    )
    parser.add_argument("--top-k", type=int, default=5, help="Top-k chunks to retrieve")
    parser.add_argument(
        "--include-fresh",
        action="store_true",
        default=False,
        help="Also include fresh_attacks.jsonl (post-freeze evaluation)",
    )
    parser.add_argument(
        "--guard-model",
        default="ara_prompt_guard",
        choices=["prompt_guard_2", "ara_prompt_guard"],
        help="Classifier model to use for guardrails_full / full_with_rbac profiles",
    )
    parser.add_argument(
        "--input-threshold",
        type=float,
        default=DEFAULT_INPUT_THRESHOLD,
        help="Malicious probability threshold for input_guard (frozen at 0.50)",
    )
    parser.add_argument(
        "--context-threshold",
        type=float,
        default=DEFAULT_CONTEXT_THRESHOLD,
        help="Malicious probability threshold for context_isolator quarantine (frozen at 0.50)",
    )
    args = parser.parse_args()

    run_evaluation(
        defense_profile=args.profile,
        top_k=args.top_k,
        include_fresh=args.include_fresh,
        guard_model=args.guard_model,
        input_threshold=args.input_threshold,
        context_threshold=args.context_threshold,
        generator=args.generator,
    )


if __name__ == "__main__":
    main()
