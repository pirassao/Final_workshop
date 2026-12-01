import os
from typing import Any

import httpx

# Importing config loads the project's .env file.
from .. import config  # noqa: F401


class CaseServiceError(Exception):
    """Base error for problems returned by the case service."""

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class CaseServiceTimeout(Exception):
    """A request timed out; a write may nevertheless have succeeded."""

    def __init__(self, message: str, write_may_have_succeeded: bool):
        super().__init__(message)
        self.write_may_have_succeeded = write_may_have_succeeded

class CaseClient:
    def __init__(self):
        self.base_url = os.getenv("CASE_SERVICE_URL")
        self.token = os.getenv("CASE_SERVICE_TOKEN")

        headers = {
            "Content-Type": "application/json",
        }

        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"

        self.client = httpx.Client(
            headers=headers,
            timeout=10.0,
        )

    def close(self):
        self.client.close()

    def list_cases(self) -> list[dict[str, Any]]:
        return self._request("GET", "/cases")

    def get_case(self, case_reference: str) -> dict[str, Any]:
        return self._request("GET", f"/cases/{case_reference}")

    def create_case(self, title: str, report: str) -> dict[str, Any]:
        return self._request(
            "POST",
            "/cases",
            json={
                "title": title,
                "report": report,
            },
        )

    def add_follow_up(
        self,
        case_reference: str,
        note: str,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/cases/{case_reference}/follow-ups",
            json={"note": note},
        )

    def _request(
        self,
        method: str,
        path: str,
        **kwargs,
    ) -> Any:

        if not self.base_url:
            raise CaseServiceError("Case service URL is not configured.")

        if not self.token:
            raise CaseServiceError("Case service token is not configured.")

        try:
            response = self.client.request(
                method,
                f"{self.base_url.rstrip('/')}{path}",
                **kwargs,
                )

        except httpx.TimeoutException as exc:
            is_write = method.upper() != "GET"
            message = (
                "The case service request timed out. "
                "Do not retry a write automatically. "
                "Read the case data first to check whether it succeeded."
            )
            raise CaseServiceTimeout(
                message,
                write_may_have_succeeded=is_write,
            ) from exc

        except httpx.RequestError as exc:
            is_write = method.upper() != "GET"
            message = (
                "Could not communicate with the case service. "
                "If this was a write, check the stored records before retrying."
            )
            raise CaseServiceTimeout(
                message,
                write_may_have_succeeded=is_write,
            ) from exc

        if response.status_code == 401:
            raise CaseServiceError(
                "Case service authentication failed.",
                status_code=401,
            )

        if response.status_code == 404:
            raise CaseServiceError(
                "The requested case was not found.",
                status_code=404,
            )

        if response.status_code == 422:
            raise CaseServiceError(
                f"The case service rejected the request: {response.text}",
                status_code=422,
            )

        if response.status_code == 503:
            raise CaseServiceError(
                "Case data is currently unavailable. This does not mean the case is missing.",
                status_code=503,
            )

        if response.is_error:
            raise CaseServiceError(
                f"Case service returned HTTP {response.status_code}: {response.text}",
                status_code=response.status_code,
            )

        return response.json()
