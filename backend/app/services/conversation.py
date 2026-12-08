from collections.abc import Callable

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage, HumanMessage

from app.agent.graph import agent_graph, checkpointer
from app.agent.prompts import SYSTEM_PROMPT
from app.config import ConfigurationError


class ConversationError(RuntimeError):
    """Raised when LangGraph cannot process or reset a conversation."""


class _TokenCallback(BaseCallbackHandler):
    def __init__(self, on_token: Callable[[str], None]) -> None:
        self.on_token = on_token

    def on_llm_new_token(self, token: str, **_kwargs: object) -> None:
        if token:
            self.on_token(token)


def conversation_has_checkpoint(conversation_id: str) -> bool:
    """Return whether this thread already has in-memory conversation messages."""
    config = {"configurable": {"thread_id": conversation_id}}
    return bool(agent_graph.get_state(config).values.get("messages", []))


def run_conversation(
    conversation_id: str,
    message: str,
    history: list[dict] | None = None,
    system_prompt: str | None = None,
    token_callback: Callable[[str], None] | None = None,
) -> str:
    """Run a user message through the compiled LangGraph workflow."""
    try:
        config = {"configurable": {"thread_id": conversation_id}}
        checkpoint = agent_graph.get_state(config)
        messages = list(checkpoint.values.get("messages", []))
        if not messages and history:
            for entry in history:
                content = entry.get("content", "")
                if entry.get("role") == "user":
                    messages.append(HumanMessage(content=content))
                elif entry.get("role") == "assistant":
                    messages.append(AIMessage(content=content))
        if not (
            messages
            and isinstance(messages[-1], HumanMessage)
            and messages[-1].content == message
        ):
            messages.append(HumanMessage(content=message))
        invoke_config = {
            "configurable": {
                "thread_id": conversation_id,
                "streaming": token_callback is not None,
            }
        }
        if token_callback is not None:
            invoke_config["callbacks"] = [_TokenCallback(token_callback)]
        result = agent_graph.invoke(
            {
                "messages": messages,
                "system_prompt": system_prompt or SYSTEM_PROMPT,
            },
            config=invoke_config,
        )
    except ConfigurationError:
        raise
    except Exception as exc:
        raise ConversationError(str(exc)) from exc

    messages = result.get("messages", [])
    if not messages:
        raise ConversationError("The agent returned no response.")

    final_message = messages[-1]
    if isinstance(final_message, AIMessage):
        content = final_message.content
    else:
        content = str(final_message.content)
    if isinstance(content, list):
        text_parts = []
        for block in content:
            if isinstance(block, str):
                text_parts.append(block)
            elif isinstance(block, dict):
                text = block.get("text")
                if isinstance(text, str):
                    text_parts.append(text)
        content = "\n".join(text_parts)
    if not content:
        raise ConversationError("The agent returned an empty response.")
    return content if isinstance(content, str) else str(content)


def reset_conversation(conversation_id: str) -> None:
    """Delete all checkpointed state for a conversation thread."""
    delete_thread = getattr(checkpointer, "delete_thread", None)
    if callable(delete_thread):
        delete_thread(conversation_id)
        return
    raise ConversationError(
        "The installed LangGraph checkpointer cannot delete conversation threads."
    )
