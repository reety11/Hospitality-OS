from fastapi.testclient import TestClient

from hospo_dash_api.app import create_app


def test_v1_version_has_expected_shape() -> None:
    client = TestClient(create_app())
    resp = client.get("/v1/version")

    assert resp.status_code == 200
    body = resp.json()
    assert set(body.keys()) == {"git_sha", "build_time"}
    assert isinstance(body["git_sha"], str)
    assert isinstance(body["build_time"], str)
