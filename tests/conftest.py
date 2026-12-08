"""Shared setup for the repository tests.

`.githooks/pre-commit` runs `mise run check`, and git runs its hooks with variables such as GIT_DIR and
GIT_INDEX_FILE that point at the repository being committed. These tests run git in throwaway repositories;
inherited, those variables would send that git to the real repository instead. Drop them before any test runs.
"""

import os

for name in [name for name in os.environ if name.startswith("GIT_")]:
    del os.environ[name]
