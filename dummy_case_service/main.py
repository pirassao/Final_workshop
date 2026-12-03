
import os
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field, field_validator

from .data import cases


app = FastAPI(
    title="Dummy Latentia Case Service",
    description="Synthetic case service for development and testing",
    version="1.0.0",
)

# Development token. Replace through an environment variable when needed.
API_TOKEN = os.getenv("CASE_SERVICE_TOKEN", "development-token")


# --------------------------------------------------
# Authentication and availability
# --------------------------------------------------

def check_auth(authorization: str | None):
    expected = f"Bearer {API_TOKEN}"

    if authorization != expected:
        raise HTTPException(
            status_code=401,
            detail="Missing or invalid token",
        )


def check_availability():
    unavailable = os.getenv(
        "DUMMY_CASE_SERVICE_UNAVAILABLE", "false"
    ).lower() == "true"

    if unavailable:
        raise HTTPException(
            status_code=503,
            detail="Case data is currently unavailable",
        )


# --------------------------------------------------
# Request models
# --------------------------------------------------

class CreateCaseRequest(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    report: str = Field(min_length=1, max_length=2000)

    @field_validator("title", "report")
    @classmethod
    def trim_text(cls, value: str):
        return value.strip()


class FollowUpRequest(BaseModel):
    note: str = Field(min_length=1, max_length=1000)

    @field_validator("note")
    @classmethod
    def trim_note(cls, value: str):
        return value.strip()


# --------------------------------------------------
# GET /cases
# --------------------------------------------------

@app.get("/cases")
def list_cases(
    authorization: str | None = Header(default=None),
):
    check_auth(authorization)
    check_availability()

    return [
        {
            "case_reference": case["case_reference"],
            "title": case["title"],
            "status": case["status"],
        }
        for case in cases.values()
    ]


# --------------------------------------------------
# GET /cases/{case_reference}
# --------------------------------------------------

@app.get("/cases/{case_reference}")
def get_case(
    case_reference: str,
    authorization: str | None = Header(default=None),
):
    check_auth(authorization)
    check_availability()

    case = cases.get(case_reference)

    if case is None:
        raise HTTPException(
            status_code=404,
            detail="Unknown case reference",
        )

    return case


# --------------------------------------------------
# POST /cases
# --------------------------------------------------

@app.post("/cases", status_code=201)
def create_case(
    request: CreateCaseRequest,
    authorization: str | None = Header(default=None),
):
    check_auth(authorization)
    check_availability()

    title = request.title
    report = request.report

    if not title or len(title) > 120:
        raise HTTPException(
            status_code=422,
            detail="Title must contain 1-120 characters after trimming",
        )

    if not report or len(report) > 2000:
        raise HTTPException(
            status_code=422,
            detail="Report must contain 1-2000 characters after trimming",
        )

    case_reference = str(uuid4())

    case = {
        "case_reference": case_reference,
        "title": title,
        "status": "reported",
        "report": report,
        "observations": [],
        "appointment_date": None,
        "follow_ups": [],
    }

    cases[case_reference] = case

    return case


# --------------------------------------------------
# POST /cases/{case_reference}/follow-ups
# --------------------------------------------------

@app.post("/cases/{case_reference}/follow-ups", status_code=201)
def add_follow_up(
    case_reference: str,
    request: FollowUpRequest,
    authorization: str | None = Header(default=None),
):
    check_auth(authorization)
    check_availability()

    case = cases.get(case_reference)

    if case is None:
        raise HTTPException(
            status_code=404,
            detail="Unknown case reference",
        )

    note = request.note

    if not note or len(note) > 1000:
        raise HTTPException(
            status_code=422,
            detail="Note must contain 1-1000 characters after trimming",
        )

    follow_up = {
        "follow_up_id": str(uuid4()),
        "case_reference": case_reference,
        "note": note,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }

    case["follow_ups"].append(follow_up)

    return follow_up
