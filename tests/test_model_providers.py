import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from model_providers import ProviderConfigError
from model_providers.manager import BUILTIN_PROVIDER_TARGETS, ModelProviderManager


class DummyModel(BaseChatModel):
    captured_kwargs: dict = {}

    def __init__(self, **kwargs):
        super().__init__()
        object.__setattr__(self, "captured_kwargs", kwargs)

    @property
    def _llm_type(self) -> str:
        return "dummy"

    @property
    def _identifying_params(self):
        return {"model": self.captured_kwargs.get("model")}

    def _generate(
        self,
        messages: list[BaseMessage],
        stop=None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs,
    ) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="ok"))])


def test_model_provider_manager_uses_entrypoint_profiles_and_shared_rate_limiter(tmp_path, monkeypatch):
    config_path = tmp_path / "providers.json"
    config_path.write_text(
        json.dumps(
            {
                "version": 1,
                "default_profile": "default",
                "entrypoints": {
                    "main": {
                        "planner": "default",
                        "executor": "default",
                    }
                },
                "providers": {
                    "dummy": {
                        "target": "tests.test_model_providers:DummyModel",
                        "init": {
                            "seed": 7,
                        },
                    }
                },
                "profiles": {
                    "default": {
                        "provider": "dummy",
                        "model": "test-model",
                        "settings": {
                            "temperature": 0.2,
                            "max_retries": 5,
                        },
                        "credentials_env": {
                            "api_key": "TEST_API_KEY",
                        },
                        "rate_limiter": {
                            "requests_per_second": 2.0,
                            "check_every_n_seconds": 0.25,
                            "max_bucket_size": 3,
                        },
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setenv("TEST_API_KEY", "secret-value")

    manager = ModelProviderManager.from_file(str(config_path))
    resolved = manager.create_models(entrypoint="main")

    assert type(resolved.planner).__name__ == "DummyModel"
    assert type(resolved.executor).__name__ == "DummyModel"
    assert resolved.planner_profile == "default"
    assert resolved.executor_profile == "default"
    assert resolved.planner.captured_kwargs["model"] == "test-model"
    assert resolved.planner.captured_kwargs["seed"] == 7
    assert resolved.planner.captured_kwargs["temperature"] == 0.2
    assert resolved.planner.captured_kwargs["max_retries"] == 5
    assert resolved.planner.captured_kwargs["api_key"] == "secret-value"
    assert resolved.planner.captured_kwargs["rate_limiter"] is resolved.executor.captured_kwargs["rate_limiter"]


def test_model_provider_manager_raises_for_missing_env_var(tmp_path, monkeypatch):
    config_path = tmp_path / "providers.json"
    config_path.write_text(
        json.dumps(
            {
                "version": 1,
                "default_profile": "default",
                "providers": {
                    "dummy": {
                        "target": "tests.test_model_providers:DummyModel"
                    }
                },
                "profiles": {
                    "default": {
                        "provider": "dummy",
                        "model": "test-model",
                        "env": {
                            "api_key": "MISSING_TEST_API_KEY",
                        },
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    manager = ModelProviderManager.from_file(str(config_path))

    try:
        manager.create_models(entrypoint="missing-entrypoint")
    except ProviderConfigError as exc:
        assert "MISSING_TEST_API_KEY" in str(exc)
    else:
        raise AssertionError("Expected ProviderConfigError for missing credential env var")


def test_model_provider_manager_loads_provider_from_external_python_file(tmp_path):
    plugin_path = tmp_path / "custom_provider.py"
    plugin_path.write_text(
        "\n".join(
            [
                "from langchain_core.callbacks import CallbackManagerForLLMRun",
                "from langchain_core.language_models import BaseChatModel",
                "from langchain_core.messages import AIMessage, BaseMessage",
                "from langchain_core.outputs import ChatGeneration, ChatResult",
                "",
                "class ExternalDummyModel(BaseChatModel):",
                "    captured_kwargs: dict = {}",
                "",
                "    def __init__(self, **kwargs):",
                "        super().__init__()",
                "        object.__setattr__(self, 'captured_kwargs', kwargs)",
                "",
                "    @property",
                "    def _llm_type(self) -> str:",
                "        return 'external-dummy'",
                "",
                "    @property",
                "    def _identifying_params(self):",
                "        return {'model': self.captured_kwargs.get('model_name')}",
                "",
                "    def _generate(self, messages: list[BaseMessage], stop=None, run_manager: CallbackManagerForLLMRun | None = None, **kwargs) -> ChatResult:",
                "        return ChatResult(generations=[ChatGeneration(message=AIMessage(content='ok'))])",
            ]
        ),
        encoding="utf-8",
    )

    config_path = tmp_path / "providers.json"
    config_path.write_text(
        json.dumps(
            {
                "version": 1,
                "default_profile": "external",
                "providers": {
                    "external_file": {
                        "target": "./custom_provider.py:ExternalDummyModel",
                        "model_arg": "model_name",
                        "init": {
                            "timeout": 30,
                        },
                    }
                },
                "profiles": {
                    "external": {
                        "provider": "external_file",
                        "model": "external-model",
                        "settings": {
                            "temperature": 0.4,
                        },
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    manager = ModelProviderManager.from_file(str(config_path))
    resolved = manager.create_models(entrypoint="main")

    assert resolved.planner.captured_kwargs["model_name"] == "external-model"
    assert resolved.planner.captured_kwargs["timeout"] == 30
    assert resolved.planner.captured_kwargs["temperature"] == 0.4


def test_model_provider_manager_applies_provider_and_model_overrides(tmp_path):
    config_path = tmp_path / "providers.json"
    config_path.write_text(
        json.dumps(
            {
                "version": 1,
                "default_profile": "base",
                "providers": {
                    "dummy_a": {
                        "target": "tests.test_model_providers:DummyModel",
                        "init": {
                            "seed": 1,
                        },
                    },
                    "dummy_b": {
                        "target": "tests.test_model_providers:DummyModel",
                        "init": {
                            "seed": 2,
                        },
                    }
                },
                "profiles": {
                    "base": {
                        "provider": "dummy_a",
                        "model": "base-model",
                        "settings": {
                            "temperature": 0.1
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    manager = ModelProviderManager.from_file(str(config_path))
    resolved = manager.create_models(
        entrypoint="main",
        provider_override="dummy_b",
        model_override="override-model",
    )

    assert resolved.planner_profile == "base"
    assert resolved.executor_profile == "base"
    assert resolved.planner_provider == "dummy_b"
    assert resolved.executor_provider == "dummy_b"
    assert resolved.planner_model == "override-model"
    assert resolved.executor_model == "override-model"
    assert resolved.planner.captured_kwargs["seed"] == 2
    assert resolved.planner.captured_kwargs["model"] == "override-model"
