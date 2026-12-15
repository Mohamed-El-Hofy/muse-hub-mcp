"""Centralized DOM selectors for Meta Muse (muse.ai).

Keeping selectors in one module makes UI updates easy to maintain.
Use the `inspect_dom` MCP tool if muse.ai changes its markup.
"""

from __future__ import annotations

# Chat input composer (ordered from most specific to generic fallback)
COMPOSER_SELECTORS: tuple[str, ...] = (
    'textarea[placeholder*="Message" i]',
    'textarea[placeholder*="Ask" i]',
    'textarea[placeholder*="Muse" i]',
    'div[contenteditable="true"][role="textbox"]',
    'div[contenteditable="true"][data-lexical-editor="true"]',
    'div[contenteditable="true"]',
    "textarea",
)

# Submit / Send message button
SEND_BUTTON_SELECTORS: tuple[str, ...] = (
    'button[aria-label*="Send" i]',
    'button[data-testid*="send" i]',
    'button[type="submit"]',
    'div[role="button"][aria-label*="Send" i]',
)

# New chat button
NEW_CHAT_SELECTORS: tuple[str, ...] = (
    'button[aria-label*="New" i]',
    'a[aria-label*="New" i]',
    'button:has-text("New chat")',
    'button:has-text("New thread")',
    'a:has-text("New chat")',
)

# Assistant / Muse response message blocks
ASSISTANT_MESSAGE_SELECTORS: tuple[str, ...] = (
    '[data-message-author-role="assistant"]',
    '[data-testid*="assistant" i]',
    '[data-testid*="bot-message" i]',
    '[data-role="assistant"]',
    'article[data-author="assistant"]',
    "main article",
    '[role="log"] > div',
)

# Indicators that Muse is actively generating or running a Secure VM step
WORKING_INDICATORS: tuple[str, ...] = (
    'button[aria-label*="Stop" i]',
    'button:has-text("Stop generating")',
    'button:has-text("Stop")',
    '[data-testid*="streaming" i]',
    '[data-testid*="loading" i]',
    '[aria-busy="true"]',
)

# Indicators that Muse paused at a Human-in-the-Loop approval checkpoint
APPROVAL_INDICATORS: tuple[str, ...] = (
    'button:has-text("Approve")',
    'button:has-text("Allow")',
    'button:has-text("Confirm")',
    '[data-testid*="approval" i]',
    '[data-testid*="checkpoint" i]',
)

# Login URL / UI indicators
LOGIN_URL_FRAGMENTS: tuple[str, ...] = (
    "/login",
    "/signin",
    "auth.",
    "accounts.meta.com",
    "facebook.com/login",
)

LOGIN_TEXT_SELECTORS: tuple[str, ...] = (
    'button:has-text("Log in")',
    'button:has-text("Sign in")',
    'a:has-text("Log in")',
    'a:has-text("Sign in")',
    'button:has-text("Continue with Meta")',
    'button:has-text("Continue with Facebook")',
)

# Sidebar chat thread links
CHAT_LINK_SELECTORS: tuple[str, ...] = (
    'nav a[href*="/c/"]',
    'nav a[href*="/chat/"]',
    'nav a[href*="/thread/"]',
    'aside a[href]',
    'nav a[href]',
)
