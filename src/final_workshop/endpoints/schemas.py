from pydantic import BaseModel, Field, field_validator


class CreateCaseRequest(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    report: str = Field(min_length=1, max_length=2000)

    @field_validator("title", "report")
    @classmethod
    def trim_and_validate(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("This field cannot be empty.")
        return value


class AddFollowUpRequest(BaseModel):
    note: str = Field(min_length=1, max_length=1000)

    @field_validator("note")
    @classmethod
    def trim_and_validate(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("The note cannot be empty.")
        return value
