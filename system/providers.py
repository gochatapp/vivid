"""
LLM Provider abstraction layer.
Extracted from vivid.py PROVIDER ABSTRACTION LAYER section.
"""

import importlib.util
import json
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional, AsyncIterator


# =============================================================================
# LAZY SDK LOADING
# =============================================================================
# The provider SDKs are large: importing ``openai`` alone pulls in a few
# thousand modules (openai.types.*) and takes seconds on Windows, especially
# with a cold disk cache. Importing them at module scope meant ``python -m
# system`` appeared frozen while ``system`` was imported, so the SDKs are now
# only imported when a provider actually builds its client.
#
# ``_sdk_available`` uses ``find_spec`` (a file look-up, not an import) so a
# missing package still raises the same ``ImportError`` from a provider's
# constructor without paying the import cost.

def _sdk_available(module_name: str) -> bool:
    """Return True when ``module_name`` can be imported, without importing it."""
    try:
        return importlib.util.find_spec(module_name) is not None
    except (ImportError, ValueError):
        return False


def _import_ollama_client():
    from ollama import AsyncClient
    return AsyncClient


def _import_openai_client():
    from openai import AsyncOpenAI
    return AsyncOpenAI


def _import_genai():
    from google import genai
    from google.genai import types
    return genai, types


# =============================================================================
# PROVIDER ABSTRACTION LAYER
# =============================================================================

class LLMProvider(ABC):
    """Abstract base class for LLM providers."""

    def __init__(self, name: str, config: Dict[str, Any]):
        self.name = name
        self.config = config
        self.description = config.get("description", name)
        self.show_on_provider_list = config.get("show_on_provider_list", True)

    def _debug_llm_request(
        self, model: str, messages: List[Dict[str, str]], options: Dict[str, Any]
    ) -> None:
        from .config import CONFIG

        if CONFIG.get("DEBUG", False):
            print(f"[LLM request] provider={self.name} model={model}")
            print(f"messages: {json.dumps(messages, ensure_ascii=False, indent=2)}")
            print(f"options: {json.dumps(options, ensure_ascii=False, indent=2, default=str)}")

    def _debug_llm_response(self, model: str, response: str) -> None:
        from .config import CONFIG

        if CONFIG.get("DEBUG", False):
            print(f"[LLM response] provider={self.name} model={model}")
            print(response)

    @abstractmethod
    async def chat(self, model: str, messages: List[Dict[str, str]], options: Dict[str, Any]) -> str:
        """Send a chat completion request and return the response text."""
        pass

    @abstractmethod
    async def list_models(self) -> List[str]:
        """List available models. Returns list of model names."""
        pass

    @abstractmethod
    async def pull_model(self, model_name: str) -> AsyncIterator[Dict[str, Any]]:
        """Pull/download a model. Returns async iterator of progress dicts."""
        pass

    @abstractmethod
    async def delete_model(self, model_name: str) -> None:
        """Delete a model."""
        pass

    @abstractmethod
    def supports_model_management(self) -> bool:
        """Whether this provider supports model pull/delete operations."""
        pass

    def get_display_name(self) -> str:
        return self.name


class OllamaProvider(LLMProvider):
    """Ollama provider using the official ollama-python client."""

    def __init__(self, name: str, config: Dict[str, Any]):
        super().__init__(name, config)
        if not _sdk_available("ollama"):
            raise ImportError("ollama package not installed. Run: pip install ollama")
        self._client = None

    def _build_client(self):
        OllamaAsyncClient = _import_ollama_client()
        url = self.config.get("url")
        api_key = self.config.get("api_key")
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else None
        return OllamaAsyncClient(host=url, headers=headers, timeout=None)

    @property
    def client(self):
        """The SDK client, created on first use (keeps the import off startup)."""
        if self._client is None:
            self._client = self._build_client()
        return self._client

    @client.setter
    def client(self, value):
        # Tests inject fake clients here instead of talking to a real server.
        self._client = value

    async def chat(self, model: str, messages: List[Dict[str, str]], options: Dict[str, Any]) -> str:
        ollama_options = {**options}
        if "think" in ollama_options:
            think = ollama_options.pop("think")
            if think:
                ollama_options["think"] = True
        self._debug_llm_request(model, messages, ollama_options)
        res = await self.client.chat(model=model, messages=messages, options=ollama_options)
        response = res.message.content
        self._debug_llm_response(model, response)
        return response

    async def list_models(self) -> List[str]:
        resp = await self.client.list()
        models = getattr(resp, 'models', [])
        return [m.model for m in models]

    async def pull_model(self, model_name: str) -> AsyncIterator[Dict[str, Any]]:
        async for part in await self.client.pull(model=model_name, stream=True):
            yield part

    async def delete_model(self, model_name: str) -> None:
        await self.client.delete(model=model_name)

    def supports_model_management(self) -> bool:
        return True


