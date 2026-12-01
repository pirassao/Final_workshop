from fastapi import APIRouter, Depends, HTTPException

from ..dependencies import get_case_client
from ..services.case_client import CaseClient, CaseServiceError, CaseServiceTimeout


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
