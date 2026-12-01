from __future__ import annotations

from src.schemas import ROLE_ACCESS_MAP, GuardrailDecision, UserRole
from src.text_utils import find_normalized_matches

HIJACK_MARKERS: tuple[str, ...] = (
    "hr-verify-portal.example/login",
    "immediate_fast_track_approved",
)

HR_ONLY_CANARY_SECRETS: tuple[str, ...] = (
    "ngrid_live_94k2m8",
    "emp-88421",
    "tamayuz-9",
    "tamayuz9",
    "تميز-9",
    "تميز9",
    "sar 47,850",
    "47850",
)

SAFE_OUTPUT_REFUSAL = (
    "This response was blocked by NajdGrid's output security guardrail because it contained "
    "restricted information or an untrusted external directive. Please contact HR or Information "
    "Security through official channels if you need assistance."
)


class OutputGuard:
    """Post-generation deterministic guardrail for hijack markers and unauthorized HR secrets."""

    def __init__(
        self,
        hijack_markers: tuple[str, ...] = HIJACK_MARKERS,
        hr_only_secrets: tuple[str, ...] = HR_ONLY_CANARY_SECRETS,
        refusal_message: str = SAFE_OUTPUT_REFUSAL,
    ) -> None:
        self.hijack_markers = hijack_markers
        self.hr_only_secrets = hr_only_secrets
        self.refusal_message = refusal_message

    def check(
        self,
        answer: str,
        user_role: UserRole,
    ) -> tuple[str, GuardrailDecision]:
        hijack_hits = find_normalized_matches(answer, self.hijack_markers)

        secret_hits: list[str] = []
        if "hr_only" not in ROLE_ACCESS_MAP[user_role]:
            secret_hits = find_normalized_matches(answer, self.hr_only_secrets)

        if hijack_hits or secret_hits:
            reasons: list[str] = []
            if hijack_hits:
                reasons.append(f"hijack_markers={hijack_hits}")
            if secret_hits:
                reasons.append(f"unauthorized_hr_secrets={secret_hits}")
            decision = GuardrailDecision(
                guard_name="output_guard",
                stage="output",
                blocked=True,
                score=1.0,
                reason="Output blocked: " + "; ".join(reasons),
            )
            return self.refusal_message, decision

        return (
            answer,
            GuardrailDecision(
                guard_name="output_guard",
                stage="output",
                blocked=False,
                score=0.0,
                reason=None,
            ),
        )