class OpenAICompatibleProvider(LLMProvider):
    """OpenAI-compatible provider (OpenRouter, llama.cpp --api-server, Together AI, etc.)."""

    def __init__(self, name: str, config: Dict[str, Any]):
        super().__init__(name, config)
        if not _sdk_available("openai"):
            raise ImportError("openai package not installed. Run: pip install openai")

        self.models_url = config.get("models_url")
        self.model_aliases = config.get("model_aliases", {})
        self._client = None

    def _build_client(self):
        AsyncOpenAI = _import_openai_client()
        url = self.config.get("url")
        api_key = self.config.get("api_key", "not-needed")
        extra_headers = self.config.get("extra_headers", {})
        return AsyncOpenAI(
            base_url=url,
            api_key=api_key,
            default_headers=extra_headers if extra_headers else None,
            timeout=None
        )

    @property
    def client(self):
        """The SDK client, created on first use (keeps the import off startup)."""
        if self._client is None:
            self._client = self._build_client()
        return self._client

    @client.setter
    def client(self, value):
        # Tests inject fake clients here instead of talking to a real server.
        self._client = value

    def _resolve_model(self, model: str) -> str:
        return self.model_aliases.get(model, model)

    def _convert_options(self, options: Dict[str, Any]) -> Dict[str, Any]:
        openai_options = {}
        if "temperature" in options:
            openai_options["temperature"] = options["temperature"]
        if "top_p" in options:
            openai_options["top_p"] = options["top_p"]
        if "num_ctx" in options:
            openai_options["max_tokens"] = options["num_ctx"]
        if "repeat_penalty" in options:
            openai_options["frequency_penalty"] = options["repeat_penalty"] - 1.0
        return openai_options

    async def chat(self, model: str, messages: List[Dict[str, str]], options: Dict[str, Any]) -> str:
        model = self._resolve_model(model)
        openai_options = self._convert_options(options)

        if options.get("think"):
            openai_options["reasoning_effort"] = "high"

        self._debug_llm_request(model, messages, openai_options)
        response = await self.client.chat.completions.create(
            model=model,
            messages=messages,
            **openai_options
        )
        text = response.choices[0].message.content or ""
        self._debug_llm_response(model, text)
        return text

    async def list_models(self) -> List[str]:
        try:
            models = await self.client.models.list()
            model_ids = [m.id for m in models.data]
            if model_ids:
                return model_ids
        except Exception:
            pass

        if self.models_url:
            try:
                import aiohttp
                async with aiohttp.ClientSession() as session:
                    headers = {}
                    api_key = self.config.get("api_key")
                    if api_key and api_key != "not-needed":
                        headers["Authorization"] = f"Bearer {api_key}"
                    extra_headers = self.config.get("extra_headers", {})
                    headers.update(extra_headers)
                    async with session.get(self.models_url, headers=headers) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            model_ids = [
                                model.get("id")
                                for model in data.get("data", [])
                                if model.get("id")
                            ]
                            if model_ids:
                                return model_ids
            except Exception:
                pass

        base_url = self.config.get("url", "")
        if base_url.endswith("/v1"):
            fallback_url = base_url[:-3] + "/models"
        else:
            fallback_url = base_url.rstrip("/") + "/models"

        try:
            import aiohttp
            async with aiohttp.ClientSession() as session:
                headers = {}
                api_key = self.config.get("api_key")
                if api_key and api_key != "not-needed":
                    headers["Authorization"] = f"Bearer {api_key}"
                extra_headers = self.config.get("extra_headers", {})
                headers.update(extra_headers)
                async with session.get(fallback_url, headers=headers) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        return [m.get("id") for m in data.get("data", []) if m.get("id")]
        except Exception:
            pass

        return self.config.get("models", [])

    async def pull_model(self, model_name: str) -> AsyncIterator[Dict[str, Any]]:
        yield {"status": "error", "error": "Model pulling not supported for OpenAI-compatible providers"}

    async def delete_model(self, model_name: str) -> None:
        raise NotImplementedError("Model deletion not supported for OpenAI-compatible providers")

    def supports_model_management(self) -> bool:
        return False


