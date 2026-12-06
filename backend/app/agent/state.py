from typing import Annotated, TypedDict

from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages


class AgentState(TypedDict, total=False):
    """State passed between LangGraph nodes."""

    messages: Annotated[list[BaseMessage], add_messages]
    system_prompt: str
