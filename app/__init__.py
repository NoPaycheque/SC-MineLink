# Copyright 2026 PartialLaugh - https://github.com/NoPaycheque/SC-MineLink
# SPDX-License-Identifier: Apache-2.0   (see LICENSE and NOTICE)
"""SC MineLink - Star Citizen mining companion (the mining part of SC DataLink, on its own)."""

APP_NAME = "SC MineLink"
APP_SLUG = "SCMineLink"   # data folder (%LOCALAPPDATA%\SCMineLink), exe name, update id
OLD_SLUGS: list[str] = []  # never take over SC DataLink's folder: both apps can be installed side by side
__version__ = "0.2.0"
