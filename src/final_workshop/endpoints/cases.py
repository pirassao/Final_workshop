from fastapi import APIRouter, Depends, HTTPException

from ..dependencies import get_case_client
from ..services.case_client import CaseClient, CaseServiceError, CaseServiceTimeout
from .schemas import AddFollowUpRequest, CreateCaseRequest

router = APIRouter()


@router.get("/cases")
def list_cases(
    case_client: CaseClient = Depends(get_case_client),
):
    try:
        return case_client.list_cases()

    except CaseServiceTimeout:
        raise HTTPException(
            status_code=503,
            detail="The case service did not respond in time.",
        )

    except CaseServiceError:
        raise HTTPException(
            status_code=503,
            detail="The case service is currently unavailable.",
        )


@router.get("/cases/{case_reference}")
def get_case(
    case_reference: str,
    case_client: CaseClient = Depends(get_case_client),
):
    try:
        return case_client.get_case(case_reference)

    except CaseServiceTimeout:
        raise HTTPException(
            status_code=503,
            detail="The case service did not respond in time.",
        )

    except CaseServiceError as exc:
        if exc.status_code == 404:
            raise HTTPException(
                status_code=404,
                detail="Case not found.",
            )

        raise HTTPException(
            status_code=503,
            detail="The case service is currently unavailable.",
        )


@router.post("/cases", status_code=201)
def create_case(
    request: CreateCaseRequest,
    case_client: CaseClient = Depends(get_case_client),
):
    try:
        return case_client.create_case(
            title=request.title,
            report=request.report,
        )

    except CaseServiceTimeout:
        raise HTTPException(
            status_code=503,
            detail=(
                "The case creation request timed out. "
                "Check the case records before attempting another write."
            ),
        )

    except CaseServiceError as exc:
        if exc.status_code == 422:
            raise HTTPException(status_code=422, detail=str(exc))

        raise HTTPException(
            status_code=503,
            detail="The case service is currently unavailable.",
        )


@router.post("/cases/{case_reference}/follow-ups", status_code=201)
def add_follow_up(
    case_reference: str,
    request: AddFollowUpRequest,
    case_client: CaseClient = Depends(get_case_client),
):
    try:
        return case_client.add_follow_up(
            case_reference=case_reference,
            note=request.note,
        )

    except CaseServiceTimeout:
        raise HTTPException(
            status_code=503,
            detail=(
                "The follow-up request timed out. "
                "Check the case record before attempting another write."
            ),
        )

    except CaseServiceError as exc:
        if exc.status_code == 404:
            raise HTTPException(
                status_code=404,
                detail="Case not found.",
            )

        if exc.status_code == 422:
            raise HTTPException(status_code=422, detail=str(exc))

        raise HTTPException(
            status_code=503,
            detail="The case service is currently unavailable.",
        )
