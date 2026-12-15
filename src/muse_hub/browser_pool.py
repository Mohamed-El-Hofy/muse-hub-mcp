"""Multi-profile persistent Chrome browser pool with LRU eviction and per-account locks."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from playwright.async_api import BrowserContext, Page, Playwright, async_playwright

from .config import HubConfig, validate_account_id

STALE_LOCK_FILES = ("SingletonLock", "SingletonSocket", "SingletonCookie")


@dataclass
class ManagedProfile:
    account_id: str
    profile_dir: Path
    context: BrowserContext
    headless: bool


class BrowserPool:
    """Manages isolated persistent Chrome profiles for 2-10+ Muse accounts."""

    def __init__(self, config: HubConfig) -> None:
        self.config = config
        self.config.ensure_dirs()
        self._playwright: Playwright | None = None
        self._profiles: OrderedDict[str, ManagedProfile] = OrderedDict()
        self._pool_lock = asyncio.Lock()
        self._account_locks: dict[str, asyncio.Lock] = {}

    def get_account_lock(self, account_id: str) -> asyncio.Lock:
        aid = validate_account_id(account_id)
        if aid not in self._account_locks:
            self._account_locks[aid] = asyncio.Lock()
        return self._account_locks[aid]

    def profile_dir_for(self, account_id: str) -> Path:
        aid = validate_account_id(account_id)
        return self.config.profiles_dir / aid

    def is_open(self, account_id: str) -> bool:
        aid = validate_account_id(account_id)
        return aid in self._profiles

    def open_accounts(self) -> list[dict[str, Any]]:
        return [
            {
                "account_id": p.account_id,
                "headless": p.headless,
                "profile_dir": str(p.profile_dir),
                "pages": len(p.context.pages),
            }
            for p in self._profiles.values()
        ]

    @staticmethod
    def _cleanup_stale_locks(profile_dir: Path) -> None:
        for fname in STALE_LOCK_FILES:
            lock_path = profile_dir / fname
            if lock_path.exists() or lock_path.is_symlink():
                try:
                    lock_path.unlink()
                except OSError:
                    # Another live OS process may hold this lock; leave it intact.
                    pass

    async def _ensure_playwright(self) -> Playwright:
        if self._playwright is None:
            self._playwright = await async_playwright().start()
        return self._playwright

    async def _evict_if_needed(self, exclude_account: str) -> None:
        """Close the least-recently-used idle profile when open count reaches max_open_browsers."""
        while len(self._profiles) >= self.config.max_open_browsers:
            victim_id: str | None = None
            for aid in list(self._profiles.keys()):
                if aid == exclude_account:
                    continue
                lock = self._account_locks.get(aid)
                if lock is None or not lock.locked():
                    victim_id = aid
                    break
            if victim_id is None:
                # All currently open profiles are actively busy; allow temporary overflow.
                break
            victim = self._profiles.pop(victim_id)
            try:
                await victim.context.close()
            except Exception:
                pass

    async def get_page(
        self,
        account_id: str,
        headless_override: bool | None = None,
    ) -> Page:
        """Return the active Page for an account, launching its persistent Chrome profile if needed."""
        aid = validate_account_id(account_id)
        desired_headless = self.config.headless if headless_override is None else headless_override

        async with self._pool_lock:
            existing = self._profiles.get(aid)
            if existing is not None:
                if headless_override is None or existing.headless == desired_headless:
                    self._profiles.move_to_end(aid)
                    return await self._primary_page(existing.context)
                # Mode switch (e.g. headless -> headed for manual login)
                self._profiles.pop(aid, None)
                try:
                    await existing.context.close()
                except Exception:
                    pass

            await self._evict_if_needed(exclude_account=aid)

            pw = await self._ensure_playwright()
            profile_dir = self.profile_dir_for(aid)
            profile_dir.mkdir(parents=True, exist_ok=True)
            self._cleanup_stale_locks(profile_dir)

            launch_kwargs: dict[str, Any] = {
                "user_data_dir": str(profile_dir),
                "headless": desired_headless,
                "viewport": {"width": 1280, "height": 900},
                "args": [
                    "--disable-blink-features=AutomationControlled",
                    "--no-first-run",
                    "--no-default-browser-check",
                ],
            }
            context = await self._launch_context(pw, launch_kwargs)
            managed = ManagedProfile(
                account_id=aid,
                profile_dir=profile_dir,
                context=context,
                headless=desired_headless,
            )
            self._profiles[aid] = managed
            return await self._primary_page(context)

    async def _launch_context(self, pw: Playwright, launch_kwargs: dict[str, Any]) -> BrowserContext:
        """Launch Chrome with automatic fallback to Playwright Chromium when channel is 'auto'."""
        channel = self.config.browser_channel
        if channel == "auto":
            try:
                return await pw.chromium.launch_persistent_context(channel="chrome", **launch_kwargs)
            except Exception:
                return await pw.chromium.launch_persistent_context(**launch_kwargs)
        if channel:
            return await pw.chromium.launch_persistent_context(channel=channel, **launch_kwargs)
        return await pw.chromium.launch_persistent_context(**launch_kwargs)

    @staticmethod
    async def _primary_page(context: BrowserContext) -> Page:
        for page in context.pages:
            if not page.is_closed():
                return page
        return await context.new_page()

    async def close_account(self, account_id: str) -> bool:
        """Close a single account's browser context (preserving its profile on disk)."""
        aid = validate_account_id(account_id)
        async with self._pool_lock:
            managed = self._profiles.pop(aid, None)
            if managed is None:
                return False
            try:
                await managed.context.close()
            except Exception:
                pass
            return True

    async def close_all(self) -> None:
        """Gracefully close all open browser contexts and stop Playwright."""
        async with self._pool_lock:
            for managed in list(self._profiles.values()):
                try:
                    await managed.context.close()
                except Exception:
                    pass
            self._profiles.clear()
            if self._playwright is not None:
                try:
                    await self._playwright.stop()
                except Exception:
                    pass
                self._playwright = None
