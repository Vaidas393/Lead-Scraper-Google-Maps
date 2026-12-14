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
