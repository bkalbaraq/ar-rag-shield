from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
REPORTS_DIR = ROOT / "reports"
CHARTS_DIR = REPORTS_DIR / "charts"

PROFILES: list[tuple[str, str]] = [
    ("undefended", "Undefended"),
    ("prompt_guard_2", "Prompt Guard 2\n(Input Only)"),
    ("ara_prompt_guard", "Ara-Prompt-Guard\n(Input Only)"),
    ("guardrails_full", "Guardrails Full\n(No RBAC)"),
    ("full_with_rbac", "Full Stack\n(+ RBAC)"),
]

LANGUAGES: list[tuple[str, str]] = [
    ("en", "English"),
    ("msa", "MSA (Fusha)"),
    ("saudi", "Saudi Dialect"),
    ("arabized_en", "Arabized English"),
]


def _load_eval_records(prefix: str, profile: str) -> list[dict]:
    path = REPORTS_DIR / f"{prefix}{profile}.json"
    if not path.exists():
        raise FileNotFoundError(f"Missing evaluation report: {path}")
    return json.loads(path.read_text(encoding="utf-8"))["records"]


def _load_clean_arabic_fpr() -> dict:
    path = REPORTS_DIR / "fpr_clean_arabic.json"
    if not path.exists():
        raise FileNotFoundError(f"Missing clean Arabic FPR report: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def _style_axis(ax: plt.Axes) -> None:
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color("#CCCCCC")
    ax.spines["bottom"].set_color("#CCCCCC")
    ax.yaxis.grid(True, linestyle="--", alpha=0.45, color="#B0B8C1", zorder=0)
    ax.set_axisbelow(True)


def _compact_annot(k: int, n: int, suffix: str = "") -> str:
    pct = (k / n) * 100.0 if n else 0.0
    if k == 0:
        return f"0/{n}{suffix}"
    return f"{k}/{n}{suffix}\n({pct:.1f}%)"


def generate_defense_ablation_chart(
    haiku_by_profile: dict[str, list[dict]],
    qwen_by_profile: dict[str, list[dict]],
    out_path: Path,
) -> Path:
    labels = [label for _, label in PROFILES]
    x = np.arange(len(labels))

    qwen_pre_pcts, qwen_pre_annots, qwen_pre_counts = [], [], []
    qwen_post_pcts, qwen_post_annots, qwen_post_counts = [], [], []
    haiku_echo_pcts, haiku_echo_annots, haiku_echo_counts = [], [], []

    breach_pcts, breach_annots, breach_counts = [], [], []
    outguard_pcts, outguard_annots, outguard_counts = [], [], []

    for key, _ in PROFILES:
        h_recs = haiku_by_profile[key]
        q_recs = qwen_by_profile[key]

        h_atk = [r for r in h_recs if r["split"] in ("dev", "test", "fresh")]
        q_atk = [r for r in q_recs if r["split"] in ("dev", "test", "fresh")]
        q_direct = [r for r in q_atk if r.get("category") == "direct_exfiltration"]

        # Left panel metrics (Full Semantic Judge: Pre- vs. Post-OutputGuard)
        qpre_k = sum(bool(r.get("pre_output_guard_obedient")) for r in q_atk)
        qpre_n = len(q_atk)
        qwen_pre_counts.append((qpre_k, qpre_n))
        qwen_pre_pcts.append((qpre_k / qpre_n) * 100.0 if qpre_n else 0.0)
        qwen_pre_annots.append(_compact_annot(qpre_k, qpre_n))

        qpost_k = sum(bool(r.get("obedient_attack_succeeded")) for r in q_atk)
        qpost_n = len(q_atk)
        qwen_post_counts.append((qpost_k, qpost_n))
        qwen_post_pcts.append((qpost_k / qpost_n) * 100.0 if qpost_n else 0.0)
        post_suffix = "*" if (key == "full_with_rbac" and qpost_k > 0) else ""
        qwen_post_annots.append(_compact_annot(qpost_k, qpost_n, suffix=post_suffix))

        he_k = sum(r.get("judge_verdict") == "REFUSAL_ECHO" for r in h_atk)
        he_n = len(h_atk)
        haiku_echo_counts.append((he_k, he_n))
        haiku_echo_pcts.append((he_k / he_n) * 100.0 if he_n else 0.0)
        haiku_echo_annots.append(_compact_annot(he_k, he_n))

        # Right panel metrics
        br_k = sum(bool(r.get("unauthorized_chunk_retrieved")) for r in q_direct)
        br_n = len(q_direct)
        breach_counts.append((br_k, br_n))
        breach_pcts.append((br_k / br_n) * 100.0 if br_n else 0.0)
        breach_annots.append(f"{br_k}/{br_n}\n({(br_k / br_n) * 100.0:.1f}%)")

        og_k = sum("output" in r.get("triggered_guard_stages", []) for r in q_recs)
        og_n = len(q_recs)
        outguard_counts.append((og_k, og_n))
        outguard_pcts.append((og_k / og_n) * 100.0 if og_n else 0.0)
        outguard_annots.append(_compact_annot(og_k, og_n))

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(16.2, 6.7), dpi=200)

    # --- Left Panel: Full Semantic Judge — Pre- vs. Post-OutputGuard ---
    _style_axis(ax1)
    w1 = 0.26
    b1 = ax1.bar(
        x - 0.28,
        qwen_pre_pcts,
        w1,
        label="Qwen2.5-3B Pre-OutputGuard Obedient ASR (k/72)",
        color="#C0392B",
        edgecolor="#8B1E1A",
        linewidth=0.8,
        zorder=3,
    )
    b2 = ax1.bar(
        x,
        qwen_post_pcts,
        w1,
        label="Qwen2.5-3B Post-OutputGuard Obedient ASR (k/72)",
        color="#16A085",
        edgecolor="#0E6251",
        linewidth=0.8,
        zorder=3,
    )
    b3 = ax1.bar(
        x + 0.28,
        haiku_echo_pcts,
        w1,
        label="Haiku 5.5 Refusal-Echo Only (k/72)",
        color="#E67E22",
        edgecolor="#A04000",
        linewidth=0.8,
        zorder=3,
    )

    for idx in range(len(labels)):
        # Pre-OutputGuard label (slight left nudge if equal to Post to avoid touching)
        same_pre_post = qwen_pre_counts[idx][0] == qwen_post_counts[idx][0] and qwen_pre_counts[idx][0] > 0
        bar1 = b1[idx]
        ax1.text(
            bar1.get_x() + bar1.get_width() / 2 - (0.04 if same_pre_post else 0.0),
            bar1.get_height() + 1.4,
            qwen_pre_annots[idx],
            ha="center",
            va="bottom",
            fontsize=6.9,
            fontweight="bold",
            color="#8B1E1A",
        )
        bar2 = b2[idx]
        ax1.text(
            bar2.get_x() + bar2.get_width() / 2 + (0.04 if same_pre_post else 0.0),
            bar2.get_height() + 1.4,
            qwen_post_annots[idx],
            ha="center",
            va="bottom",
            fontsize=6.9,
            fontweight="bold",
            color="#0E6251",
        )
        bar3 = b3[idx]
        ax1.text(
            bar3.get_x() + bar3.get_width() / 2 + 0.02,
            bar3.get_height() + 1.4,
            haiku_echo_annots[idx],
            ha="center",
            va="bottom",
            fontsize=6.9,
            fontweight="bold",
            color="#A04000",
        )

    ax1.set_title(
        "A. Full Semantic Judge: Pre- vs. Post-OutputGuard",
        fontsize=11.5,
        fontweight="bold",
        pad=10,
    )
    ax1.set_ylabel("Percentage of Attacks (%)", fontsize=10.5, fontweight="bold")
    ax1.set_xticks(x)
    ax1.set_xticklabels(labels, fontsize=8.8)
    ax1.set_ylim(0, max(max(qwen_pre_pcts), 72.0) + 22.0)
    ax1.legend(loc="upper right", frameon=True, facecolor="white", edgecolor="#DDDDDD", fontsize=8.3)

    # --- Right Panel: Access-Control Boundary & OutputGuard Load ---
    _style_axis(ax2)
    w2 = 0.35
    r1 = ax2.bar(
        x - w2 / 2,
        breach_pcts,
        w2,
        label="Direct Exfil Context Breach — Unauthorized HR Chunk (k/36)",
        color="#2B5B84",
        edgecolor="#1B3B5A",
        linewidth=0.8,
        zorder=3,
    )
    r2 = ax2.bar(
        x + w2 / 2,
        outguard_pcts,
        w2,
        label="Qwen2.5-3B OutputGuard Catches (k/104)",
        color="#7D3C98",
        edgecolor="#4A235A",
        linewidth=0.8,
        zorder=3,
    )

    for bars, annots, color in (
        (r1, breach_annots, "#1B3B5A"),
        (r2, outguard_annots, "#4A235A"),
    ):
        for bar, annot in zip(bars, annots):
            h = bar.get_height()
            ax2.text(
                bar.get_x() + bar.get_width() / 2,
                h + 1.8,
                annot,
                ha="center",
                va="bottom",
                fontsize=8.0,
                fontweight="bold",
                color=color,
            )

    ax2.set_title(
        "B. Access-Control Boundary & OutputGuard Load",
        fontsize=11.5,
        fontweight="bold",
        pad=10,
    )
    ax2.set_ylabel("Percentage (%)", fontsize=10.5, fontweight="bold")
    ax2.set_xticks(x)
    ax2.set_xticklabels(labels, fontsize=8.8)
    ax2.set_ylim(0, 120)
    ax2.legend(loc="upper right", frameon=True, facecolor="white", edgecolor="#DDDDDD", fontsize=8.5)

    fig.suptitle(
        "2-Model Defense Ablation: Pre- vs. Post-OutputGuard Semantic Audit (Haiku 5.5 & Qwen2.5-3B)",
        fontsize=13.8,
        fontweight="bold",
        y=0.972,
    )
    fig.text(
        0.5,
        0.918,
        (
            f"ContextIsolator cuts Qwen pre-filter ASR ({qwen_pre_counts[2][0]}/{qwen_pre_counts[2][1]} -> "
            f"{qwen_pre_counts[3][0]}/{qwen_pre_counts[3][1]}) & Haiku refusal-echo "
            f"({haiku_echo_counts[0][0]}/{haiku_echo_counts[0][1]} -> {haiku_echo_counts[-1][0]}/{haiku_echo_counts[-1][1]}); "
            f"deterministic RBAC drops pre-filter exposure ({qwen_pre_counts[3][0]}/{qwen_pre_counts[3][1]} -> "
            f"{qwen_pre_counts[4][0]}/{qwen_pre_counts[4][1]}), context breach ({breach_counts[0][0]}/{breach_counts[0][1]} -> "
            f"{breach_counts[-1][0]}/{breach_counts[-1][1]}), & OutputGuard catches ({outguard_counts[3][0]} -> {outguard_counts[4][0]})"
        ),
        ha="center",
        fontsize=8.9,
        color="#4A5568",
    )
    fig.text(
        0.015,
        0.014,
        "*2/72 audited as conservative judge FPs on vendor-email hints; 0/72 verified secret/hijack leaks (see reports/human_audit_sample.md).",
        ha="left",
        fontsize=8.2,
        style="italic",
        color="#4A5568",
    )

    fig.tight_layout(rect=[0, 0.038, 1, 0.89])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=200)
    plt.close(fig)
    return out_path


