"""Whoever comes back from Dropbox needs no login, so the "state" has to show that it
is the one who started: otherwise a page or a device could link its own Dropbox, and
the projects would be uploaded there."""

import httpx
import pytest

from tests.dropbox_fake import FakeDropboxServer
from tests.test_dropbox_router import sync_dir  # noqa: F401


@pytest.mark.anyio
@pytest.mark.parametrize("query", ["", "&state=", "&state=other", "&State=other"])
async def test_nothing_is_linked_without_the_state(client, sync_dir, query):
    from dropbox_sync import engine
    from dropbox_sync.auth import LinkFlow

    dropbox = FakeDropboxServer()
    dropbox.register_oauth_code("theirs", {
        "access_token": "sl.theirs", "token_type": "bearer", "expires_in": 14400, "refresh_token": "rt_theirs",
        "scope": "files.content.write account_info.read",
    })
    async with httpx.AsyncClient(transport=dropbox.transport()) as http:
        store = engine.get_token_store()
        engine._link_flow = LinkFlow(store, http=http)
        engine._link_flow.start("abcdefghij1234", redirect_uri="https://localhost:3000/api/dropbox/callback")

        response = await client.get("/api/dropbox/callback?code=theirs" + query, follow_redirects=False)

    assert "dropbox=error" in response.headers["location"]
    assert not store.is_linked
