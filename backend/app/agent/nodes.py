from langchain_core.messages import AIMessage, SystemMessage
from langchain_core.runnables import RunnableConfig

from app.config import MAX_CONVERSATION_CONTEXT_CHARS, MAX_CONVERSATION_CONTEXT_MESSAGES
from app.agent.prompts import SYSTEM_PROMPT
from app.agent.state import AgentState
from app.services.gemini import create_gemini_model


def input_processing_node(state: AgentState) -> AgentState:
    """Normalize the incoming state and prepare the system instruction."""
    return {"system_prompt": state.get("system_prompt", SYSTEM_PROMPT)}


def _recent_context(messages: list) -> list:
    selected = []
    remaining_chars = MAX_CONVERSATION_CONTEXT_CHARS
    for message in reversed(messages[-MAX_CONVERSATION_CONTEXT_MESSAGES:]):
        content = message.content
        if not isinstance(content, str):
            selected.append(message)
            continue
        if len(content) > remaining_chars:
            if remaining_chars:
                selected.append(message.model_copy(update={"content": content[:remaining_chars]}))
            break
        selected.append(message)
        remaining_chars -= len(content)
        if remaining_chars == 0:
            break
    return list(reversed(selected))


def _content_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        text_parts = []
        for part in content:
            if isinstance(part, str):
                text_parts.append(part)
            elif isinstance(part, dict) and isinstance(part.get("text"), str):
                text_parts.append(part["text"])
        return "\n".join(text_parts)
    return ""


def gemini_agent_node(
    state: AgentState,
    config: RunnableConfig | None = None,
) -> AgentState:
    """Call Gemini through the LangGraph workflow."""
    model = create_gemini_model()
    messages = [
        SystemMessage(content=state.get("system_prompt", SYSTEM_PROMPT)),
        *_recent_context(state.get("messages", [])),
    ]
    if config and config.get("configurable", {}).get("streaming"):
        chunks = model.stream(messages, config=config)
        response = AIMessage(content="".join(_content_text(chunk.content) for chunk in chunks))
    else:
        response = model.invoke(messages)
    if not isinstance(response, AIMessage):
        response = AIMessage(content=str(response.content))
    elif not isinstance(response.content, str):
        response = AIMessage(content=_content_text(response.content))
    return {"messages": [response]}


def response_processing_node(state: AgentState) -> AgentState:
    """Ensure the final message is a clean AI response."""
    messages = list(state.get("messages", []))
    if not messages:
        return {"messages": [AIMessage(content="I could not generate a response.")]}
    return {"messages": messages}
