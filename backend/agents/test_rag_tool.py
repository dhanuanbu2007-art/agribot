
from backend.agents.rag_tool import agriculture_rag_tool

result = agriculture_rag_tool.invoke({
    "question": "What are the common agricultural practices for tomato cultivation?"
})

print("\nAgriGuide RAG Tool Result:")
print(result)
