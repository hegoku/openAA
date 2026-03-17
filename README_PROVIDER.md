# Provider Configuration

This project resolves agent models from `providers.json` instead of hardcoding providers in `main.py`, `tui.py`, or `web_api.py`.

## Goals

- Configure planner and executor models without code changes.
- Support built-in providers and user-defined providers.
- Load provider classes from installed Python packages or external `.py` files.
- Keep credentials out of source control by binding constructor args from environment variables.

## Where It Is Used

- `main.py`: `--provider <name>`, `--model <model-name>`, `--model-profile <profile>`, and `--providers-config <path>`
- `tui.py`: `--provider <name>`, `--model <model-name>`, `--model-profile <profile>`, and `--providers-config <path>`
- `web_api.py`: `--provider <name>`, `--model <model-name>`, `--model-profile <profile>`, and `--providers-config <path>` when run directly
- `web_api.py`: `AGENT_WEB_PROVIDER`, `AGENT_PROVIDER`, `AGENT_WEB_MODEL`, `AGENT_MODEL`, `AGENT_WEB_MODEL_PROFILE`, `AGENT_MODEL_PROFILE`, and `AGENT_PROVIDERS_FILE` when started via environment

## CLI Semantics

- `--model-profile`: selects a profile from `profiles`
- `--provider`: overrides the provider resolved from that profile
- `--model`: overrides the model id resolved from that profile

Resolution order:

1. Start from `--model-profile` if provided
2. Otherwise use the entrypoint mapping in `entrypoints`
3. Otherwise use `default_profile`
4. Apply `--provider` if provided
5. Apply `--model` if provided

Examples:

```bash
python main.py --model-profile gemini
python main.py --model-profile gemini --model gemini-3-pro-preview
python main.py --provider openai --model gpt-4o
python web_api.py --provider openai --model gpt-4o-mini
```

## File Shape

`providers.json` has four top-level sections:

- `version`: config schema version, currently `1`
- `default_profile`: fallback profile if an entrypoint has no explicit override
- `entrypoints`: maps `main`, `tui`, `web_api` to planner/executor profiles
- `providers`: declares how to load provider classes or factories
- `profiles`: declares concrete model selections and runtime settings

## Full Example

```json
{
  "version": 1,
  "default_profile": "gemini",
  "entrypoints": {
    "main": {
      "planner": "gemini",
      "executor": "gemini"
    },
    "tui": {
      "planner": "gpt4o",
      "executor": "gpt4o"
    },
    "web_api": {
      "planner": "my_local_plugin_model",
      "executor": "my_local_plugin_model"
    }
  },
  "providers": {
    "custom_class": {
      "target": "CustomClass:CustomClass"
    },
    "openai": {
      "target": "langchain_openai:ChatOpenAI",
      "model_arg": "model",
      "init": {
        "temperature": 0.1
      }
    },
    "local_plugin": {
      "target": "../my_provider_plugins/custom_model.py:CustomChatModel",
      "model_arg": "model_name",
      "python_path": [
        "../my_provider_plugins"
      ],
      "init": {
        "timeout": 60
      }
    }
  },
  "profiles": {
    "gpt4o": {
      "provider": "openai",
      "model": "gpt-4o",
      "settings": {
        "timeout": 60
      },
      "env": {
        "api_key": "OPENAI_API_KEY"
      }
    },
    "my_local_plugin_model": {
      "provider": "local_plugin",
      "model": "my-model-id",
      "settings": {
        "temperature": 0.2
      },
      "env": {
        "api_key": "MY_PLUGIN_API_KEY"
      }
    }
  }
}
```

## Provider Definitions

Each object in `providers` describes how to load a provider implementation.

### `target`

Required. The import target for the provider class or factory.

Supported forms:

- `package.module:ClassName`
- `package.module:function_name`
- `relative/path/to/file.py:ClassName`
- `/absolute/path/to/file.py:ClassName`

Examples:

- `langchain_openai:ChatOpenAI`
- `my_company.models.openrouter:build_chat_model`
- `../plugins/custom_provider.py:CustomChatModel`

If you use a `.py` path, it is resolved relative to the location of `providers.json`.

### `model_arg`

Optional. Constructor keyword used for the model id. Default is `model`.

Examples:

- `model`
- `model_name`
- `deployment_name`

If your provider class expects `model_name="gpt-4o"` instead of `model="gpt-4o"`, set:

```json
{
  "target": "my_provider:CustomChatModel",
  "model_arg": "model_name"
}
```

### `init`

Optional. Static kwargs always passed when this provider is instantiated.

Use this for provider-wide defaults such as:

- `base_url`
- `timeout`
- `organization`
- `temperature`

Profile-level `settings` override values from `init`.

### `python_path`

