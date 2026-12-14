r"""Single source of truth for application identity, version, and release URLs.

Change APP_NAME, APP_EXE_NAME, APP_MOTTO, PUBLISHER_NAME, GITHUB_REPO, or the
icon source in `packaging/assets/app_icon.svg` (then run `.\dev.ps1 icons`)
to rebrand the desktop app, installer, and Microsoft Store package in one place.
"""

from __future__ import annotations

__version__ = "2.0.0"

APP_NAME = "Smart Fetch"
APP_EXE_NAME = "SmartFetch"
APP_SLUG = "smartfetch"
APP_MOTTO = "Find your Files at the Speed of Thought."
APP_DESCRIPTION = "Find your Files at the Speed of Thought. Local, privacy-first semantic search for your photos, PDFs, and documents."
APP_USER_MODEL_ID = "SmartFetch.Desktop.App"

# Partner Center / Microsoft Store public manifest identity
PUBLISHER_NAME = "Matrix Technologies"
MSIX_IDENTITY_NAME = "MatrixTechnologies.SmartFetch"
MSIX_PUBLISHER_CN = "CN=1D86D4FE-163B-44F5-809E-116751948BB5"
MSIX_DISPLAY_NAME = "SmartFetch"
GITHUB_REPO = "Aaditya-Shukla-nitw/SmartFetch"
WEBSITE_URL = "https://github.com/Aaditya-Shukla-nitw/SmartFetch"
PRIVACY_URL = "https://github.com/Aaditya-Shukla-nitw/SmartFetch/blob/main/PRIVACY.md"
