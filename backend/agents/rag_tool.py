
from langchain_core.tools import tool

from backend.rag.chat import AgriGuideChat


# Create an AgriGuide RAG chatbot instance
rag_chatbot = AgriGuideChat()


@tool
def agriculture_rag_tool(question: str) -> str:
    """
    Search AgriGuide's agricultural knowledge base
    and answer questions about crops, diseases,
    fertilizers, irrigation, farming and schemes.

    Use this tool whenever the user asks an
    agriculture-related question.
    """

    question = question.strip()

    if not question:
        return "Please provide an agricultural question."

    try:
        answer = rag_chatbot.chat(question)

        return str(answer)

    except Exception as exc:
        print(f"[RAG Tool Error] {exc}")
        return "Sorry, I could not retrieve agricultural information."
