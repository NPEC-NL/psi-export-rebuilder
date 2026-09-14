#!/usr/bin/env python3
"""Compatibility command name: Script C now restores the whole plain dataset.

For the old dedup-only operation, retain the existing psi-rebuild dedup-restore
CLI command. This guided script now requires the full product root.
"""
from run_restore_plain_dataset import main

if __name__ == "__main__":
    raise SystemExit(main())
