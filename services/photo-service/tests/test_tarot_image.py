"""FEAT-265 — POST /photo/upload_tarot_image (faces of the 22 major arcana + the card back).

Admin only (`activities:update`); uploads to S3 `tarot_images/` and returns the URL, which
battle-pass-service saves on the card.
"""
import io
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

URL = "https://s3.twcstorage.ru/bucket/tarot_images/tarot_3_abc.webp"
HEADERS = {"Authorization": "Bearer admin-token"}
ADMIN = {"id": 1, "username": "admin", "role": "admin", "permissions": ["activities:update", "photos:upload"]}
EDITOR = {"id": 2, "username": "editor", "role": "editor", "permissions": ["photos:upload"]}


def _png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (100, 150), color=(0, 128, 255)).save(buf, format="PNG")
    return buf.getvalue()


def _auth(data, status=200):
    resp = MagicMock()
    resp.status_code = status
    resp.json.return_value = data
    return resp


def _post(client, data, content=None, content_type="image/png"):
    files = [("file", ("card.png", io.BytesIO(content if content is not None else _png()), content_type))]
    return client.post("/photo/upload_tarot_image", files=files, data=data, headers=HEADERS)


@patch("main.upload_file_to_s3", return_value=URL)
@patch("auth_http.requests.get")
def test_face_upload_returns_the_url(mock_auth, mock_s3, client):
    mock_auth.return_value = _auth(ADMIN)
    resp = _post(client, {"kind": "face", "card_id": "3"})
    assert resp.status_code == 200 and resp.json() == {"image_url": URL}
    assert mock_s3.call_args.kwargs["subdirectory"] == "tarot_images"
    assert mock_s3.call_args.args[1].startswith("tarot_3_")


@patch("main.upload_file_to_s3", return_value=URL)
@patch("auth_http.requests.get")
def test_back_upload(mock_auth, mock_s3, client):
    mock_auth.return_value = _auth(ADMIN)
    resp = _post(client, {"kind": "back"})
    assert resp.status_code == 200
    assert mock_s3.call_args.args[1].startswith("tarot_back_")


@pytest.mark.parametrize("data", [{"kind": "face"}, {"kind": "face", "card_id": "22"},
                                  {"kind": "face", "card_id": "-1"}, {"kind": "spine"}])
@patch("main.upload_file_to_s3", return_value=URL)
@patch("auth_http.requests.get")
def test_bad_kind_or_card(mock_auth, mock_s3, client, data):
    mock_auth.return_value = _auth(ADMIN)
    assert _post(client, data).status_code == 400
    mock_s3.assert_not_called()


@patch("auth_http.requests.get")
def test_non_image_is_rejected(mock_auth, client):
    mock_auth.return_value = _auth(ADMIN)
    assert _post(client, {"kind": "back"}, content=b"%PDF", content_type="application/pdf").status_code == 400


@patch("auth_http.requests.get")
def test_without_activities_permission_is_403(mock_auth, client):
    mock_auth.return_value = _auth(EDITOR)
    assert _post(client, {"kind": "back"}).status_code == 403


def test_without_token_is_401(client):
    files = [("file", ("card.png", io.BytesIO(_png()), "image/png"))]
    assert client.post("/photo/upload_tarot_image", files=files, data={"kind": "back"}).status_code == 401


# ---------------------------------------------------------------------------
# POST /photo/upload_calendar_image — illustration of a month's login-calendar theme
# ---------------------------------------------------------------------------

CAL_URL = "https://s3.twcstorage.ru/bucket/calendar_images/calendar_abc.webp"


def _post_calendar(client, content=None, content_type="image/png", headers=HEADERS):
    files = [("file", ("cal.png", io.BytesIO(content if content is not None else _png()), content_type))]
    return client.post("/photo/upload_calendar_image", files=files, headers=headers)


@patch("main.upload_file_to_s3", return_value=CAL_URL)
@patch("auth_http.requests.get")
def test_calendar_upload_returns_the_url(mock_auth, mock_s3, client):
    mock_auth.return_value = _auth(ADMIN)
    resp = _post_calendar(client)
    assert resp.status_code == 200 and resp.json() == {"image_url": CAL_URL}
    assert mock_s3.call_args.kwargs["subdirectory"] == "calendar_images"


@patch("auth_http.requests.get")
def test_calendar_upload_rejects_non_image_and_editor(mock_auth, client):
    mock_auth.return_value = _auth(ADMIN)
    assert _post_calendar(client, content=b"%PDF", content_type="application/pdf").status_code == 400
    mock_auth.return_value = _auth(EDITOR)
    assert _post_calendar(client).status_code == 403


def test_calendar_upload_without_token_is_401(client):
    assert _post_calendar(client, headers={}).status_code == 401
