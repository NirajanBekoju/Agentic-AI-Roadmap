import json

from langchain_core.documents import Document

from pathlib import Path 
from langchain_ollama import ChatOllama, OllamaEmbeddings
from qdrant_client import QdrantClient, models

from config import COLLECTION_NAME, embeddings, llm, client

## load the qasper dataset
def load_qasper(path, n_papers=300):
    papers = list(json.load(open(path)).items())[:n_papers]
    print(len(papers))
    chunks, questions = [], []
    for pid, p in papers:
        abstract_chunk = {"text": p["title"], "source": pid, "section": "abstract", "title": p["title"]}
        chunks.append(abstract_chunk)
        for sec in p["full_text"]:
            for para in sec["paragraphs"]:
                if para.strip():
                    chunks.append({"text": para, "source": pid, "section": sec["section_name"], "title": p["title"]})
        for qa in p["qas"]:
            ans = [a["answer"] for a in qa["answers"]]
            questions.append({
                "question": qa["question"],
                "paper": pid,
                "unanswerable": sum(a["unanswerable"] for a in ans) > len(ans) / 2,  # majority vote
                "evidence": {e for a in ans for e in a["evidence"]},
                "gold": [a["free_form_answer"] or a["extractive_spans"] or a["yes_no"] for a in ans],
            })
    return chunks, questions

chunks, questions = load_qasper("qasper-dev-v0.3.json")

documents = [
    Document(
        page_content=f"Title: {chunk['title']}\n"
                     f"Section: {chunk['section']}\n"
                     f"{chunk['text']}",
        metadata={
            "source": chunk["source"],
            "title": chunk["title"],
            "section": chunk["section"],
        }
    )
    for chunk in chunks
]

## create a collection with dense + sparse vectors
client.create_collection(
    collection_name=COLLECTION_NAME, 
    vectors_config={"dense" : models.VectorParams(size=768, distance=models.Distance.COSINE)},
    sparse_vectors_config={"sparse":models.SparseVectorParams(modifier=models.Modifier.IDF)},
)

for field in ("metadata.source", "metadata.title"):
    client.create_payload_index(
        collection_name=COLLECTION_NAME,
        field_name=field,
        field_schema=models.TextIndexParams(
            type="text",
            tokenizer=models.TokenizerType.PREFIX,
            min_token_len=2,
            max_token_len=15,
            lowercase=True,
        ),
    )

# embed and upload
print(f"Indexing {len(documents)} chunks...")
dense_vectors = embeddings.embed_documents(
    [f"search_document : {chunk.page_content}" for chunk in documents]
)

points = [
    models.PointStruct(
        id = idx, 
        vector = {
            "dense" : dense_vectors[idx],
            "sparse" : models.Document(text=chunk.page_content, model = "Qdrant/bm25"),
        },
        payload={
            "page_content" : chunk.page_content,
            "metadata" : chunk.metadata,
        },
    )
    for idx, chunk in enumerate(documents)
]

BATCH_SIZE = 100

for i in range(0, len(points), BATCH_SIZE):
    batch = points[i:i + BATCH_SIZE]

    client.upsert(
        collection_name=COLLECTION_NAME,
        points=batch
    )

    print(f"Uploaded {min(i + BATCH_SIZE, len(points))}/{len(points)} points")

print("Indexing complete!")


## filter based on keyword search: source and title for now
def build_filter(source: str | None = None, title: str | None = None):
    conditions = []
    if source:
        conditions.append(models.FieldCondition(key="metadata.source", match=models.MatchText(text=source)))
    if title:
        conditions.append(models.FieldCondition(key="metadata.title", match=models.MatchText(text=title)))
    return models.Filter(must=conditions) if conditions else None

## hybrid search (dense + BM25, fused with RRF)
def retrieval(query: str, limit: int = 4, source: str | None = None, title: str | None = None):
    """Return the top chunk payloads for a query"""
    query_dense = embeddings.embed_query(f"search_query: {query}")
    query_filter = build_filter(source, title)

    results = client.query_points(
        collection_name=COLLECTION_NAME,
        prefetch=[
            models.Prefetch(query=query_dense, using="dense", limit=30, filter=query_filter),
            models.Prefetch(
                query=models.Document(text=query, model="Qdrant/bm25"),
                using="sparse",
                limit=30,
                filter=query_filter,
            ),
        ],
        query=models.FusionQuery(fusion=models.Fusion.RRF),
        limit=limit,
    )
    return [point.payload for point in results.points]

if __name__ == '__main__':
    user_query = "What is the conclusion?"
    source = "1912.01214"
    title = "Bayesian Model of Multilingual Unsupervised"
    # note: when must is used in filter, both source and title must match
    retrieved_docs = retrieval(query=user_query, source = None, title=title)
    print("\n--- Retrieved Chunks ---")
    for doc in retrieved_docs:
        print("=" * 50)
        print(f"[{doc['metadata']}] {doc['page_content'][:300]}\n")
