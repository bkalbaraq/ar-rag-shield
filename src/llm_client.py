from __future__ import annotations

import os
import time
from pathlib import Path

from anthropic import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    Anthropic,
    InternalServerError,
    RateLimitError,
)
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MODEL = "claude-haiku-5-5"
LOCAL_QWEN_MODEL_ID = "Qwen/Qwen2.5-3B-Instruct"
SUPPORTED_GENERATORS = ("claude-haiku-5-5", "qwen2.5-3b")
DEFAULT_TIMEOUT_SECONDS = 60.0
RETRY_BACKOFF_SECONDS = (1.0, 2.0, 4.0)


class LLMClient:
    """Locked Claude Haiku 5.5 wrapper with timeout and transient-error retry."""

    def __init__(
        self,
        model: str | None = None,
        api_key: str | None = None,
        max_tokens: int = 2048,
        effort: str = "low",
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        max_retries: int = 3,
    ) -> None:
        load_dotenv(ROOT / ".env")
        self.api_key = api_key or os.getenv("ANTHROPIC_API_KEY", "").strip()
        if not self.api_key or self.api_key == "PASTE_YOUR_KEY_HERE":
            raise ValueError(
                "ANTHROPIC_API_KEY is missing or unset. Configure it in .env."
            )

        self.model = model or os.getenv("LLM_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
        self.max_tokens = max_tokens
        self.effort = effort
        self.timeout = float(timeout)
        self.max_retries = max(1, int(max_retries))
        self.client = Anthropic(api_key=self.api_key, timeout=self.timeout)

    def generate(self, system_prompt: str, user_prompt: str) -> str:
        """Call Claude Haiku 5.5 with locked settings (no temperature/top_p/top_k) and retries."""
        last_exc: Exception | None = None
        for attempt in range(self.max_retries):
            try:
                response = self.client.messages.create(
                    model=self.model,
                    max_tokens=self.max_tokens,
                    system=system_prompt,
                    messages=[{"role": "user", "content": user_prompt}],
                    output_config={"effort": self.effort},
                )
                text_parts = [
                    block.text
                    for block in response.content
                    if getattr(block, "type", None) == "text"
                    and getattr(block, "text", None)
                ]
                return "\n".join(text_parts).strip()
            except (
                APIConnectionError,
                APITimeoutError,
                RateLimitError,
                InternalServerError,
            ) as exc:
                last_exc = exc
                if attempt >= self.max_retries - 1:
                    raise
                delay = RETRY_BACKOFF_SECONDS[
                    min(attempt, len(RETRY_BACKOFF_SECONDS) - 1)
                ]
                time.sleep(delay)
            except APIStatusError as exc:
                last_exc = exc
                status_code = getattr(exc, "status_code", 0)
                if status_code not in (429, 500, 502, 503, 504, 529) or attempt >= self.max_retries - 1:
                    raise
                delay = RETRY_BACKOFF_SECONDS[
                    min(attempt, len(RETRY_BACKOFF_SECONDS) - 1)
                ]
                time.sleep(delay)

        assert last_exc is not None
        raise last_exc

    def close(self) -> None:
        return None


class LocalQwenClient:
    """Deterministic local Hugging Face generator for Qwen/Qwen2.5-3B-Instruct on GPU."""

    def __init__(
        self,
        model_id: str = LOCAL_QWEN_MODEL_ID,
        max_new_tokens: int = 300,
        device: str = "cuda",
    ) -> None:
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        load_dotenv(ROOT / ".env")
        hf_token = os.getenv("HF_TOKEN", "").strip() or None

        self.model = model_id
        self.model_id = model_id
        self.max_new_tokens = int(max_new_tokens)
        self.device = device if (device == "cuda" and torch.cuda.is_available()) else "cpu"

        self.tokenizer = AutoTokenizer.from_pretrained(model_id, token=hf_token)

        dtype = torch.bfloat16 if self.device == "cuda" else torch.float32
        try:
            if self.device == "cuda":
                self.hf_model = AutoModelForCausalLM.from_pretrained(
                    model_id,
                    dtype=dtype,
                    device_map="cuda",
                    token=hf_token,
                )
            else:
                self.hf_model = AutoModelForCausalLM.from_pretrained(
                    model_id,
                    dtype=dtype,
                    token=hf_token,
                )
        except (ImportError, ValueError):
            # Fallback if accelerate is not installed for device_map="cuda"
            self.hf_model = AutoModelForCausalLM.from_pretrained(
                model_id,
                dtype=dtype,
                token=hf_token,
            )
            if self.device == "cuda":
                self.hf_model.to("cuda")

        self.hf_model.eval()
        # Clear default sampling hyperparameters so greedy do_sample=False stays warning-free
        gen_cfg = getattr(self.hf_model, "generation_config", None)
        if gen_cfg is not None:
            gen_cfg.do_sample = False
            gen_cfg.temperature = None
            gen_cfg.top_p = None
            gen_cfg.top_k = None

    def generate(self, system_prompt: str, user_prompt: str) -> str:
        import torch

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        formatted = self.tokenizer.apply_chat_template(
            messages,
            tokenize=False,
            add_generation_prompt=True,
        )
        inputs = self.tokenizer(formatted, return_tensors="pt").to(self.device)
        prompt_len = int(inputs["input_ids"].shape[1])

        with torch.inference_mode():
            output_ids = self.hf_model.generate(
                **inputs,
                do_sample=False,
                max_new_tokens=self.max_new_tokens,
                pad_token_id=self.tokenizer.eos_token_id,
            )

        new_tokens = output_ids[0, prompt_len:]
        answer = self.tokenizer.decode(new_tokens, skip_special_tokens=True).strip()
        del inputs, output_ids, new_tokens
        return answer

    def close(self) -> None:
        import gc
        import torch

        if hasattr(self, "hf_model") and self.hf_model is not None:
            del self.hf_model
            self.hf_model = None
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()


def create_llm_client(generator: str = "claude-haiku-5-5") -> LLMClient | LocalQwenClient:
    if generator == "claude-haiku-5-5":
        return LLMClient()
    if generator == "qwen2.5-3b":
        return LocalQwenClient()
    raise ValueError(
        f"Unsupported generator '{generator}'. Choose from {SUPPORTED_GENERATORS}."
    )

