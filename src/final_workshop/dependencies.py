from fastapi import Request

from .services.case_client import CaseClient


def get_case_client(request: Request) -> CaseClient:
    return request.app.state.case_client
