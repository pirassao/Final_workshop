from datetime import datetime, timezone
from uuid import uuid4


def create_initial_cases():
    """
    Return the initial synthetic case records.

    Calling this function again resets the dummy data.
    """

    return {
        "CASE-1001": {
            "case_reference": "CASE-1001",
            "title": "Leaking kitchen tap",
            "status": "repair_pending",
            "report": "The kitchen tap is leaking.",
            "observations": [
                "An inspection was carried out.",
                "The repair has not yet been confirmed as completed.",
            ],
            "appointment_date": None,
            "follow_ups": [],
        },
        "CASE-1002": {
            "case_reference": "CASE-1002",
            "title": "Damaged entrance door",
            "status": "reported",
            "report": "The entrance door does not close properly.",
            "observations": [],
            "appointment_date": None,
            "follow_ups": [
                {
                    "follow_up_id": str(uuid4()),
                    "case_reference": "CASE-1002",
                    "note": "Ask the repairs team for an update.",
                    "created_at": datetime.now(timezone.utc).isoformat(),
                }
            ],
        },
    }


cases = create_initial_cases()
