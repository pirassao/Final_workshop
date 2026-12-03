
import sys

import httpx
from .config import ASSISTANT_API_URL


USER_COLOR = "\033[96m"
ASSISTANT_COLOR = "\033[92m"
RESET_COLOR = "\033[0m"


def _speaker_label(name: str, color: str) -> str:
    if not sys.stdout.isatty():
        return f"{name}: "
    return f"{color}{name}{RESET_COLOR}: "


def main():
    print("\nHousing Repairs Assistant")
    print("Type your messages below.")
    print("Type 'exit' or 'quit' to leave.\n")

    # A single client preserves cookies between requests.
    with httpx.Client(
        base_url=ASSISTANT_API_URL,
        timeout=30.0,
    ) as client:

        # Check that the assistant API is available.
        try:
            response = client.get("/health")
            response.raise_for_status()
        except httpx.RequestError:
            print("Cannot connect to the assistant API.")
            print(f"Please check that the server is running at {ASSISTANT_API_URL}.")
            return

        print("Connected. How can I help?\n")

        while True:
            try:
                message = input(
                    _speaker_label("You", USER_COLOR)
                ).strip()
            except (KeyboardInterrupt, EOFError):
                print("\nGoodbye.")
                break

            if not message:
                continue

            if message.lower() in {"exit", "quit"}:
                print("Goodbye.")
                break

            try:
                response = client.post(
                    "/chat",
                    json={"message": message},
                )
                response.raise_for_status()

                data = response.json()
                print(
                    f"\n{_speaker_label('Assistant', ASSISTANT_COLOR)}"
                    f"{data['reply']}\n"
                )

                # Citations will become useful when policy retrieval
                # is connected.
                citations = data.get("citations", [])

                for citation in citations:
                    print(
                        f"Source: {citation['document_id']}, "
                        f"page {citation['page']}"
                    )

            except httpx.RequestError:
                print(
                    f"\n{_speaker_label('Assistant', ASSISTANT_COLOR)}"
                    "I could not reach the assistant API."
                )
                print("Please check the server connection.\n")

            except httpx.HTTPStatusError as exc:
                print(
                    f"\n{_speaker_label('Assistant', ASSISTANT_COLOR)}"
                    "The API returned an error "
                    f"(HTTP {exc.response.status_code}).\n"
                )


if __name__ == "__main__":
    main()
