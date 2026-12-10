from fastapi.testclient import TestClient

from router.server import create_app


def test_a_web_page_cannot_spend_the_keys():
    client = TestClient(create_app(router=None))
    response = client.post(
        "/v1/chat/completions", json={}, headers={"origin": "http://evil.example"}
    )
    assert response.status_code == 403
