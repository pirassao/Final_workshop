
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



def test_create_case_rejects_empty_fields(assistant_client):
    response = assistant_client.post(
        "/cases",
        json={
            "title": "   ",
            "report": "   ",
        },
    )

    assert response.status_code == 422



import uuid


def test_create_case_persists_record(assistant_client):
    unique_id = uuid.uuid4().hex[:8]

    title = f"Automated test repair {unique_id}"
    report = f"Test report for automated verification {unique_id}"

    create_response = assistant_client.post(
        "/cases",
        json={
            "title": title,
            "report": report,
        },
    )

    assert create_response.status_code == 201

    created_case = create_response.json()

    assert created_case["title"] == title
    assert created_case["report"] == report
    assert created_case["status"] == "reported"

    case_reference = created_case["case_reference"]

    # Verify persistence by retrieving the record independently.
    read_response = assistant_client.get(
        f"/cases/{case_reference}"
    )

    assert read_response.status_code == 200

    saved_case = read_response.json()

    assert saved_case["case_reference"] == case_reference
    assert saved_case["title"] == title
    assert saved_case["report"] == report



def test_add_follow_up_rejects_empty_note(assistant_client):
    response = assistant_client.post(
        "/cases/CASE-1001/follow-ups",
        json={"note": "   "},
    )

    assert response.status_code == 422



def test_add_follow_up_persists_note(assistant_client):
    import uuid

    unique_id = uuid.uuid4().hex[:8]
    note = f"Automated test follow-up {unique_id}"

    # Add the note to an existing case.
    create_response = assistant_client.post(
        "/cases/CASE-1001/follow-ups",
        json={"note": note},
    )

    assert create_response.status_code == 201

    created_follow_up = create_response.json()

    assert created_follow_up["case_reference"] == "CASE-1001"
    assert created_follow_up["note"] == note
    assert "follow_up_id" in created_follow_up

    follow_up_id = created_follow_up["follow_up_id"]

    # Read the case independently to verify persistence.
    read_response = assistant_client.get("/cases/CASE-1001")

    assert read_response.status_code == 200

    saved_case = read_response.json()

    saved_follow_ups = saved_case["follow_ups"]

    matching_notes = [
        item for item in saved_follow_ups
        if item["follow_up_id"] == follow_up_id
    ]

    assert len(matching_notes) == 1
    assert matching_notes[0]["note"] == note


def test_cases_endpoint_returns_503_when_service_unavailable(monkeypatch):
    from fastapi.testclient import TestClient

    from final_workshop.serve import app
    from final_workshop.services.case_client import (
        CaseClient,
        CaseServiceError,
    )

    def simulate_unavailable_service(self):
        raise CaseServiceError(
            "Case data is currently unavailable.",
            status_code=503,
        )

    monkeypatch.setattr(
        CaseClient,
        "list_cases",
        simulate_unavailable_service,
    )

    with TestClient(app) as client:
        response = client.get("/cases")

    assert response.status_code == 503
    assert "unavailable" in response.json()["detail"].lower()