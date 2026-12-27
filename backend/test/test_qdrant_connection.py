
from backend.vectorstore.qdrant_db import client, COLLECTION_NAME

print("Testing Qdrant connection...")

try:
    # Test 1: Server connection
    info = client.get_collections()
    print("\nSUCCESS: Connected to Qdrant Cloud")

    print("\nAvailable collections:")
    for collection in info.collections:
        print("-", collection.name)

    # Test 2: Target collection
    details = client.get_collection(COLLECTION_NAME)

    print("\nTarget collection:", COLLECTION_NAME)
    print("Collection status:", details.status)
    print("Stored points:", details.points_count)

except Exception as e:
    print("\nQDRANT CONNECTION FAILED")
    print(type(e).__name__, str(e))

finally:
    # Do not close the shared client here.
    pass
