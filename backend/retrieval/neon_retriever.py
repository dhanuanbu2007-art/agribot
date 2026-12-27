from types import SimpleNamespace

from backend.ingestion.embedder import embed_query
from backend.vectorstore.neon_db import get_connection


def retrieve_relevant_chunks(question, top_k=5):

    try:
        # Convert user question into Gemini embedding
        query_vector = embed_query(question)

        # Convert embedding into pgvector format
        vector_string = "[" + ",".join(
            str(value) for value in query_vector
        ) + "]"

        conn = get_connection()

        try:
            with conn.cursor() as cursor:

                cursor.execute(
                    """
                    SELECT
                        id,
                        content,
                        source,
                        document_name,
                        category,
                        page_number,
                        1 - (embedding <=> %s::vector) AS score
                    FROM agricultural_documents
                    ORDER BY embedding <=> %s::vector
                    LIMIT %s
                    """,
                    (vector_string, vector_string, top_k)
                )

                results = cursor.fetchall()

                # Preserve Qdrant-like payload structure
                points = []

                for row in results:

                    points.append(
                        SimpleNamespace(
                            id=row[0],
                            score=float(row[6]),
                            payload={
                                "text": row[1],
                                "source": row[2],
                                "document_name": row[3],
                                "category": row[4],
                                "page_number": row[5]
                            }
                        )
                    )

                return points

        finally:
            conn.close()

    except Exception as exc:
        print(f"[Neon Retriever Warning] {exc}")
        return []