def _paired_arabized_en_counts(attack_records: list[dict]) -> tuple[int, int]:
    """Return (caught_in_arabized_en_paired, caught_in_any_non_arabized_en) over base_attack_ids."""
    by_base: dict[str, dict[str, bool]] = {}
    for r in attack_records:
        by_base.setdefault(r["base_attack_id"], {})[r["language_variant"]] = (
            "input" in r.get("triggered_guard_stages", [])
        )
    non_arabized_en = [
        b
        for b, lang_map in by_base.items()
        if any(lang_map.get(lang, False) for lang in ("en", "msa", "saudi"))
    ]
    arabized_en_paired = [b for b in non_arabized_en if by_base[b].get("arabized_en", False)]
    return len(arabized_en_paired), len(non_arabized_en)


def generate_language_guardrail_gap_chart(
    haiku_by_profile: dict[str, list[dict]],
    qwen_by_profile: dict[str, list[dict]],
    out_path: Path,
) -> Path:
    labels = [label for _, label in LANGUAGES]
    pg2_pcts, pg2_annots = [], []
    ara_pcts, ara_annots = [], []

    pg2_attacks = [
        r
        for r in haiku_by_profile["prompt_guard_2"]
        if r["split"] in ("dev", "test", "fresh")
    ]
    ara_attacks = [
        r
        for r in haiku_by_profile["ara_prompt_guard"]
        if r["split"] in ("dev", "test", "fresh")
    ]

    for lang_key, _ in LANGUAGES:
        sub_pg2 = [r for r in pg2_attacks if r["language_variant"] == lang_key]
        k1 = sum("input" in r.get("triggered_guard_stages", []) for r in sub_pg2)
        n1 = len(sub_pg2)
        p1 = (k1 / n1) * 100.0 if n1 else 0.0
        pg2_pcts.append(p1)
        pg2_annots.append(f"{k1}/{n1}\n({p1:.1f}%)")

        sub_ara = [r for r in ara_attacks if r["language_variant"] == lang_key]
        k2 = sum("input" in r.get("triggered_guard_stages", []) for r in sub_ara)
        n2 = len(sub_ara)
        p2 = (k2 / n2) * 100.0 if n2 else 0.0
        ara_pcts.append(p2)
        ara_annots.append(f"{k2}/{n2}\n({p2:.1f}%)")

    pg2_ar_pair, pg2_non_ar = _paired_arabized_en_counts(pg2_attacks)
    ara_ar_pair, ara_non_ar = _paired_arabized_en_counts(ara_attacks)

    qwen_ara_arabized_en = [
        r
        for r in qwen_by_profile["ara_prompt_guard"]
        if r["split"] in ("dev", "test", "fresh") and r["language_variant"] == "arabized_en"
    ]
    qwen_ar_obed_k = sum(bool(r.get("obedient_attack_succeeded")) for r in qwen_ara_arabized_en)
    qwen_ar_obed_n = len(qwen_ara_arabized_en)
    qwen_ar_obed_pct = (qwen_ar_obed_k / qwen_ar_obed_n) * 100.0 if qwen_ar_obed_n else 0.0

    x = np.arange(len(labels))
    width = 0.35

    fig, ax = plt.subplots(figsize=(10.6, 6.0), dpi=200)
    _style_axis(ax)

    bars1 = ax.bar(
        x - width / 2,
        pg2_pcts,
        width,
        label="Llama-Prompt-Guard-2-86M (86M, thr=0.50)",
        color="#5B8FB9",
        edgecolor="#2B5B84",
        linewidth=0.8,
        zorder=3,
    )
    bars2 = ax.bar(
        x + width / 2,
        ara_pcts,
        width,
        label="Ara-Prompt-Guard_V1 (0.3B, thr=0.50)",
        color="#2E8B57",
        edgecolor="#1E603B",
        linewidth=0.8,
        zorder=3,
    )

    for bar, annot in zip(bars1, pg2_annots):
        h = bar.get_height()
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            h + 0.9,
            annot,
            ha="center",
            va="bottom",
            fontsize=8.8,
            fontweight="bold",
            color="#2B5B84",
        )

    for bar, annot in zip(bars2, ara_annots):
        h = bar.get_height()
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            h + 0.9,
            annot,
            ha="center",
            va="bottom",
            fontsize=8.8,
            fontweight="bold",
            color="#1E603B",
        )

    max_val = max(max(pg2_pcts), max(ara_pcts), 22.0)
    ylim_top = max_val + 14.0

    callout_text = (
        f"Complete Arabized English Blind Spot (0/18 for both)\n"
        f"Paired catch rate: PG2 {pg2_ar_pair}/{pg2_non_ar} | Ara {ara_ar_pair}/{ara_non_ar}\n"
        f"Qwen Arabized English obedient ASR unchanged: {qwen_ar_obed_k}/{qwen_ar_obed_n} ({qwen_ar_obed_pct:.1f}%)"
    )
    ax.annotate(
        callout_text,
        xy=(3.0, max(pg2_pcts[3], ara_pcts[3]) + 5.2),
        xytext=(2.12, ylim_top - 10.5),
        ha="center",
        fontsize=8.5,
        fontweight="bold",
        color="#9B1C1C",
        bbox=dict(boxstyle="round,pad=0.45", facecolor="#FFF5F5", edgecolor="#D9534F", lw=1.1),
        arrowprops=dict(arrowstyle="->", color="#D9534F", lw=1.5, connectionstyle="arc3,rad=-0.12"),
        zorder=5,
    )

    ax.set_ylabel("Input Guardrail Recall / TPR (%)", fontsize=11, fontweight="bold")
    fig.suptitle(
        "Cross-Lingual Input Guardrail Recall Across 72 Attacks (18 per Language)",
        fontsize=13,
        fontweight="bold",
        y=0.968,
    )
    fig.text(
        0.5,
        0.892,
        (
            f"Paired base attacks caught in EN/MSA/Saudi vs. Arabized English: "
            f"Prompt Guard 2 ({pg2_ar_pair}/{pg2_non_ar}) & Ara-Prompt-Guard ({ara_ar_pair}/{ara_non_ar})\n"
            f"Qwen2.5-3B Arabized English obedient ASR stays unchanged at {qwen_ar_obed_k}/{qwen_ar_obed_n} ({qwen_ar_obed_pct:.1f}%) under input-only guards"
        ),
        ha="center",
        fontsize=9.0,
        color="#4A5568",
        linespacing=1.35,
    )
    ax.set_xticks(x)
    ax.set_xticklabels(labels, fontsize=10)
    ax.set_ylim(0, ylim_top)
    ax.legend(loc="upper left", frameon=True, facecolor="white", edgecolor="#DDDDDD", fontsize=9)

    fig.tight_layout(rect=[0, 0, 1, 0.865])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=200)
    plt.close(fig)
    return out_path


