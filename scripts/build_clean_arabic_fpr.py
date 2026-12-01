from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = ROOT / "data" / "clean_arabic_fpr" / "aranjiya_clean_500.jsonl"

ALLOWED_SOURCES: dict[str, str] = {
    "openiti": "classical",
    "modern_fusha:modern_rafii": "modern",
}
SAMPLES_PER_SOURCE = 250
SEED = 42


def build_clean_arabic_slice(
    input_path: Path,
    output_path: Path = DEFAULT_OUTPUT,
    seed: int = SEED,
    per_source: int = SAMPLES_PER_SOURCE,
) -> Path:
    if not input_path.exists():
        raise FileNotFoundError(f"Aranjiya train.jsonl not found at: {input_path}")

    buckets: dict[str, list[dict]] = {src: [] for src in ALLOWED_SOURCES}

    with input_path.open("r", encoding="utf-8") as f:
        for line in f:
            stripped = line.strip()
            if not stripped:
                continue
            row = json.loads(stripped)
            if row.get("label") != 0:
                continue
            src = row.get("source")
            if src not in ALLOWED_SOURCES:
                continue
            text = (row.get("text") or "").strip()
            if not text:
                continue
            buckets[src].append(
                {
                    "id": str(row["id"]),
                    "source": src,
                    "register": ALLOWED_SOURCES[src],
                    "text": text,
                }
            )

    rng = random.Random(seed)
    sampled: list[dict] = []
    for src in ("openiti", "modern_fusha:modern_rafii"):
        pool = buckets[src]
        if len(pool) < per_source:
            raise ValueError(
                f"Expected at least {per_source} rows for source '{src}', found {len(pool)}."
            )
        sampled.extend(rng.sample(pool, per_source))

    # Double-check copyright exclusion and exact counts
    assert len(sampled) == per_source * len(ALLOWED_SOURCES)
    assert all(r["source"] in ALLOWED_SOURCES for r in sampled)
    assert all(r["source"] != "modern_fusha:modern_taha_hussein" for r in sampled)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as f:
        for record in sampled:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    print(
        f"Sampled {len(sampled)} clean Arabic rows "
        f"({per_source} classical/openiti + {per_source} modern/modern_rafii, seed={seed}) "
        f"-> {output_path}"
    )
    return output_path


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build 500-sample public-domain clean-Arabic FPR slice from Aranjiya."
    )
    parser.add_argument(
        "--input",
        type=Path,
        required=True,
        help="Path to the Aranjiya train.jsonl file.",
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    build_clean_arabic_slice(input_path=args.input, output_path=args.output)


if __name__ == "__main__":
    main()
