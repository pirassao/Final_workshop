
import os

import httpx
import pytest


@pytest.fixture
def assistant_client():
    base_url = os.getenv(
        "ASSISTANT_API_URL",
        "http://127.0.0.1:8000",
    )

    with httpx.Client(
        base_url=base_url,
        timeout=30.0,
    ) as client:
        yield client
