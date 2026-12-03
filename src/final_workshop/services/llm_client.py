import json
from collections.abc import Mapping, Sequence

from openai import OpenAI, OpenAIError
from .. import config


class LLMClient:
    def __init__(self):
        if not config.LLM_API_KEY:
            raise RuntimeError(
                "No LLM API key configured. "
                "Check OPENROUTER_API_KEY in .env."
            )

        self.model = config.LLM_MODEL
        self.client = OpenAI(
            api_key=config.LLM_API_KEY,
            base_url=config.LLM_BASE_URL,
            timeout=45.0,
            max_retries=0,
        )

    def generate(
        self,
        prompt: str,
        system_prompt: str,
        conversation_history: Sequence[Mapping[str, str]] | None = None,
    ) -> str:
        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=self._messages(
                    prompt,
                    system_prompt,
                    conversation_history,
                ),
            )
        except OpenAIError as exc:
            raise RuntimeError(f"LLM request failed: {exc}") from exc

        content = response.choices[0].message.content
        if not content:
            raise RuntimeError("The LLM returned an empty response.")

        return content.strip()

    def generate_json(
        self,
        prompt: str,
        schema_name: str,
        schema: dict,
        system_prompt: str,
        conversation_history: Sequence[Mapping[str, str]] | None = None,
    ) -> dict:
        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=self._messages(
                    prompt,
                    system_prompt,
                    conversation_history,
                ),
                response_format={
                    "type": "json_schema",
                    "json_schema": {
                        "name": schema_name,
                        "strict": True,
                        "schema": schema,
                    },
                },
            )
        except OpenAIError as exc:
            raise RuntimeError(
                f"Structured LLM request failed: {exc}"
            ) from exc

        message = response.choices[0].message

        if message.refusal:
            raise RuntimeError("The LLM refused the request.")

        if not message.content:
            raise RuntimeError("The LLM returned an empty response.")

        try:
            result = json.loads(message.content)
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                "The LLM returned invalid JSON."
            ) from exc

        if not isinstance(result, dict):
            raise RuntimeError("The LLM response must be a JSON object.")

        return result

    @staticmethod
    def _messages(
        prompt: str,
        system_prompt: str,
        conversation_history: Sequence[Mapping[str, str]] | None,
    ) -> list[dict[str, str]]:
        return [
            {"role": "system", "content": system_prompt},
            *[
                {"role": message["role"], "content": message["content"]}
                for message in (conversation_history or [])
            ],
            {"role": "user", "content": prompt},
        ]

    def close(self):
        self.client.close()
