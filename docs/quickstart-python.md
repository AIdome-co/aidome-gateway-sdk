# Python quickstart

Requires CPython 3.11 or newer. Install only the provider libraries you use:

```bash
python -m pip install './python[openai]'  # add ,anthropic to the extra list when needed
```

Use the AI Gateway URL with exactly one `/v1` suffix. Provide a scoped credential through a callback; do not put a secret in the URL or source code.

```python
import os
from aidome_gateway import GatewayConfig, openai_client

config = GatewayConfig(
    base_url="https://gateway.example.test/v1",
    token_provider=lambda: os.environ["AIDOME_AI_GATEWAY_TOKEN"],
    timeout_seconds=30,
)
with openai_client(config) as client:
    response = client.chat.completions.create(
        model="openrouter/mistralai/mistral-small-24b-instruct-2501",
        messages=[{"role": "user", "content": "Summarize this synthetic example."}],
    )
    print(response.choices[0].message.content)
```

`openai_client` and `async_openai_client` return the official OpenAI client types. `anthropic_client` and `async_anthropic_client` return official Anthropic clients and target `/v1/messages` with Bearer authentication and the native `anthropic-version` header. Async Anthropic calls are Promise-like Python coroutines through the returned async client; construct it with `async_anthropic_client(config)`.

## Metadata

`GatewayClient` / `AsyncGatewayClient` expose source-confirmed model list and retrieve routes. IDs are passed exactly as returned by Core, including nested provider/model slashes. When the gateway states a model's limits or input types, they are on `context_length`, `max_input_tokens`, `max_output_tokens`, `input_modalities` and `output_modalities`; `None` means unknown, so keep your own default. TypeScript uses the camel-case names.

```python
from aidome_gateway import GatewayClient

with GatewayClient(config) as gateway:
    for model in gateway.list_models().data:
        print(model.id, model.owned_by, model.context_length, model.max_output_tokens)
    selected = gateway.get_model("openrouter/vendor/model-id")
```

See [errors](errors.md), [authentication](authentication.md), and [feature limits](features.md).
