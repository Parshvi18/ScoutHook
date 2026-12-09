from typing import Literal
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

Track = Literal['self_serve', 'team_collab', 'enterprise']

class Signup(BaseModel):
    model_config = ConfigDict(extra='forbid')
    user_id: str = Field(min_length=1, max_length=200)
    email: EmailStr

    @field_validator('user_id')
    @classmethod
    def valid_id(cls, value: str) -> str:
        if not value.strip():
            raise ValueError('user_id cannot be blank')
        return value

class Enrichment(BaseModel):
    model_config = ConfigDict(extra='forbid')
    category: str = Field(min_length=1, max_length=200)
    icp_fit_score: int = Field(ge=1, le=10, strict=True)
    recommended_track: Track
    pain_points: list[str] = Field(min_length=2, max_length=2)
    one_line_summary: str = Field(min_length=1, max_length=500)

class LocalEnrichment(Enrichment):
    evidence_keywords: list[str] = Field(default_factory=list)
