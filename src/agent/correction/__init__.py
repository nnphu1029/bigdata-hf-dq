"""Correction agent with lazy exports for execution components."""

from importlib import import_module

from .models import FixOp, Proposal


__all__ = [
    "FixOp",
    "Proposal",
    "build_proposals",
    "apply_proposal",
    "rollback_proposal",
    "ensure_correction_tables",
]


_LAZY_EXPORTS = {
    "build_proposals": ".engine",
    "apply_proposal": ".executor",
    "rollback_proposal": ".executor",
    "ensure_correction_tables": ".executor",
}


def __getattr__(name):
    module_name = _LAZY_EXPORTS.get(name)

    if module_name is None:
        raise AttributeError(
            f"module {__name__!r} has no attribute {name!r}"
        )

    module = import_module(module_name, __name__)
    value = getattr(module, name)

    globals()[name] = value

    return value


def __dir__():
    return sorted(set(globals()) | set(__all__))
