"""Load initial measurement/unit configuration into empty operational tables.

Replace the example CSVs with reviewed registry mappings before using this
script in a real environment. Existing configuration is never overwritten.
"""
from __future__ import annotations

from hf_omop_demo.config_loader import load_configuration
from hf_omop_demo.db import get_engine


def main() -> None:
    """Insert the approved CSV configuration only when both tables are empty."""
    load_configuration(get_engine(), replace_existing=False)
    print("Initial measurement definitions and unit mappings loaded.")


if __name__ == "__main__":
    main()
