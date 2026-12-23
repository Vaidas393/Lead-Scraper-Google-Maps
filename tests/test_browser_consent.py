from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from scraper import browser


@pytest.mark.asyncio
async def test_cookie_rejection_polls_the_final_maps_url(monkeypatch):
    reject = SimpleNamespace(click=AsyncMock())
    page = SimpleNamespace(
        url="https://consent.google.com/",
        goto=AsyncMock(),
        get_by_role=Mock(return_value=reject),
    )
    context = SimpleNamespace(new_page=AsyncMock(return_value=page),
                              set_default_navigation_timeout=Mock())
    manager = browser.BrowserManager()
    manager._browser = SimpleNamespace(new_context=AsyncMock(return_value=context))
    monkeypatch.setattr(browser, "Stealth", lambda: SimpleNamespace(apply_stealth_async=AsyncMock()))

    async def verify_url(pattern, **kwargs):
        reject.click.assert_awaited_once()
        assert pattern.search("https://www.google.com/maps?hl=en")
        assert not pattern.search(page.url)

    monkeypatch.setattr(browser, "expect", lambda subject: SimpleNamespace(to_have_url=verify_url))
    assert await manager.new_context() is page


@pytest.mark.asyncio
async def test_lightweight_pages_block_map_tiles_inside_chromium():
    session = SimpleNamespace(send=AsyncMock())
    page = object()
    context = SimpleNamespace(new_page=AsyncMock(return_value=page), new_cdp_session=AsyncMock(return_value=session))
    manager = browser.BrowserManager(lightweight=True)
    manager._context = context  # No route(): Playwright would keep every blocked tile in memory.
    assert await manager.new_page() is page
    context.new_cdp_session.assert_awaited_once_with(page)
    assert [call.args[0] for call in session.send.await_args_list] == ["Network.enable", "Network.setBlockedURLs"]
    assert "*/maps/vt?*" in session.send.await_args_list[1].args[1]["urls"]
