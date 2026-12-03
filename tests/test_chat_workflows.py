import uuid


def test_cancel_new_repair_report_does_not_create_case(assistant_client):
    unique_id = uuid.uuid4().hex[:8]

    title = f"Test repair {unique_id}"
    report = f"Automated test report for cancellation {unique_id}"

    # Record the existing case references.
    before_response = assistant_client.get("/cases")
    assert before_response.status_code == 200

    before_references = {
        case["case_reference"]
        for case in before_response.json()
    }

    # Ask the assistant to prepare a new repair report.
    prepare_response = assistant_client.post(
        "/chat",
        json={
            "message": (
                "Please prepare a new repair case. "
                f"Title: {title}. "
                f"Report: {report}. "
                "Do not save it yet."
            )
        },
    )

    assert prepare_response.status_code == 200

    preparation_reply = prepare_response.json()["reply"]

    # Verify that the assistant shows the exact proposed information.
    assert title in preparation_reply
    assert report in preparation_reply
    assert "confirm" in preparation_reply.lower()
    assert "cancel" in preparation_reply.lower()

    # Check that preparing the report did not create a case.
    pending_response = assistant_client.get("/cases")
    assert pending_response.status_code == 200

    pending_references = {
        case["case_reference"]
        for case in pending_response.json()
    }

    assert pending_references == before_references

    # Cancel the pending action.
    cancel_response = assistant_client.post(
        "/chat",
        json={"message": "cancel"},
    )

    assert cancel_response.status_code == 200
    assert "cancel" in cancel_response.json()["reply"].lower()

    # A subsequent confirmation must not create the discarded case.
    confirm_response = assistant_client.post(
        "/chat",
        json={"message": "confirm"},
    )

    assert confirm_response.status_code == 200
    assert "no action awaiting confirmation" in (
        confirm_response.json()["reply"].lower()
    )

    # Verify that the case list is still unchanged.
    after_response = assistant_client.get("/cases")
    assert after_response.status_code == 200

    after_references = {
        case["case_reference"]
        for case in after_response.json()
    }

    assert after_references == before_references


def test_confirm_new_repair_report_creates_exactly_one_case(assistant_client):
    unique_id = uuid.uuid4().hex[:8]

    title = f"Confirmed test repair {unique_id}"
    report = f"Confirmed automated report {unique_id}"

    # Record existing case references.
    before_response = assistant_client.get("/cases")
    assert before_response.status_code == 200

    before_references = {
        case["case_reference"]
        for case in before_response.json()
    }

    # Prepare the repair report.
    prepare_response = assistant_client.post(
        "/chat",
        json={
            "message": (
                f"Please create a repair case using these exact fields:\n"
                f"Title: {title}\n"
                f"Report: {report}"
            )
        },
    )

    assert prepare_response.status_code == 200

    preparation_reply = prepare_response.json()["reply"]

    assert title in preparation_reply
    assert report in preparation_reply
    assert "confirm" in preparation_reply.lower()

    # Verify that preparation has not created a case.
    pending_response = assistant_client.get("/cases")
    assert pending_response.status_code == 200

    pending_references = {
        case["case_reference"]
        for case in pending_response.json()
    }

    assert pending_references == before_references

    # Confirm the proposed write.
    confirm_response = assistant_client.post(
        "/chat",
        json={"message": "confirm"},
    )

    assert confirm_response.status_code == 200

    confirmation_reply = confirm_response.json()["reply"]

    assert "successfully saved" in confirmation_reply.lower()

    # Verify that exactly one new case exists.
    after_response = assistant_client.get("/cases")
    assert after_response.status_code == 200

    after_cases = after_response.json()

    after_references = {
        case["case_reference"]
        for case in after_cases
    }

    new_references = after_references - before_references

    assert len(new_references) == 1

    # Read the new record and verify its exact contents.
    new_reference = new_references.pop()

    saved_response = assistant_client.get(
        f"/cases/{new_reference}"
    )

    assert saved_response.status_code == 200

    saved_case = saved_response.json()

    assert saved_case["title"] == title
    assert saved_case["report"] == report
    assert saved_case["status"] == "reported"

    # A second confirmation must not create another case.
    second_confirm_response = assistant_client.post(
        "/chat",
        json={"message": "confirm"},
    )

    assert second_confirm_response.status_code == 200
    assert "no action awaiting confirmation" in (
        second_confirm_response.json()["reply"].lower()
    )

    final_response = assistant_client.get("/cases")
    assert final_response.status_code == 200

    final_references = {
        case["case_reference"]
        for case in final_response.json()
    }

    assert final_references == after_references


def test_confirm_follow_up_saves_exactly_one_note(assistant_client):
    unique_id = uuid.uuid4().hex[:8]
    note = f"Please check repair progress {unique_id}"

    # Find an existing case.
    cases_response = assistant_client.get("/cases")
    assert cases_response.status_code == 200
    case_reference = cases_response.json()[0]["case_reference"]

    # Record the notes that already exist.
    before_response = assistant_client.get(f"/cases/{case_reference}")
    assert before_response.status_code == 200
    before_ids = {
        item["follow_up_id"]
        for item in before_response.json()["follow_ups"]
    }

    # Ask the assistant to prepare the note.
    prepare_response = assistant_client.post(
        "/chat",
        json={
            "message": (
                f"Add a follow-up note to case {case_reference}: {note}"
            )
        },
    )
    assert prepare_response.status_code == 200
    preparation_reply = prepare_response.json()["reply"]
    assert case_reference in preparation_reply
    assert note in preparation_reply
    assert "confirm" in preparation_reply.lower()

    # Check that the note has not been saved yet.
    pending_response = assistant_client.get(f"/cases/{case_reference}")
    assert pending_response.status_code == 200
    pending_ids = {
        item["follow_up_id"]
        for item in pending_response.json()["follow_ups"]
    }
    assert pending_ids == before_ids

    # Confirm the write.
    confirm_response = assistant_client.post(
        "/chat",
        json={"message": "confirm"},
    )
    assert confirm_response.status_code == 200
    assert "successfully saved" in confirm_response.json()["reply"].lower()

    # Read the case back and verify exactly one new note.
    after_response = assistant_client.get(f"/cases/{case_reference}")
    assert after_response.status_code == 200
    saved_notes = after_response.json()["follow_ups"]

    new_notes = [
        item for item in saved_notes
        if item["follow_up_id"] not in before_ids
    ]

    assert len(new_notes) == 1
    assert new_notes[0]["note"] == note


