from backend.ingestion.indexer import prepare_chunks
from backend.ingestion.embedder import create_embeddings
from backend.vectorstore.neon_db import get_connection


def index_documents():

    print("Preparing PDF chunks...")

    chunks = prepare_chunks()

    print("Total chunks:", len(chunks))

    if not chunks:
        print("No PDF chunks found!")
        return

    texts = [chunk["text"] for chunk in chunks]

    print("Creating Gemini embeddings...")

    embeddings = create_embeddings(texts)

    if len(embeddings) != len(chunks):
        raise RuntimeError("Embedding count mismatch!")

    conn = get_connection()

    try:
        with conn.cursor() as cursor:

            print("Uploading documents to Neon...")

            for chunk, embedding in zip(chunks, embeddings):

                cursor.execute(
                    """
                    INSERT INTO agricultural_documents
                    (content, source, embedding,
                     document_name, category, page_number)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (
                        chunk["text"],
                        chunk["document_name"],
                        embedding,
                        chunk["document_name"],
                        chunk["category"],
                        chunk["page_number"]
                    )
                )

        conn.commit()

        print("Documents indexed successfully!")
        print("Total vectors stored:", len(chunks))

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


if __name__ == "__main__":
    index_documents()