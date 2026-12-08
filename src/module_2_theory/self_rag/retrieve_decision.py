from typing import Literal

from pydantic import BaseModel, Field
from config import COLLECTION_NAME, embeddings, llm, client
from qdrant_client import QdrantClient, models


RETRIEVAL_ROUTE_PROMPT = """\
You decide whether the user's question needs a search over the indexed Qasper research-paper collection.

Return RETRIEVE only when documents would improve the answer, especially when the question:
- asks about a specific paper, author, title, section, citation, result, conclusion, method, or evidence
- asks for facts that may be in the indexed papers
- asks about a topic where accuracy depends on the paper's exact wording
- depends on current or externally verified information

Return NO_RETRIEVE when:
- it is conversational, a greeting, or only needs general reasoning
- it is answerable from common knowledge or the model already knows it reliably
- it asks to rewrite, summarize, translate, or format text supplied in the question

If uncertain, return RETRIEVE. Be conservative: missing a needed document is more costly than an unnecessary search.

User question: {query}
"""

ANSWER_PROMPT = """\
Answer the question using only the supplied context.
If the context is insufficient, say that it does not contain enough evidence. 

Make sure you cite the source of the paper extracting the source from the given context.

Context:
{context}

Question: {query}
"""

DIRECT_PROMPT = """\
Answer the question directly from your own knowledge.

Question: {query}
"""


class RetrieveDecision(BaseModel):
    decision: Literal["RETRIEVE", "NO_RETRIEVE"] = Field(
        description="Whether external document retrieval is required"
    )
    reason: str = Field(description="Brief justification for the decision")


class RetrievalRouter:
    """Decides whether a query needs retrieval from the Qasper index."""

    def __init__(self, llm, prompt: str = RETRIEVAL_ROUTE_PROMPT, verbose:str = True):
        self.router = llm.with_structured_output(RetrieveDecision)
        self.prompt = prompt
        self.verbose = verbose

    def decide(self, query: str) -> RetrieveDecision:
        if self.verbose:
            print(f"Query : {query}")
        decision = self.router.invoke(self.prompt.format(query=query))
        if self.verbose:
            print(f"Decision: {decision.decision} | Reason: {decision.reason} \n")
        return decision


class RetrievalVectorSearch:
    """Hybrid dense + sparse retrieval over a Qdrant collection."""
    def __init__(self, embeddings=embeddings, client: QdrantClient = client, collection_name: str = COLLECTION_NAME, prefetch_limit: int = 30):
        if prefetch_limit < 1:
            raise ValueError("prefetch_limit must be at least 1")

        self.embeddings = embeddings
        self.client = client
        self.collection_name = collection_name
        self.prefetch_limit = prefetch_limit

    @staticmethod
    def build_filter(source: str | None = None, title: str | None = None):
        """Build a Qdrant filter for optional source and title constraints."""
        conditions = []
        if source:
            conditions.append(
                models.FieldCondition(key="metadata.source", match=models.MatchText(text=source))
            )
        if title:
            conditions.append(
                models.FieldCondition(key="metadata.title", match=models.MatchText(text=title))
            )
        return models.Filter(must=conditions) if conditions else None

    def retrieval(self, query: str, limit: int = 4, source: str | None = None, title: str | None = None):
        """Return the payload of the top chunks matching a query."""
        if not query or not query.strip():
            raise ValueError("query must not be empty")
        if limit < 1:
            raise ValueError("limit must be at least 1")

        query_dense = self.embeddings.embed_query(f"search_query: {query.strip()}")
        query_filter = self.build_filter(source=source, title=title)

        results = self.client.query_points(
            collection_name=self.collection_name,
            prefetch=[
                models.Prefetch(query=query_dense, using="dense", limit=self.prefetch_limit, filter=query_filter),
                models.Prefetch(query=models.Document(text=query, model="Qdrant/bm25"), using="sparse", limit=self.prefetch_limit, filter=query_filter),
            ],
            query=models.FusionQuery(fusion=models.Fusion.RRF),
            limit=limit,
        )
        return [point.payload for point in results.points]

    def search(self, query: str, limit: int = 4, source: str | None = None, title: str | None = None):
        """Alias for retrieval using a concise search-oriented name."""
        return self.retrieval(query, limit=limit, source=source, title=title)

class Generator:
    """Builds an answer prompt from retrieved documents and invokes an LLM."""

    NO_CONTEXT = "No relevant context was retrieved."

    def __init__(self, llm, prompt: str, retrieval_decision: str):
        if retrieval_decision == "RETRIEVE":
            if "{context}" not in prompt or "{query}" not in prompt:
                raise ValueError("prompt must contain {context} and {query} placeholders")
        self.llm = llm
        self.prompt = prompt
        self.retrieval_decision = retrieval_decision

    @staticmethod
    def format_context(docs: list[dict]) -> str:
        """Render docs as numbered, source-tagged chunks."""
        chunks = []
        for index, doc in enumerate(docs or [], start=1):
            page_content = (doc.get("page_content") or "").strip()
            if not page_content:
                continue
            source = (doc.get("metadata") or {}).get("source", "Unknown source")
            chunks.append(f"[Document {index} | Source: {source}]\n{page_content}")

        return "\n\n".join(chunks) if chunks else Generator.NO_CONTEXT

    def build_context_prompt(self, query: str, docs: list[dict]) -> str:
        """Fill the prompt template with context and query."""
        if not query or not query.strip():
            raise ValueError("query must not be empty")
        # print(self.format_context(docs))
        return self.prompt.format(context=self.format_context(docs), query=query.strip())

    def generate(self, query: str, docs: list[dict] | None):
        """Invoke the LLM on the filled prompt."""
        if self.retrieval_decision == "RETRIEVE":
            return self.llm.invoke(self.build_context_prompt(query, docs))
        elif self.retrieval_decision == "NO_RETRIEVE":
            prompt = self.prompt.format(query=query.strip())
            return self.llm.invoke(prompt)


if __name__ == '__main__':
    retrieval_router = RetrievalRouter(llm, prompt = RETRIEVAL_ROUTE_PROMPT)
    question = "explain Cross-lingual Pre-training Based Transfer for Zero-shot Neural Machine Translation"

    retrieval_decision = retrieval_router.decide(query = question)
    if retrieval_decision.decision == "RETRIEVE":
        retrieval_vector_search = RetrievalVectorSearch(embeddings=embeddings, client = client, collection_name = COLLECTION_NAME, prefetch_limit = 30)
        retrieved_docs = retrieval_vector_search.search(query=question, limit=4)
        print("-"*50, "\n")
        for doc in retrieved_docs:
            print(doc)
        print("-"*50, "\n")
        generator = Generator(llm, prompt=ANSWER_PROMPT, retrieval_decision=retrieval_decision.decision)
        generator_response = generator.generate(question, retrieved_docs)
        print("="*50)
        print(generator_response, "\n")
        print("="*50)
    elif retrieval_decision.decision == "NO_RETRIEVE":
        generator = Generator(llm, prompt = DIRECT_PROMPT, retrieval_decision=retrieval_decision.decision)
        generator_response = generator.generate(query=question, docs=None)
        print(generator_response, "\n")



