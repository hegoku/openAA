import json
import os
import sys
from importlib import import_module
from importlib.util import module_from_spec, spec_from_file_location
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Union

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.rate_limiters import InMemoryRateLimiter

from .config import (
    ProviderDefinitionConfig,
    ProviderProfileConfig,
    ProvidersConfig,
    RateLimiterConfig,
    RoleSelectionConfig,
)

ModelBuilder = Callable[..., BaseChatModel]

BUILTIN_PROVIDER_TARGETS: Dict[str, str] = {
    "openai": "langchain_openai:ChatOpenAI",
    "google": "langchain_google_genai:ChatGoogleGenerativeAI"
}


class ProviderConfigError(ValueError):
    pass


@dataclass(frozen=True)
class ResolvedModels:
    planner: BaseChatModel
    executor: BaseChatModel
    planner_profile: str
    executor_profile: str
    planner_provider: str
    executor_provider: str
    planner_model: str
    executor_model: str


class ModelProviderManager:
    def __init__(self, config: ProvidersConfig, config_path: Optional[Path] = None):
        self.config = config
        self.config_path = config_path

        if self.config.version != 1:
            raise ProviderConfigError(f"Unsupported providers.json version: {self.config.version}")

    @classmethod
    def from_file(cls, path: Optional[str] = None) -> "ModelProviderManager":
        config_path = Path(path or os.getenv("AGENT_PROVIDERS_FILE", "providers.json"))
        if not config_path.exists():
            raise ProviderConfigError(f"Provider config file not found: {config_path}")

        with config_path.open("r", encoding="utf-8") as handle:
            raw_config = json.load(handle)

        config = ProvidersConfig.model_validate(raw_config)
        return cls(config=config, config_path=config_path)

    def create_models(
        self,
        entrypoint: str,
        profile_override: Optional[str] = None,
        provider_override: Optional[str] = None,
        model_override: Optional[str] = None,
    ) -> ResolvedModels:
        selected_profiles = self._resolve_role_selection(entrypoint=entrypoint, profile_override=profile_override)
        rate_limiter_cache: Dict[str, InMemoryRateLimiter] = {}

        planner_profile = self._resolve_profile_overrides(
            profile_name=selected_profiles.planner,
            provider_override=provider_override,
            model_override=model_override,
        )
        executor_profile = self._resolve_profile_overrides(
            profile_name=selected_profiles.executor,
            provider_override=provider_override,
            model_override=model_override,
        )

        planner_model = self._build_model(planner_profile, rate_limiter_cache)
        executor_model = self._build_model(executor_profile, rate_limiter_cache)

        return ResolvedModels(
            planner=planner_model,
            executor=executor_model,
            planner_profile=selected_profiles.planner,
            executor_profile=selected_profiles.executor,
            planner_provider=planner_profile.provider,
            executor_provider=executor_profile.provider,
            planner_model=planner_profile.model,
            executor_model=executor_profile.model,
        )

    def _resolve_role_selection(self, entrypoint: str, profile_override: Optional[str]) -> RoleSelectionConfig:
        if profile_override:
            self._get_profile(profile_override)
            return RoleSelectionConfig(planner=profile_override, executor=profile_override)

        selected = self.config.entrypoints.get(entrypoint)
        if selected:
            self._get_profile(selected.planner)
            self._get_profile(selected.executor)
            return selected

        if self.config.default_profile:
            self._get_profile(self.config.default_profile)
            return RoleSelectionConfig(
                planner=self.config.default_profile,
                executor=self.config.default_profile,
            )

        raise ProviderConfigError(
            f"No model profile configured for entrypoint '{entrypoint}' and no default_profile defined."
        )

    def _build_model(
        self,
        profile: ProviderProfileConfig,
        rate_limiter_cache: Dict[str, InMemoryRateLimiter],
    ) -> BaseChatModel:
        provider_definition = self._get_provider_definition(profile.provider)
        builder = self._resolve_builder(provider_definition)

        model_kwargs = dict(provider_definition.init)
        model_kwargs.update(profile.settings)
        model_kwargs.update(self._resolve_env_bindings(profile))
        model_kwargs[provider_definition.model_arg] = profile.model

        if profile.rate_limiter:
            model_kwargs["rate_limiter"] = self._get_or_create_rate_limiter(
                profile_key=self._profile_cache_key(profile),
                config=profile.rate_limiter,
                cache=rate_limiter_cache,
            )

        model = builder(**model_kwargs)
        if not isinstance(model, BaseChatModel):
            raise ProviderConfigError(
                f"Provider '{profile.provider}' returned '{type(model).__name__}', expected BaseChatModel."
            )
        return model

    def _resolve_builder(self, provider_definition: ProviderDefinitionConfig) -> ModelBuilder:
        extra_paths = [self._resolve_path(path) for path in provider_definition.python_path]
        original_sys_path = list(sys.path)
        for path in reversed(extra_paths):
            resolved = str(path)
            if resolved not in sys.path:
                sys.path.insert(0, resolved)

        try:
            builder = self._load_target(provider_definition.target)
        finally:
            sys.path[:] = original_sys_path

        if not callable(builder):
            raise ProviderConfigError(
                f"Provider target '{provider_definition.target}' is not callable."
            )
        return builder

    def _load_target(self, target: str) -> Union[ModelBuilder, str]:
        if ":" in target:
            module_ref, attr_name = target.split(":", 1)
        else:
            module_ref, _, attr_name = target.rpartition(".")

        if not module_ref or not attr_name:
            raise ProviderConfigError(
                f"Invalid provider target '{target}'. Use 'package.module:Class' or '/path/file.py:Class'."
            )

        potential_path = self._resolve_path(module_ref)
        if potential_path.suffix == ".py" and potential_path.exists():
            module_name = f"_agent_provider_{abs(hash(potential_path))}"
            spec = spec_from_file_location(module_name, potential_path)
            if spec is None or spec.loader is None:
                raise ProviderConfigError(f"Failed to load provider module from '{potential_path}'.")
            module = module_from_spec(spec)
            spec.loader.exec_module(module)
        else:
            module = import_module(module_ref)

        builder = getattr(module, attr_name, None)
        if builder is None:
            raise ProviderConfigError(f"Target '{target}' does not expose '{attr_name}'.")
        return builder

    def _get_or_create_rate_limiter(
        self,
        profile_key: str,
        config: RateLimiterConfig,
        cache: Dict[str, InMemoryRateLimiter],
    ) -> InMemoryRateLimiter:
        if profile_key not in cache:
            cache[profile_key] = InMemoryRateLimiter(
                requests_per_second=config.requests_per_second,
                check_every_n_seconds=config.check_every_n_seconds,
                max_bucket_size=config.max_bucket_size,
            )
        return cache[profile_key]

    def _resolve_env_bindings(self, profile: ProviderProfileConfig) -> Dict[str, str]:
        resolved_values = {}
        for field_name, env_var in profile.env.items():
            value = os.getenv(env_var)
            if value is None:
                raise ProviderConfigError(
                    f"Missing env var '{env_var}' required by provider '{profile.provider}' model '{profile.model}'."
                )
            resolved_values[field_name] = value
        return resolved_values

    def _resolve_profile_overrides(
        self,
        profile_name: str,
        provider_override: Optional[str],
        model_override: Optional[str],
    ) -> ProviderProfileConfig:
        profile = self._get_profile(profile_name)
        updates = {}

        if provider_override:
            self._get_provider_definition(provider_override)
            updates["provider"] = provider_override
        if model_override:
            updates["model"] = model_override

        if not updates:
            return profile
        return profile.model_copy(update=updates)

    def _get_provider_definition(self, provider_name: str) -> ProviderDefinitionConfig:
        provider = self.config.providers.get(provider_name)
        if provider:
            return provider

        builtin_target = BUILTIN_PROVIDER_TARGETS.get(provider_name)
        if builtin_target:
            return ProviderDefinitionConfig(target=builtin_target)

        available = sorted(set(self.config.providers) | set(BUILTIN_PROVIDER_TARGETS))
        raise ProviderConfigError(
            f"Unknown provider '{provider_name}'. Available providers: {', '.join(available)}"
        )

    def _get_profile(self, profile_name: str) -> ProviderProfileConfig:
        profile = self.config.profiles.get(profile_name)
        if profile is None:
            raise ProviderConfigError(f"Unknown provider profile '{profile_name}'.")
        return profile

    def _resolve_path(self, raw_path: str) -> Path:
        path = Path(raw_path).expanduser()
        if path.is_absolute():
            return path
        if self.config_path is not None:
            return (self.config_path.parent / path).resolve()
        return path.resolve()

    def _profile_cache_key(self, profile: ProviderProfileConfig) -> str:
        return json.dumps(
            {
                "provider": profile.provider,
                "model": profile.model,
                "settings": profile.settings,
                "env": profile.env,
            },
            sort_keys=True,
        )
