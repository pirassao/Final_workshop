
def test_cases_endpoint_returns_case_list(assistant_client):
    response = assistant_client.get("/cases")

    assert response.status_code == 200

    cases = response.json()
    assert isinstance(cases, list)
    assert len(cases) > 0

    for case in cases:
        assert "case_reference" in case
        assert "title" in case
        assert "status" in case



def test_case_details_include_repair_information(assistant_client):
    response = assistant_client.get("/cases/CASE-1001")

    assert response.status_code == 200

    case = response.json()

    assert case["case_reference"] == "CASE-1001"
    assert case["status"] == "repair_pending"
    assert isinstance(case["observations"], list)
    assert isinstance(case["follow_ups"], list)

    observations = " ".join(case["observations"]).lower()

    assert "inspection" in observations
    assert "not yet been confirmed as completed" in observations



def test_unknown_case_returns_404(assistant_client):
    response = assistant_client.get("/cases/CASE-DOES-NOT-EXIST")

    assert response.status_code == 404
    assert response.json()["detail"] == "Case not found."
