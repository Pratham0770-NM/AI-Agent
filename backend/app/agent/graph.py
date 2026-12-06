from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from app.agent.nodes import (
    gemini_agent_node,
    input_processing_node,
    response_processing_node,
)
from app.agent.state import AgentState


checkpointer = MemorySaver()


def build_agent_graph():
    """Build and compile the modular LangGraph agent."""
    graph = StateGraph(AgentState)
    graph.add_node("input_processing", input_processing_node)
    graph.add_node("gemini_agent", gemini_agent_node)
    graph.add_node("response_processing", response_processing_node)

    graph.add_edge(START, "input_processing")
    graph.add_edge("input_processing", "gemini_agent")
    graph.add_edge("gemini_agent", "response_processing")
    graph.add_edge("response_processing", END)

    return graph.compile(checkpointer=checkpointer)


agent_graph = build_agent_graph()
