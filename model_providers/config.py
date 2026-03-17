from typing import Any, Dict, List, Optional

from pydantic import AliasChoices, BaseModel, ConfigDict, Field


class ProviderDefinitionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: str
    model_arg: str = "model"
    init: Dict[str, Any] = Field(default_factory=dict)
    python_path: List[str] = Field(default_factory=list)


class RateLimiterConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    requests_per_second: float
    check_every_n_seconds: float
    max_bucket_size: int


class ProviderProfileConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str
    model: str
    settings: Dict[str, Any] = Field(default_factory=dict)
    env: Dict[str, str] = Field(
        default_factory=dict,
        validation_alias=AliasChoices("env", "credentials_env"),
    )
    rate_limiter: Optional[RateLimiterConfig] = None


class RoleSelectionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    planner: str
    executor: str


class ProvidersConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = 1
    default_profile: Optional[str] = None
    entrypoints: Dict[str, RoleSelectionConfig] = Field(default_factory=dict)
    providers: Dict[str, ProviderDefinitionConfig] = Field(default_factory=dict)
    profiles: Dict[str, ProviderProfileConfig]
