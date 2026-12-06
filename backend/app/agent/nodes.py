from langchain_core.messages import AIMessage, SystemMessage

from app.agent.prompts import SYSTEM_PROMPT
from app.agent.state import AgentState
from app.services.gemini import create_gemini_model


def input_processing_node(state: AgentState) -> AgentState:
    """Normalize the incoming state and prepare the system instruction."""
    return {"system_prompt": state.get("system_prompt", SYSTEM_PROMPT)}


def gemini_agent_node(state: AgentState) -> AgentState:
    """Call Gemini through the LangGraph workflow."""
    model = create_gemini_model()
    messages = [
        SystemMessage(content=state.get("system_prompt", SYSTEM_PROMPT)),
        *state.get("messages", []),
    ]
    response = model.invoke(messages)
    if not isinstance(response, AIMessage):
        response = AIMessage(content=str(response.content))
    elif not isinstance(response.content, str):
        text_parts = []
        for block in response.content:
            if isinstance(block, str):
                text_parts.append(block)
            elif isinstance(block, dict):
                text = block.get("text")
                if isinstance(text, str):
                    text_parts.append(text)
        response = AIMessage(content="\n".join(text_parts))
    return {"messages": [response]}


def response_processing_node(state: AgentState) -> AgentState:
    """Ensure the final message is a clean AI response."""
    messages = list(state.get("messages", []))
    if not messages:
        return {"messages": [AIMessage(content="I could not generate a response.")]}
    return {"messages": messages}