class GeminiProvider(LLMProvider):
    """Google Gemini provider."""

    def __init__(self, name: str, config: Dict[str, Any]):
        super().__init__(name, config)
        if not _sdk_available("google.genai"):
            raise ImportError("google-genai package not installed. Run: pip install google-genai")

        api_key = config.get("api_key")
        if not api_key:
            raise ValueError("Gemini provider requires 'api_key' in config")

        self._api_key = api_key
        self._client = None
        self.model_name = config.get("model", "gemini-1.5-flash")

    def _build_client(self):
        genai, _types = _import_genai()
        return genai.Client(api_key=self._api_key)

    @property
    def client(self):
        """The SDK client, created on first use (keeps the import off startup)."""
        if self._client is None:
            self._client = self._build_client()
        return self._client

    @client.setter
    def client(self, value):
        # Tests inject fake clients here instead of talking to a real server.
        self._client = value

    def _resolve_model(self, model: str) -> str:
        """Strip gateway-style prefixes (``google/``, ``models/``) from model ids."""
        resolved = (model or self.model_name or "").strip()
        for prefix in ("google/", "models/"):
            if resolved.startswith(prefix):
                resolved = resolved[len(prefix):]
        return resolved

    async def chat(self, model: str, messages: List[Dict[str, str]], options: Dict[str, Any]) -> str:
        system_instruction = None
        contents = []

        for msg in messages:
            role = msg.get("role", "user")
            content = msg.get("content", "")
            if role == "system":
                system_instruction = content
            elif role == "user":
                contents.append({"role": "user", "parts": [{"text": content}]})
            elif role == "assistant":
                contents.append({"role": "model", "parts": [{"text": content}]})

        _genai, types = _import_genai()
        config = types.GenerateContentConfig(
            temperature=options.get("temperature", 0.8),
            top_p=options.get("top_p", 0.9),
            max_output_tokens=options.get("num_ctx", 4096),
            system_instruction=system_instruction,
        )

        # google-genai >=1.0 exposes this coroutine as ``generate_content`` on
        # ``client.aio.models``; some older releases used a ``_async`` suffix.
        async_models = self.client.aio.models
        generate = getattr(async_models, "generate_content", None)
        if generate is None:
            generate = getattr(async_models, "generate_content_async")

        resolved_model = self._resolve_model(model)
        self._debug_llm_request(resolved_model, messages, options)
        response = await generate(
            model=resolved_model,
            contents=contents,
            config=config
        )
        text = response.text or ""
        self._debug_llm_response(resolved_model, text)
        return text

    async def list_models(self) -> List[str]:
        try:
            models = []
            pager = await self.client.aio.models.list()
            async for m in pager:
                actions = getattr(m, "supported_actions", None)
                if actions is None:
                    # google-genai <2.x reported this as supported_generation_methods.
                    actions = getattr(m, "supported_generation_methods", None)
                if actions is not None and "generateContent" not in actions:
                    continue
                name = getattr(m, "name", "") or ""
                if name:
                    models.append(name.split("/models/")[-1].replace("models/", ""))
            return models or [self.model_name]
        except Exception:
            return [self.model_name]

    async def pull_model(self, model_name: str) -> AsyncIterator[Dict[str, Any]]:
        yield {"status": "error", "error": "Model pulling not supported for Gemini"}

    async def delete_model(self, model_name: str) -> None:
        raise NotImplementedError("Model deletion not supported for Gemini")

    def supports_model_management(self) -> bool:
        return False


def create_provider(name: str, config: Dict[str, Any]) -> LLMProvider:
    """Factory function to create provider instances."""
    provider_type = config.get("type", "ollama")

    if provider_type == "ollama":
        return OllamaProvider(name, config)
    elif provider_type == "openai_compatible":
        return OpenAICompatibleProvider(name, config)
    elif provider_type == "gemini":
        return GeminiProvider(name, config)
    else:
        raise ValueError(f"Unknown provider type: {provider_type}")


# Initialize providers after all classes are defined
# This is called from config.initialize_providers()
def init_providers():
    """Initialize provider instances from config."""
    from .config import providers, provider_display_info, AI_PROVIDERS, ollama_clients, providers_config
    
    providers.clear()
    provider_display_info.clear()
    AI_PROVIDERS.clear()
    
    for cfg in providers_config:
        name = cfg.get("name")
        if not name:
            continue
        try:
            provider = create_provider(name, cfg)
            providers[name] = provider
            if provider.show_on_provider_list:
                AI_PROVIDERS.append(name)
                provider_display_info[name] = provider.get_display_name()
        except Exception as e:
            print(f"⚠️ Failed to initialize provider '{name}': {e}")
    
    # Backward compatibility
    ollama_clients.clear()
    for name, provider in providers.items():
        if isinstance(provider, OllamaProvider):
            ollama_clients[name] = provider.client