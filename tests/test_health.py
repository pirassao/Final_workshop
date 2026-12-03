def test_health_endpoint_returns_200(assistant_client):
    response = assistant_client.get("/health")

    assert response.status_code == 200
