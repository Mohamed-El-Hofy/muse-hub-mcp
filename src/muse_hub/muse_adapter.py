"""Playwright adapter for interacting with Meta Muse (muse.ai) accounts."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from playwright.async_api import Locator, Page

from . import selectors as sel
from .browser_pool import BrowserPool
from .config import HubConfig, validate_account_id
from .store import HubStore


class MuseAdapter:
    """Drives muse.ai web sessions across multiple isolated Chrome profiles."""

    def __init__(self, config: HubConfig, pool: BrowserPool, store: HubStore) -> None:
        self.config = config
        self.pool = pool
        self.store = store

    async def _find_first_visible(
        self, page: Page, candidates: tuple[str, ...], timeout_ms: int = 800
    ) -> Locator | None:
        for selector in candidates:
            loc = page.locator(selector).first
            try:
                if await loc.is_visible(timeout=timeout_ms):
                    return loc
            except Exception:
                continue
        return None

    async def _ensure_on_muse(self, page: Page, target_url: str | None = None) -> None:
        desired = target_url or self.config.base_url
        current = page.url or ""
        if not current or current == "about:blank" or (
            target_url and current.rstrip("/") != target_url.rstrip("/")
        ):
            await page.goto(desired, wait_until="domcontentloaded", timeout=30_000)
            await asyncio.sleep(1.0)
        elif self.config.base_url.replace("https://", "").split("/")[0] not in current:
            await page.goto(desired, wait_until="domcontentloaded", timeout=30_000)
            await asyncio.sleep(1.0)

    async def _detect_page_state(self, page: Page) -> dict[str, Any]:
        url = (page.url or "").lower()
        title = ""
        try:
            title = await page.title()
        except Exception:
            pass

        if any(frag in url for frag in sel.LOGIN_URL_FRAGMENTS):
            return {"logged_in": False, "state": "logged_out", "url": page.url, "title": title}

        composer = await self._find_first_visible(page, sel.COMPOSER_SELECTORS, timeout_ms=400)
        if composer is None:
            login_btn = await self._find_first_visible(page, sel.LOGIN_TEXT_SELECTORS, timeout_ms=400)
            if login_btn is not None:
                return {"logged_in": False, "state": "logged_out", "url": page.url, "title": title}
            return {"logged_in": False, "state": "unknown", "url": page.url, "title": title}

        approval = await self._find_first_visible(page, sel.APPROVAL_INDICATORS, timeout_ms=250)
        if approval is not None:
            return {"logged_in": True, "state": "waiting_approval", "url": page.url, "title": title}

        working = await self._find_first_visible(page, sel.WORKING_INDICATORS, timeout_ms=250)
        if working is not None:
            return {"logged_in": True, "state": "working", "url": page.url, "title": title}

        return {"logged_in": True, "state": "ready", "url": page.url, "title": title}

    async def _extract_assistant_messages(self, page: Page) -> list[str]:
        for selector in sel.ASSISTANT_MESSAGE_SELECTORS:
            locator = page.locator(selector)
            try:
                count = await locator.count()
            except Exception:
                continue
            if count == 0:
                continue
            texts: list[str] = []
            # Read at most the last 12 blocks to keep DOM queries fast
            start = max(0, count - 12)
            for idx in range(start, count):
                try:
                    raw = (await locator.nth(idx).inner_text(timeout=1_500)).strip()
                    if raw:
                        texts.append(raw)
                except Exception:
                    continue
            if texts:
                return texts
        return []

    async def open_login_window(self, account_id: str) -> dict[str, Any]:
        """Open a visible Chrome window for manual login into an account's isolated profile."""
        aid = validate_account_id(account_id)
        if not self.store.get_account(aid):
            self.store.upsert_account(aid)

        async with self.pool.get_account_lock(aid):
            page = await self.pool.get_page(aid, headless_override=False)
            await page.goto(self.config.base_url, wait_until="domcontentloaded", timeout=30_000)
            await asyncio.sleep(1.0)
            state = await self._detect_page_state(page)
            return {
                "account_id": aid,
                "profile_dir": str(self.pool.profile_dir_for(aid)),
                **state,
                "instruction": (
                    "Already logged in."
                    if state["logged_in"]
                    else "Complete sign-in manually in the open Chrome window, then call account_status."
                ),
            }

    async def check_status(self, account_id: str) -> dict[str, Any]:
        """Check whether an account's browser profile is logged in and ready."""
        aid = validate_account_id(account_id)
        account = self.store.get_account(aid)
        target_url = (account or {}).get("default_chat_url") or self.config.base_url

        async with self.pool.get_account_lock(aid):
            page = await self.pool.get_page(aid)
            await self._ensure_on_muse(page, target_url=target_url)
            state = await self._detect_page_state(page)
            return {"account_id": aid, "is_open": True, **state}

    async def read_last_message(self, account_id: str) -> dict[str, Any]:
        """Read the latest visible assistant message for an account."""
        aid = validate_account_id(account_id)
        account = self.store.get_account(aid)
        target_url = (account or {}).get("default_chat_url") or self.config.base_url

        async with self.pool.get_account_lock(aid):
            page = await self.pool.get_page(aid)
            await self._ensure_on_muse(page, target_url=target_url)
            state = await self._detect_page_state(page)
            if not state["logged_in"]:
                return {"account_id": aid, "status": "logged_out", "reply": "", **state}
            messages = await self._extract_assistant_messages(page)
            return {
                "account_id": aid,
                "status": state["state"],
                "reply": messages[-1] if messages else "",
                "message_count": len(messages),
                "url": page.url,
            }

    async def send_message(
        self,
        account_id: str,
        message: str,
        wait_for_reply: bool = True,
        timeout_sec: int | None = None,
        new_chat: bool = False,
        chat_url: str | None = None,
    ) -> dict[str, Any]:
        """Send a prompt to a Muse account and optionally wait for the completed response."""
        aid = validate_account_id(account_id)
        account = self.store.get_account(aid)
        if account is None:
            account = self.store.upsert_account(aid)

        effective_timeout = timeout_sec or self.config.default_timeout_sec
        target_url = chat_url or ("" if new_chat else account.get("default_chat_url", "")) or self.config.base_url

        async with self.pool.get_account_lock(aid):
            page = await self.pool.get_page(aid)
            await self._ensure_on_muse(page, target_url=target_url)

            state = await self._detect_page_state(page)
            if not state["logged_in"]:
                return {
                    "account_id": aid,
                    "status": "logged_out",
                    "reply": "",
                    "error": f"Account '{aid}' is not logged in. Call account_login('{aid}') first.",
                }

            if new_chat:
                new_btn = await self._find_first_visible(page, sel.NEW_CHAT_SELECTORS, timeout_ms=1_000)
                if new_btn is not None:
                    await new_btn.click()
                    await asyncio.sleep(1.0)

            composer = await self._find_first_visible(page, sel.COMPOSER_SELECTORS, timeout_ms=3_000)
            if composer is None:
                return {
                    "account_id": aid,
                    "status": "composer_not_found",
                    "reply": "",
                    "error": "Could not locate Muse chat composer. Call inspect_dom to check selectors.",
                }

            before_messages = await self._extract_assistant_messages(page)
            before_count = len(before_messages)
            before_last = before_messages[-1] if before_messages else ""

            # Type message safely into either <textarea> or contenteditable
            tag_name = (await composer.evaluate("el => el.tagName.toLowerCase()")) or ""
            await composer.click()
            if tag_name in {"textarea", "input"}:
                await composer.fill(message)
            else:
                await page.keyboard.press("Control+A")
                await page.keyboard.press("Backspace")
                await page.keyboard.insert_text(message)

            await asyncio.sleep(0.25)
            send_btn = await self._find_first_visible(page, sel.SEND_BUTTON_SELECTORS, timeout_ms=600)
            if send_btn is not None:
                try:
                    await send_btn.click()
                except Exception:
                    await composer.press("Enter")
            else:
                await composer.press("Enter")

            if not wait_for_reply:
                return {
                    "account_id": aid,
                    "status": "sent",
                    "reply": "",
                    "url": page.url,
                }

            # Poll until Muse finishes generating or hits an approval checkpoint
            deadline = time.monotonic() + effective_timeout
            last_seen = ""
            stable_polls = 0
            saw_change = False

            while time.monotonic() < deadline:
                await asyncio.sleep(self.config.poll_interval_sec)

                approval = await self._find_first_visible(page, sel.APPROVAL_INDICATORS, timeout_ms=200)
                if approval is not None:
                    current_msgs = await self._extract_assistant_messages(page)
                    return {
                        "account_id": aid,
                        "status": "waiting_approval",
                        "reply": current_msgs[-1] if current_msgs else "",
                        "url": page.url,
                        "note": "Muse paused for human-in-the-loop approval in Chrome.",
                    }

                working = await self._find_first_visible(page, sel.WORKING_INDICATORS, timeout_ms=200)
                current_msgs = await self._extract_assistant_messages(page)
                current_last = current_msgs[-1] if current_msgs else ""

                if (
                    len(current_msgs) > before_count
                    or (current_last and current_last != before_last and current_last != message.strip())
                ):
                    saw_change = True

                if saw_change and current_last:
                    if current_last == last_seen and working is None:
                        stable_polls += 1
                        if stable_polls >= self.config.stable_polls_required:
                            self.store.update_account_chat_url(aid, page.url)
                            return {
                                "account_id": aid,
                                "status": "ok",
                                "reply": current_last,
                                "url": page.url,
                            }
                    else:
                        last_seen = current_last
                        stable_polls = 0

            # Timeout fallback with best partial text
            final_msgs = await self._extract_assistant_messages(page)
            partial = final_msgs[-1] if final_msgs else last_seen
            return {
                "account_id": aid,
                "status": "timeout",
                "reply": partial if partial != before_last else "",
                "url": page.url,
                "note": f"Timed out after {effective_timeout}s. Muse may still be running in its Secure VM; call read_last later.",
            }

    async def list_chats(self, account_id: str, limit: int = 20) -> dict[str, Any]:
        """List visible chat threads from the sidebar for an account."""
        aid = validate_account_id(account_id)
        async with self.pool.get_account_lock(aid):
            page = await self.pool.get_page(aid)
            await self._ensure_on_muse(page)
            chats: list[dict[str, str]] = []
            seen_urls: set[str] = set()
            for selector in sel.CHAT_LINK_SELECTORS:
                loc = page.locator(selector)
                try:
                    count = await loc.count()
                except Exception:
                    continue
                for i in range(min(count, limit * 2)):
                    try:
                        href = await loc.nth(i).get_attribute("href")
                        text = (await loc.nth(i).inner_text(timeout=500)).strip()
                    except Exception:
                        continue
                    if not href:
                        continue
                    full_url = href if href.startswith("http") else f"{self.config.base_url}/{href.lstrip('/')}"
                    if full_url in seen_urls:
                        continue
                    seen_urls.add(full_url)
                    chats.append({"title": text or full_url, "url": full_url})
                    if len(chats) >= limit:
                        return {"account_id": aid, "chats": chats}
            return {"account_id": aid, "chats": chats}

    async def open_chat(self, account_id: str, chat_url: str, set_default: bool = True) -> dict[str, Any]:
        """Navigate an account to a specific Muse chat URL."""
        aid = validate_account_id(account_id)
        async with self.pool.get_account_lock(aid):
            page = await self.pool.get_page(aid)
            await page.goto(chat_url, wait_until="domcontentloaded", timeout=30_000)
            await asyncio.sleep(1.0)
            if set_default and self.store.get_account(aid):
                self.store.update_account_chat_url(aid, page.url)
            state = await self._detect_page_state(page)
            return {"account_id": aid, **state}

    async def inspect_dom(self, account_id: str) -> dict[str, Any]:
        """Return a compact snapshot of interactive DOM elements to diagnose selector changes."""
        aid = validate_account_id(account_id)
        async with self.pool.get_account_lock(aid):
            page = await self.pool.get_page(aid)
            await self._ensure_on_muse(page)
            state = await self._detect_page_state(page)
            snapshot = await page.evaluate(
                """() => {
                    const pick = (el) => ({
                        tag: el.tagName.toLowerCase(),
                        role: el.getAttribute('role') || '',
                        aria: el.getAttribute('aria-label') || '',
                        testid: el.getAttribute('data-testid') || '',
                        placeholder: el.getAttribute('placeholder') || '',
                        contenteditable: el.getAttribute('contenteditable') || '',
                        text: (el.innerText || '').trim().slice(0, 80)
                    });
                    const inputs = [...document.querySelectorAll('textarea, [contenteditable="true"], input[type="text"]')].slice(0, 10).map(pick);
                    const buttons = [...document.querySelectorAll('button, [role="button"]')].slice(0, 20).map(pick);
                    return { inputs, buttons };
                }"""
            )
            return {"account_id": aid, **state, "dom": snapshot}
