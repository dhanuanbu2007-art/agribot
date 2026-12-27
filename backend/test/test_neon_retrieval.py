from backend.retrieval.neon_retriever import retrieve_relevant_chunks

question = "How to cultivate paddy?"

print("Testing Neon retrieval...")

results = retrieve_relevant_chunks(question, top_k=5)

print("Results found:", len(results))

for result in results:
    print("\nDocument:", result.payload["document_name"])
    print("Category:", result.payload["category"])
    print("Page:", result.payload["page_number"])
    print("Score:", result.score)
    print("Content:", result.payload["text"][:200])