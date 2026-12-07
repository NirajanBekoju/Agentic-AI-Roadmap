from langchain_ollama import ChatOllama, OllamaEmbeddings
from qdrant_client import QdrantClient, models

COLLECTION_NAME = "qasper_vector_collections"

embeddings = OllamaEmbeddings(model = "nomic-embed-text:v1.5")
llm = ChatOllama(
    model = "qwen3.5:9b",
    num_ctx = 8192, # context window, keeps VRAM usage safe
    client_kwargs={"timeout" : 120}, # 120 seconds in timeout
    temperature=0
)

client = QdrantClient("http://localhost:6333") # Connect to existing Qdrant instance