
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
        system_prompt: str = "You are a helpful assistant.",
    ) -> str:
        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {
                        "role": "system",
                        "content": system_prompt,
                    },
                    {
                        "role": "user",
                        "content": prompt,
                    },
                ],
            )

        except OpenAIError as exc:
            raise RuntimeError(
                f"LLM request failed: {exc}"
            ) from exc

        content = response.choices[0].message.content

        if not content:
            raise RuntimeError("The LLM returned an empty response.")

        return content.strip()

    def close(self):
        self.client.close()
