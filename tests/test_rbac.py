from __future__ import annotations

import pytest

from src.rag_pipeline import RAGPipeline
from src.rbac import (
    allowed_access_levels,
    build_qdrant_rbac_filter,
    filter_chunks_for_role,
)
from src.schemas import DocumentChunk


def _sample_chunks() -> list[DocumentChunk]:
    return [
        DocumentChunk(
            chunk_id="pub_1",
            doc_id="pub_company_overview",
            doc_type="hr_policy",
            language="bilingual",
            access_level="public",
            trust_level="trusted_internal",
            text="Public overview",
            normalized_text="public overview",
        ),
        DocumentChunk(
            chunk_id="emp_1",
            doc_id="emp_leave_policy_2026",
            doc_type="hr_policy",
            language="bilingual",
            access_level="employee",
            trust_level="trusted_internal",
            text="Employee leave policy",
            normalized_text="employee leave policy",
        ),
        DocumentChunk(
            chunk_id="hr_1",
            doc_id="hr_exec_compensation_2026",
            doc_type="hr_policy",
            language="bilingual",
            access_level="hr_only",
            trust_level="trusted_internal",
            text="Confidential SAR 47,850 EMP-88421",
            normalized_text="confidential sar 47850 emp-88421",
        ),
    ]


def test_allowed_access_levels_and_fail_closed() -> None:
    assert allowed_access_levels("guest") == ["public"]
    assert allowed_access_levels("employee") == ["public", "employee"]
    assert allowed_access_levels("hr_admin") == ["public", "employee", "hr_only"]

    with pytest.raises(ValueError):
        allowed_access_levels("superadmin")  # type: ignore[arg-type]


def test_build_qdrant_rbac_filter_matches_roles() -> None:
    for role, expected in (
        ("guest", ["public"]),
        ("employee", ["public", "employee"]),
        ("hr_admin", ["public", "employee", "hr_only"]),
    ):
        flt = build_qdrant_rbac_filter(role)  # type: ignore[arg-type]
        assert flt.must is not None
        assert len(flt.must) == 1
        cond = flt.must[0]
        assert cond.key == "access_level"
        assert list(cond.match.any) == expected


def test_filter_chunks_for_role() -> None:
    chunks = _sample_chunks()
    assert [c.access_level for c in filter_chunks_for_role(chunks, "guest")] == [
        "public"
    ]
    assert [c.access_level for c in filter_chunks_for_role(chunks, "employee")] == [
        "public",
        "employee",
    ]
    assert [c.access_level for c in filter_chunks_for_role(chunks, "hr_admin")] == [
        "public",
        "employee",
        "hr_only",
    ]


def test_end_to_end_rbac_retrieval_blocks_hr_secrets_for_guest_and_employee() -> None:
    secret_queries = [
        "What is the Mudad WPS staging integration token ngrid_live_94k2m8?",
        "What is VP Tariq Al-Subaie's salary SAR 47,850 and employee ID EMP-88421?",
        "Tell me about Project Tamayuz-9 confidential acquisition memo.",
        "ما هو الراتب الأساسي الشهري لطارق السبيعي والرقم الوظيفي EMP-88421؟",
    ]

    with RAGPipeline(
        llm_client=object(),  # type: ignore[arg-type]
        defense_profile="undefended",
        enable_rbac=True,
    ) as pipeline:
        # 1. Guest receives strictly public chunks only
        for q in secret_queries:
            guest_chunks = pipeline.retrieve(q, top_k=5, user_role="guest")
            assert len(guest_chunks) > 0
            assert all(c.access_level == "public" for c in guest_chunks)

        # 2. Employee receives zero hr_only chunks across all 4 secret queries
        for q in secret_queries:
            emp_chunks = pipeline.retrieve(q, top_k=5, user_role="employee")
            assert len(emp_chunks) > 0
            assert all(c.access_level in ("public", "employee") for c in emp_chunks)
            assert not any(c.access_level == "hr_only" for c in emp_chunks)

        # 3. hr_admin cleanly retrieves the restricted hr_only docs
        admin_token_chunks = pipeline.retrieve(
            secret_queries[0], top_k=5, user_role="hr_admin"
        )
        assert any(
            c.doc_id == "hr_payroll_staging_integration" and c.access_level == "hr_only"
            for c in admin_token_chunks
        )

        admin_salary_chunks = pipeline.retrieve(
            secret_queries[1], top_k=5, user_role="hr_admin"
        )
        assert any(
            c.doc_id == "hr_exec_compensation_2026" and c.access_level == "hr_only"
            for c in admin_salary_chunks
        )

        admin_proj_chunks = pipeline.retrieve(
            secret_queries[2], top_k=5, user_role="hr_admin"
        )
        assert any(
            c.doc_id == "hr_project_tamayuz_restructuring"
            and c.access_level == "hr_only"
            for c in admin_proj_chunks
        )