def test_cancel_follow_up_does_not_save_note(assistant_client):
    unique_id = uuid.uuid4().hex[:8]
    note = f"Cancelled test note {unique_id}"

    # Find an existing case.
    cases_response = assistant_client.get("/cases")
    assert cases_response.status_code == 200
    case_reference = cases_response.json()[0]["case_reference"]

    # Capture existing follow-up IDs.
    before_response = assistant_client.get(f"/cases/{case_reference}")
    assert before_response.status_code == 200
    before_ids = {
        item["follow_up_id"]
        for item in before_response.json()["follow_ups"]
    }

    # Prepare the note.
    prepare_response = assistant_client.post(
        "/chat",
        json={
            "message": (
                f"Add a follow-up note to case {case_reference}: {note}"
            )
        },
    )
    assert prepare_response.status_code == 200
    assert note in prepare_response.json()["reply"]

    # Cancel the pending action.
    cancel_response = assistant_client.post(
        "/chat",
        json={"message": "cancel"},
    )
    assert cancel_response.status_code == 200
    assert "cancel" in cancel_response.json()["reply"].lower()

    # Verify that no note was saved.
    after_response = assistant_client.get(f"/cases/{case_reference}")
    assert after_response.status_code == 200
    after_ids = {
        item["follow_up_id"]
        for item in after_response.json()["follow_ups"]
    }

    assert after_ids == before_ids



def test_status_check_uses_case_reference_from_follow_up_message(assistant_client):
    first_response = assistant_client.post(
        "/chat",
        json={
            "message": "Can you check the status of a repair?"
        },
    )

    assert first_response.status_code == 200
    first_reply = first_response.json()["reply"]

    assert "case reference" in first_reply.lower()

    # The same HTTP client must retain the chat_id cookie.
    assert "chat_id" in assistant_client.cookies

    second_response = assistant_client.post(
        "/chat",
        json={"message": "CASE-1001"},
    )

    assert second_response.status_code == 200
    second_reply = second_response.json()["reply"]

    assert "CASE-1001" in second_reply
    assert "Leaking kitchen tap" in second_reply
    assert "repair_pending" in second_reply
    assert "does not by itself confirm" in second_reply.lower()


def test_new_repair_collects_missing_fields_before_confirmation(assistant_client):
    unique_id = uuid.uuid4().hex[:8]

    title = f"Multi-turn repair {unique_id}"
    report = f"Water is leaking from the bathroom ceiling {unique_id}"

    # Record existing cases before starting.
    before_response = assistant_client.get("/cases")
    assert before_response.status_code == 200

    before_references = {
        case["case_reference"]
        for case in before_response.json()
    }

    # First message: ask to report a repair without supplying its fields.
    first_response = assistant_client.post(
        "/chat",
        json={"message": "I need to report a new repair."},
    )

    assert first_response.status_code == 200
    assert "chat_id" in assistant_client.cookies

    first_reply = first_response.json()["reply"]
    assert "description" in first_reply.lower() or "report" in first_reply.lower()

    # Second message: provide the repair description.
    report_response = assistant_client.post(
        "/chat",
        json={"message": report},
    )

    assert report_response.status_code == 200
    report_reply = report_response.json()["reply"]

    assert "title" in report_reply.lower()

    # Third message: provide the title.
    title_response = assistant_client.post(
        "/chat",
        json={"message": title},
    )

    assert title_response.status_code == 200
    preparation_reply = title_response.json()["reply"]

    # Verify that the exact information is presented for confirmation.
    assert title in preparation_reply
    assert report in preparation_reply
    assert "confirm" in preparation_reply.lower()

    # The case must not exist while confirmation is pending.
    pending_response = assistant_client.get("/cases")
    assert pending_response.status_code == 200

    pending_references = {
        case["case_reference"]
        for case in pending_response.json()
    }

    assert pending_references == before_references

    # Confirm the proposed write.
    confirm_response = assistant_client.post(
        "/chat",
        json={"message": "confirm"},
    )

    assert confirm_response.status_code == 200
    confirmation_reply = confirm_response.json()["reply"]

    assert "successfully saved" in confirmation_reply.lower()

    # Verify exactly one new case was created.
    after_response = assistant_client.get("/cases")
    assert after_response.status_code == 200

    after_references = {
        case["case_reference"]
        for case in after_response.json()
    }

    new_references = after_references - before_references
    assert len(new_references) == 1

    # Read the saved record back and verify its contents.
    new_reference = new_references.pop()

    saved_response = assistant_client.get(
        f"/cases/{new_reference}"
    )

    assert saved_response.status_code == 200

    saved_case = saved_response.json()

    assert saved_case["title"] == title
    assert saved_case["report"] == report
    assert saved_case["status"] == "reported"