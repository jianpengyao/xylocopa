"""The order that the user gives the inbox by dragging cards."""

import pytest


@pytest.mark.anyio
async def test_the_list_tells_the_order_that_was_saved(client):
    """The web app sorts by sort_order. When the list left it out, every
    reload brought the cards back in the order of their creation."""
    ids = [(await client.post("/api/v2/tasks", json={"title": f"task {i}"})).json()["id"] for i in range(3)]
    wanted = [ids[1], ids[2], ids[0]]

    response = await client.put("/api/v2/tasks/reorder", json={"task_ids": wanted})

    assert response.status_code == 200
    tasks = (await client.get("/api/v2/tasks", params={"statuses": "INBOX"})).json()
    assert [t["id"] for t in sorted(tasks, key=lambda t: t["sort_order"])] == wanted
