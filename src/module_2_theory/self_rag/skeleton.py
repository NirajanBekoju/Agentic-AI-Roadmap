import json
import ollama
from pydantic import BaseModel
from qdrant_client import QdrantClient, models

# Model names and the Qdrant collection
LLM, EMB, COL = "qwen2.5:7b-instruct", "nomic-embed-text", "docs"
FALLBACK = "I couldn't find a reliable answer in the knowledge base."
qc = QdrantClient(url="http://localhost:6333")


# ---- Structured outputs for the judge nodes (binary keeps small models stable) ----

class Relevant(BaseModel):
    relevant: bool

class Grounded(BaseModel):
    supported: bool

class Useful(BaseModel):
    useful: bool

class Decision(BaseModel):
    needs_retrieval: bool


# ---- Core helpers ----

def llm(prompt, schema=None):
    """Single LLM call. With a schema, returns a validated object; otherwise plain text."""
    r = ollama.chat(
        model=LLM,
        messages=[{"role": "user", "content": prompt}],
        format=schema.model_json_schema() if schema else None,  # forces JSON matching the schema
        options={"temperature": 0},  # deterministic, important for graders
    )
    return schema.model_validate_json(r.message.content) if schema else r.message.content


def embed(texts, prefix):
    """Embed with nomic-embed-text. Prefix is 'search_document: ' or 'search_query: '."""
    return ollama.embed(model=EMB, input=[prefix + t for t in texts]).embeddings


def ingest(chunks):  # chunks: list[{"text": ..., "source": ...}]
    """Create the collection if missing, then embed and upsert chunks."""
    if not qc.collection_exists(COL):
        # 768 = nomic-embed-text dimension
        qc.create_collection(COL, vectors_config=models.VectorParams(size=768, distance=models.Distance.COSINE))
        qc.create_payload_index(COL, field_name="source", field_schema=models.PayloadSchemaType.KEYWORD)
    vecs = embed([c["text"] for c in chunks], "search_document: ")
    qc.upsert(COL, points=[models.PointStruct(id=i, vector=v, payload=c) for i, (c, v) in enumerate(zip(chunks, vecs))])


def retrieve(query, k=5, paper=None):
    """Top-k nearest chunks. Optionally restrict to one paper (QASPER per-paper mode)."""
    vec = embed([query], "search_query: ")[0]
    flt = models.Filter(must=[models.FieldCondition(key="source", match=models.MatchValue(value=paper))]) if paper else None
    return [p.payload for p in qc.query_points(COL, query=vec, query_filter=flt, limit=k).points]


# ---- Reflection nodes (each maps to a Self-RAG reflection token) ----

def needs_retrieval(q):  # Retrieve: skip the vector DB when the model can answer directly
    return llm(f"Does answering this require external documents? Question: {q}", Decision).needs_retrieval

def is_relevant(q, doc):  # ISREL: does this chunk help answer the question?
    return llm(f"Question: {q}\n\nPassage: {doc['text']}\n\nCan this passage help answer the question?", Relevant).relevant

def generate(q, docs):
    """Answer strictly from the kept docs, citing them by index."""
    ctx = "\n\n".join(f"[{i}] {d['text']}" for i, d in enumerate(docs))
    return llm(f"Answer using ONLY the context. Cite as [i]. If insufficient, say so.\n\nContext:\n{ctx}\n\nQuestion: {q}")

def is_grounded(answer, docs):  # ISSUP: is every claim backed by the context?
    ctx = "\n\n".join(d["text"] for d in docs)
    return llm(f"Context:\n{ctx}\n\nAnswer:\n{answer}\n\nIs every claim in the answer supported by the context?", Grounded).supported

def is_useful(q, answer):  # ISUSE: does the answer address the question?
    return llm(f"Question: {q}\n\nAnswer: {answer}\n\nDoes the answer address the question?", Useful).useful

def rewrite(q, last_query):
    """Produce a better search query from the original question and the one that failed."""
    return llm(f"Original question: {q}\nFailed search query: {last_query}\nWrite a better standalone search query. Output only the query.").strip()


# ---- Pipelines ----

def self_rag(question, max_retries=2, paper=None):
    """Retrieve, grade, generate, verify; rewrite the query and retry on failure."""
    if not needs_retrieval(question):
        return llm(question)

    query = question
    for _ in range(max_retries + 1):  # hard cap prevents infinite rewrite loops
        docs = [d for d in retrieve(query, paper=paper) if is_relevant(question, d)]
        if not docs:
            query = rewrite(question, query)  # nothing relevant: retry with a new query
            continue

        answer = generate(question, docs)
        if is_grounded(answer, docs) and is_useful(question, answer):
            return answer
        query = rewrite(question, query)  # failed a check: retry with a new query

    return FALLBACK


def plain_rag(question, paper=None):
    """Baseline: retrieve and generate, no grading, rewriting or checks."""
    return generate(question, retrieve(question, paper=paper))


# ---- QASPER loading ----

def load_qasper(path, n_papers=100):
    """Paragraphs become chunks (gold evidence is paragraph text); QAs become eval questions."""
    papers = list(json.load(open(path)).items())[:n_papers]
    chunks, questions = [], []
    for pid, p in papers:
        for sec in p["full_text"]:
            for para in sec["paragraphs"]:
                if para.strip():
                    chunks.append({"text": para, "source": pid, "section": sec["section_name"]})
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


# ---- Evaluation ----

def evaluate(questions, answer_fn, k=5):
    """Retrieval recall@k, plus refusal rate on unanswerable vs answerable questions."""
    hits = n_ev = 0
    refused_unans = n_unans = refused_ans = n_ans = 0
    for q in questions:
        if q["evidence"]:
            n_ev += 1
            hits += any(d["text"] in q["evidence"] for d in retrieve(q["question"], k))
        refused = answer_fn(q["question"]).startswith("I couldn't find")
        if q["unanswerable"]:
            n_unans += 1; refused_unans += refused
        else:
            n_ans += 1; refused_ans += refused
    return {
        "recall@k": hits / max(n_ev, 1),
        "refused_on_unanswerable": refused_unans / max(n_unans, 1),  # want high
        "refused_on_answerable": refused_ans / max(n_ans, 1),        # want low
    }


if __name__ == "__main__":
    chunks, questions = load_qasper("qasper-dev-v0.3.json", n_papers=100)
    ingest(chunks)  # run once; ids come from enumerate, so re-running overwrites the same points

    sample = questions[:50]  # each question costs 10+ LLM calls with the full loop
    print("plain   :", evaluate(sample, plain_rag))
    print("self-rag:", evaluate(sample, self_rag))