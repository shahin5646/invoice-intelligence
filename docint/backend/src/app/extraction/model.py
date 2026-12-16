import os

from langchain.chat_models import init_chat_model


def make_chat_model(
    provider: str,
    model: str,
    timeout: float = 60.0,
    *,
    environment: str | None = None,
    **kwargs,
):
    """One place that builds the chat model, so the provider is a setting, not code.

    max_retries=0 is forced: the graph node's RetryPolicy owns retries, and a client that also
    retries would multiply them. The project uses OpenAI (`langchain-openai`, installed). Another provider
    needs its own LangChain package, such as langchain-anthropic.
    """
    env = (environment if environment is not None else os.environ.get("ENVIRONMENT", "development"))
    if (provider or "").strip().lower() == "fake":
        if env.strip().lower() != "demo":
            raise RuntimeError("LLM_PROVIDER=fake is only allowed when ENVIRONMENT=demo")
        from app.extraction.fake_demo import FakeDemoChatModel

        return FakeDemoChatModel()
    if not provider or not model:
        raise RuntimeError("LLM_PROVIDER and LLM_MODEL are not set (see backend/.env.example)")
    return init_chat_model(model, model_provider=provider, max_retries=0, timeout=timeout, **kwargs)
