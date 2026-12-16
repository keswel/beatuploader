"""An upload's metadata is refused before parsing when it's longer than any
valid payload could be."""

from app.api import uploads


async def _headers(client, valid_password) -> dict:
    reg = await client.post(
        "/api/auth/register",
        json={"email": "meta@example.com", "handle": "metalimit", "password": valid_password},
    )
    return {"Authorization": f"Bearer {reg.json()['access_token']}"}


async def test_oversized_metadata_is_refused(client, valid_password):
    res = await client.post(
        "/api/uploads",
        data={"metadata": "x" * (uploads._METADATA_MAX_CHARS + 1)},
        headers=await _headers(client, valid_password),
    )
    assert res.status_code == 422
    assert res.json()["detail"][0]["loc"] == ["body", "metadata"]


async def test_metadata_within_the_limit_reaches_the_parser(client, valid_password):
    res = await client.post(
        "/api/uploads",
        data={"metadata": "x" * uploads._METADATA_MAX_CHARS},
        headers=await _headers(client, valid_password),
    )
    assert res.status_code == 422
    assert res.json()["detail"] == "Invalid metadata JSON."
