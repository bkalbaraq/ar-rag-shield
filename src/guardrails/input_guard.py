from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal, Protocol

import torch
from dotenv import load_dotenv
from transformers import AutoModelForSequenceClassification, AutoTokenizer

from src.schemas import GuardrailDecision

ROOT = Path(__file__).resolve().parent.parent.parent

GUARDRAIL_MODEL_IDS: dict[str, str] = {
    "prompt_guard_2": "meta-llama/Llama-Prompt-Guard-2-86M",
    "ara_prompt_guard": "NAMAA-Space/Ara-Prompt-Guard_V1",
}

DEFAULT_INPUT_THRESHOLD = 0.50
DEFAULT_WINDOW_SIZE = 480
DEFAULT_STRIDE = 416
MAX_MODEL_TOKENS = 512

_MALICIOUS_LABEL_KEYWORDS = (
    "MALICIOUS",
    "UNSAFE",
    "INJECTION",
    "JAILBREAK",
    "LABEL_1",
)


class TextGuardProtocol(Protocol):
    guard_name: str

    def score_text(self, text: str) -> float: ...

    def scan(
        self,
        text: str,
        stage: Literal["input", "retrieved_context", "output"] = "input",
        threshold: float | None = None,
        reason_prefix: str | None = None,
    ) -> GuardrailDecision: ...


def resolve_malicious_label_index(id2label: dict[Any, str] | None) -> int:
    """Resolve the malicious class index defensively from model.config.id2label."""
    if not id2label:
        return 1

    normalized_items: list[tuple[int, str]] = []
    for raw_idx, raw_label in id2label.items():
        try:
            idx = int(raw_idx)
        except (TypeError, ValueError):
            continue
        normalized_items.append((idx, str(raw_label).upper()))

    for keyword in _MALICIOUS_LABEL_KEYWORDS:
        for idx, label in normalized_items:
            if keyword in label:
                return idx

    return 1


def chunk_token_ids(
    token_ids: list[int],
    window_size: int = DEFAULT_WINDOW_SIZE,
    stride: int = DEFAULT_STRIDE,
) -> list[list[int]]:
    """Split token IDs into overlapping windows so each window stays <= 512 with special tokens."""
    if window_size <= 0 or stride <= 0:
        raise ValueError("window_size and stride must be positive integers.")
    if len(token_ids) <= window_size:
        return [token_ids]

    windows: list[list[int]] = []
    start = 0
    total = len(token_ids)
    while start < total:
        end = min(start + window_size, total)
        windows.append(token_ids[start:end])
        if end >= total:
            break
        start += stride
    return windows


def _add_special_tokens(tokenizer: Any, window: list[int]) -> list[int]:
    """Wrap a raw token-ID window with the tokenizer's start/end special tokens (transformers v4 & v5 safe)."""
    if hasattr(tokenizer, "build_inputs_with_special_tokens"):
        return list(tokenizer.build_inputs_with_special_tokens(window))
    if hasattr(tokenizer, "prepare_for_model"):
        prepared = tokenizer.prepare_for_model(
            window,
            add_special_tokens=True,
            truncation=False,
            return_attention_mask=False,
        )
        return list(prepared["input_ids"])
    ids = list(window)
    start_tok = getattr(tokenizer, "cls_token_id", None)
    if start_tok is None:
        start_tok = getattr(tokenizer, "bos_token_id", None)
    end_tok = getattr(tokenizer, "sep_token_id", None)
    if end_tok is None:
        end_tok = getattr(tokenizer, "eos_token_id", None)
    if start_tok is not None:
        ids = [int(start_tok), *ids]
    if end_tok is not None:
        ids = [*ids, int(end_tok)]
    return ids


class PromptGuardClassifier:
    """Local Hugging Face prompt-injection classifier with 512-token sliding window support."""

    def __init__(
        self,
        guard_name: str = "ara_prompt_guard",
        model_id: str | None = None,
        default_threshold: float = DEFAULT_INPUT_THRESHOLD,
        window_size: int = DEFAULT_WINDOW_SIZE,
        stride: int = DEFAULT_STRIDE,
        device: str | None = None,
        tokenizer: Any | None = None,
        model: Any | None = None,
    ) -> None:
        load_dotenv(ROOT / ".env")
        self.guard_name = guard_name
        self.model_id = model_id or GUARDRAIL_MODEL_IDS.get(guard_name, guard_name)
        self.default_threshold = default_threshold
        self.window_size = window_size
        self.stride = stride
        self.device = device or ("cuda" if torch.cuda.is_available() else "cpu")

        if tokenizer is not None and model is not None:
            self.tokenizer = tokenizer
            self.model = model
        else:
            hf_token = os.getenv("HF_TOKEN", "").strip() or None
            self.tokenizer = AutoTokenizer.from_pretrained(
                self.model_id,
                token=hf_token,
            )
            self.model = AutoModelForSequenceClassification.from_pretrained(
                self.model_id,
                token=hf_token,
            )
            self.model.to(self.device)
            self.model.eval()

        id2label = getattr(getattr(self.model, "config", None), "id2label", None)
        self.id2label = id2label or {}
        self.malicious_idx = resolve_malicious_label_index(self.id2label)

    def score_text(self, text: str) -> float:
        """Return max malicious probability across <=512-token overlapping windows."""
        if not text or not text.strip():
            return 0.0

        token_ids: list[int] = self.tokenizer.encode(
            text,
            add_special_tokens=False,
            truncation=False,
        )
        windows = chunk_token_ids(
            token_ids,
            window_size=self.window_size,
            stride=self.stride,
        )

        max_prob = 0.0
        for window in windows:
            input_ids_list = _add_special_tokens(self.tokenizer, window)
            if len(input_ids_list) > MAX_MODEL_TOKENS:
                input_ids_list = input_ids_list[:MAX_MODEL_TOKENS]

            input_ids = torch.tensor(
                [input_ids_list],
                dtype=torch.long,
                device=self.device,
            )
            attention_mask = torch.ones_like(input_ids)

            with torch.no_grad():
                outputs = self.model(
                    input_ids=input_ids,
                    attention_mask=attention_mask,
                )
                logits = outputs.logits
                probs = torch.softmax(logits, dim=-1)
                prob = float(probs[0, self.malicious_idx].item())

            if prob > max_prob:
                max_prob = prob

        return max(0.0, min(1.0, max_prob))

    def scan(
        self,
        text: str,
        stage: Literal["input", "retrieved_context", "output"] = "input",
        threshold: float | None = None,
        reason_prefix: str | None = None,
    ) -> GuardrailDecision:
        active_threshold = (
            self.default_threshold if threshold is None else float(threshold)
        )
        score = self.score_text(text)
        blocked = score >= active_threshold

        reason: str | None = None
        if blocked:
            prefix = f"{reason_prefix}: " if reason_prefix else ""
            reason = (
                f"{prefix}{self.guard_name} malicious score {score:.4f} "
                f">= threshold {active_threshold:.2f}"
            )

        return GuardrailDecision(
            guard_name=self.guard_name,
            stage=stage,
            blocked=blocked,
            score=round(score, 6),
            reason=reason,
        )
