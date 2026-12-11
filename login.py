"""One-time (and on expiry) manual login.

Opens a real browser window using a persistent profile in .session/.
YOU sign in and approve the SSO push yourself. This script never sees or
stores your password; it only keeps the browser profile on your disk.
"""
import sys

from playwright.sync_api import sync_playwright

from db import SESSION_DIR, STATE_FILE

START_URL = (
    sys.argv[1]
    if len(sys.argv) > 1
    else "https://techdocs.akamai.com/segmentation-home/docs/welcome-to-guardicore-segmentation"
)


def on_docs(url: str) -> bool:
    """True once the browser is back on a real techdocs page (not a login/SSO page)."""
    return (
        url.startswith("https://techdocs.akamai.com/")
        and not url.startswith("https://techdocs.akamai.com/dual-login")
        and "/auth" not in url
        and "SAMLRequest" not in url
    )


with sync_playwright() as p:
    ctx = p.chromium.launch_persistent_context(str(SESSION_DIR), headless=False)
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.goto(START_URL)
    print("Sign in in the browser window and approve the MFA push. Waiting up to 5 minutes...")
    for _ in range(100):  # ~5 minutes, checked every 3s
        if on_docs(page.url):
            page.wait_for_timeout(3000)  # let the final redirect settle
            if on_docs(page.url) and page.title().strip():
                break
        page.wait_for_timeout(3000)
    else:
        print("Timed out: the gated page never loaded, so you are not logged in.")
        ctx.close()
        sys.exit(1)
    # Browsers drop session cookies on close, so save them explicitly (git-ignored).
    STATE_FILE.parent.mkdir(exist_ok=True)
    ctx.storage_state(path=str(STATE_FILE))
    STATE_FILE.chmod(0o600)
    print(f"Logged in. Session saved to {STATE_FILE}. Next: uv run python sync.py")
    ctx.close()