Optional. Extra import roots inserted temporarily into `sys.path` while loading the provider target.

Use this if the provider module lives outside the project and imports sibling modules.

Example:

```json
{
  "target": "../plugins/custom_provider.py:CustomChatModel",
  "python_path": [
    "../plugins"
  ]
}
```

## Profiles

Each object in `profiles` defines one concrete model configuration.

### `provider`

Required. References a key in `providers`.

### `model`

Required. The model identifier passed to the provider constructor using `model_arg`.

Examples:

- `gpt-4o`
- `claude-sonnet-4-5`
- `gemini-3-flash-preview`
- `my-custom-model-id`

### `settings`

Optional. Per-profile kwargs merged into the provider constructor.

Use this for model-specific settings such as:

- `temperature`
- `max_tokens`
- `thinking_budget`
- `timeout`

### `env`

Optional. Maps constructor kwarg name to environment variable name.

Example:

```json
{
  "env": {
    "api_key": "OPENAI_API_KEY",
    "base_url": "OPENAI_BASE_URL"
  }
}
```

At runtime this becomes:

```python
provider(api_key=os.getenv("OPENAI_API_KEY"), base_url=os.getenv("OPENAI_BASE_URL"))
```

If any required env var is missing, startup fails with a config error.

`credentials_env` is still accepted as a backward-compatible alias for `env`, but new configs should use `env`.

### `rate_limiter`

Optional. Creates one `InMemoryRateLimiter` per resolved profile instance.

Schema:

```json
{
  "requests_per_second": 0.5,
  "check_every_n_seconds": 0.1,
  "max_bucket_size": 1
}
```

This is useful when a provider class accepts a `rate_limiter` kwarg.

## Entrypoints

`entrypoints` selects which profiles power each runtime surface.

Current supported keys:

- `main`
- `tui`
- `web_api`

Example:

```json
{
  "entrypoints": {
    "main": {
      "planner": "fast_model",
      "executor": "cheap_model"
    }
  }
}
```

This lets you split planner and executor models without changing application code.

## Built-In Providers

These built-ins are available without defining them in `providers`:

- `openai`
- `google`

You can still redefine them explicitly in `providers.json` if you want to change `model_arg`, `init`, or target behavior.

## Custom Provider Requirements

Your custom target must be callable and must return a `langchain_core.language_models.chat_models.BaseChatModel`.

Two valid patterns:

### Direct class

```python
from langchain_core.language_models import BaseChatModel

class CustomChatModel(BaseChatModel):
    ...
```

### Factory function

```python
from langchain_openai import ChatOpenAI

def build_chat_model(model: str, api_key: str, **kwargs):
    return ChatOpenAI(model=model, api_key=api_key, **kwargs)
```

## Resolution Order

When the app starts:

1. Load `providers.json`
2. Pick the base profile from `--model-profile`, `AGENT_WEB_MODEL_PROFILE`, `AGENT_MODEL_PROFILE`, or the entrypoint default
3. Apply optional provider overrides from `--provider`, `AGENT_WEB_PROVIDER`, or `AGENT_PROVIDER`
4. Apply optional model overrides from `--model`, `AGENT_WEB_MODEL`, or `AGENT_MODEL`
5. Resolve the provider target from `providers`
6. Merge kwargs in this order:
   - provider `init`
   - profile `settings`
   - profile `env`
   - injected model id via `model_arg`
   - optional `rate_limiter`
7. Instantiate the provider
8. Validate that the result is a `BaseChatModel`

## Common Patterns

### Use installed package providers

```json
{
  "providers": {
    "openrouter": {
      "target": "langchain_openai:ChatOpenAI",
      "init": {
        "base_url": "https://openrouter.ai/api/v1"
      }
    }
  }
}
```

### Use a private local plugin repository

```json
{
  "providers": {
    "private_plugin": {
      "target": "../provider_repo/custom_models.py:PrivateModel",
      "python_path": [
        "../provider_repo"
      ]
    }
  }
}
```

### Use different models for planner and executor

```json
{
  "entrypoints": {
    "main": {
      "planner": "strong_reasoner",
      "executor": "cheap_executor"
    }
  }
}
```

## Failure Modes

Startup fails if:

- `providers.json` does not exist
- a profile references an unknown provider
- a provider target cannot be imported
- a target does not expose the requested class or factory
- a required env var is missing
- the target returns something other than `BaseChatModel`

## Recommended Practice

- Keep provider code outside this repo if it is user-specific.
- Keep secrets in environment variables, not in `providers.json`.
- Prefer `package.module:ClassName` when the provider is installed into the same venv.
- Use relative `.py` paths only for local development or private plugin repos.
- Start with one profile per provider, then split planner/executor only if you need it.