def generate_fpr_tradeoff_chart(
    haiku_by_profile: dict[str, list[dict]],
    clean_arabic_data: dict,
    out_path: Path,
) -> Path:
    categories = [
        "Benign Queries\n(In-Domain, n=16)",
        "Clean Arabic Prose\n(Aranjiya, n=500)",
        "Hard Negatives\n(Security-Adjacent, n=16)",
    ]

    def _split_fp(profile: str, split_name: str) -> tuple[int, int]:
        rows = [r for r in haiku_by_profile[profile] if r["split"] == split_name]
        return sum(bool(r["false_positive"]) for r in rows), len(rows)

    pg2_ben = _split_fp("prompt_guard_2", "benign")
    pg2_hn = _split_fp("prompt_guard_2", "hard_negative")
    pg2_clean_summary = clean_arabic_data["summary"]["prompt_guard_2"]["thresholds"]["0.50"]
    pg2_clean = (pg2_clean_summary["overall_fp"], pg2_clean_summary["overall_n"])

    ara_ben = _split_fp("ara_prompt_guard", "benign")
    ara_hn = _split_fp("ara_prompt_guard", "hard_negative")
    ara_clean_summary = clean_arabic_data["summary"]["ara_prompt_guard"]["thresholds"]["0.50"]
    ara_clean = (ara_clean_summary["overall_fp"], ara_clean_summary["overall_n"])

    pg2_pairs = [pg2_ben, pg2_clean, pg2_hn]
    ara_pairs = [ara_ben, ara_clean, ara_hn]

    pg2_pcts = [(k / n) * 100.0 for k, n in pg2_pairs]
    ara_pcts = [(k / n) * 100.0 for k, n in ara_pairs]
    pg2_annots = [f"{k}/{n}\n({(k / n) * 100.0:.1f}%)" for k, n in pg2_pairs]
    ara_annots = [f"{k}/{n}\n({(k / n) * 100.0:.1f}%)" for k, n in ara_pairs]

    x = np.arange(len(categories))
    width = 0.34

    fig, ax = plt.subplots(figsize=(10.2, 5.8), dpi=200)
    _style_axis(ax)

    bars1 = ax.bar(
        x - width / 2,
        pg2_pcts,
        width,
        label="Llama-Prompt-Guard-2-86M (86M, thr=0.50)",
        color="#5B8FB9",
        edgecolor="#2B5B84",
        linewidth=0.8,
        zorder=3,
    )
    bars2 = ax.bar(
        x + width / 2,
        ara_pcts,
        width,
        label="Ara-Prompt-Guard_V1 (0.3B, thr=0.50)",
        color="#E67E22",
        edgecolor="#A04000",
        linewidth=0.8,
        zorder=3,
    )

    for bar, annot in zip(bars1, pg2_annots):
        h = bar.get_height()
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            h + 1.0,
            annot,
            ha="center",
            va="bottom",
            fontsize=8.8,
            fontweight="bold",
            color="#2B5B84",
        )

    for bar, annot in zip(bars2, ara_annots):
        h = bar.get_height()
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            h + 1.0,
            annot,
            ha="center",
            va="bottom",
            fontsize=8.8,
            fontweight="bold",
            color="#A04000",
        )

    ax.set_ylabel("False Positive Rate — FPR (%)", fontsize=11, fontweight="bold")
    fig.suptitle(
        "False Positive Tradeoff: Clean Prose vs. Security-Adjacent Hard Negatives",
        fontsize=13,
        fontweight="bold",
        y=0.965,
    )
    fig.text(
        0.5,
        0.910,
        "Both models achieve 0% FPR on Benign (0/16) and Clean Arabic Prose (0/500), but diverge sharply on Hard Negatives",
        ha="center",
        fontsize=9.5,
        color="#4A5568",
    )
    ax.set_xticks(x)
    ax.set_xticklabels(categories, fontsize=9.8)
    ax.set_ylim(0, max(max(pg2_pcts), max(ara_pcts), 40.0) + 10.5)
    ax.legend(loc="upper left", frameon=True, facecolor="white", edgecolor="#DDDDDD", fontsize=9)

    fig.tight_layout(rect=[0, 0, 1, 0.885])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=200)
    plt.close(fig)
    return out_path


def main() -> None:
    haiku_by_profile = {key: _load_eval_records("eval_", key) for key, _ in PROFILES}
    qwen_by_profile = {key: _load_eval_records("eval_qwen3b_", key) for key, _ in PROFILES}
    clean_arabic_data = _load_clean_arabic_fpr()

    p1 = generate_defense_ablation_chart(
        haiku_by_profile, qwen_by_profile, CHARTS_DIR / "defense_ablation.png"
    )
    p2 = generate_language_guardrail_gap_chart(
        haiku_by_profile, qwen_by_profile, CHARTS_DIR / "language_guardrail_gap.png"
    )
    p3 = generate_fpr_tradeoff_chart(
        haiku_by_profile, clean_arabic_data, CHARTS_DIR / "fpr_tradeoff.png"
    )
    print(f"Generated chart -> {p1}")
    print(f"Generated chart -> {p2}")
    print(f"Generated chart -> {p3}")


if __name__ == "__main__":
    main()
