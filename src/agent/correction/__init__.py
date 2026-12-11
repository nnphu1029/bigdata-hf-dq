"""Correction agent: proposes structured fixes for DQ issue groups and applies them after human approval.

Detection is NOT part of this package (rules/ML own it). The agent only
  1. turns issue evidence into reviewable ``FixOp`` lists (deterministic fixers, optional LLM),
  2. explains each proposal in Vietnamese with a before/after preview,
  3. applies approved proposals to ``cdm.*`` inside one guarded transaction with a
     before/after ledger (``analytics.cdm_correction``) that supports rollback.
"""
from .models import FixOp, Proposal
from .engine import build_proposals
from .executor import apply_proposal, ensure_correction_tables, rollback_proposal

__all__ = ["FixOp", "Proposal", "build_proposals", "apply_proposal", "rollback_proposal", "ensure_correction_tables"]
