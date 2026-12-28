from app.core.relevance import models, score, tokens
import os
from typing import List, Dict, Any, Optional
from threading import Lock
from time import monotonic
from app.providers.base import VectorStore, EmbeddingProvider
from app.providers.embedding_provider import GeminiEmbeddingProvider
from app.core.logging import logger

class ChromaVectorStore(VectorStore):
    """
    ChromaDB vector store implementation with strict company_id isolation.
    """

    def __init__(
        self,
        persist_directory: Optional[str] = None,
        embedding_provider: Optional[EmbeddingProvider] = None,
        collection_name: str = "voxaide_knowledge"
    ):
        base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        self.persist_directory = persist_directory or os.getenv("CHROMA_DIRECTORY") or os.path.join(base_dir, "data", "chroma")
        os.makedirs(self.persist_directory, exist_ok=True)

        self.embedding_provider = embedding_provider or GeminiEmbeddingProvider()
        self.collection_name = collection_name
        self._collection = None
        self._open_lock = Lock()

    @property
    def collection(self):
        # The embedded Rust runtime must start in the worker, after Gunicorn forks.
        with self._open_lock:
            if self._collection is None:
                started = monotonic()
                import chromadb
                self.client = chromadb.PersistentClient(
                    path=self.persist_directory,
                    settings=chromadb.config.Settings(anonymized_telemetry=False)
                )
                self._collection = self.client.get_or_create_collection(
                    name=self.collection_name,
                    metadata={"description": "Multi-tenant company knowledge base"}
                )
                logger.info("Knowledge index opened", duration_ms=round((monotonic() - started) * 1000))
            return self._collection

    def open_index(self):
        """Initialize this worker's local knowledge index without a model call."""
        return self.collection

    def add_documents(self, company_id: str, documents: List[Dict[str, Any]]):
        """
        Embed and index chunks into the collection.
        CRITICAL: Validates that every chunk has metadata['company_id'] == company_id.
        """
        if not documents:
            return

        ids = []
        texts = []
        metadatas = []

        for doc in documents:
            chunk_id = doc["id"]
            text = doc["text"]
            meta = doc.get("metadata", {}).copy()
            meta["company_id"] = company_id
            if "document_id" in doc:
                meta["document_id"] = doc["document_id"]
            if "document_name" in doc:
                meta["document_name"] = doc["document_name"]
            if "chunk_index" in doc:
                meta["chunk_index"] = int(doc["chunk_index"])

            ids.append(chunk_id)
            texts.append(text)
            metadatas.append(meta)

        embeddings = self.embedding_provider.embed_documents(texts)

        self.collection.upsert(
            ids=ids,
            documents=texts,
            metadatas=metadatas,
            embeddings=embeddings
        )
        logger.info("Indexed ChromaDB chunks", count=len(ids))

    def _compute_keyword_score(self, query: str, text: str) -> float:
        return score(query, text)

    def small_workspace_chunks(self, company_id):
        """Return all compact evidence, or None when the index must rank it."""
        rows = self.collection.get(where={"company_id": company_id}, limit=5, include=["documents", "metadatas"])
        if len(rows["ids"]) >= 5 or sum(len(text) for text in rows["documents"]) > 6000:
            return None
        return [
            {"content": text, "document_name": meta.get("document_name", "Document"),
             "document_id": meta["document_id"], "chunk_id": chunk_id}
            for chunk_id, text, meta in zip(rows["ids"], rows["documents"], rows["metadatas"])
            if meta.get("company_id") == company_id and meta.get("document_id")
        ]

    def similarity_search(
        self,
        company_id: str,
        query: str,
        top_k: int = 6
    ) -> List[Dict[str, Any]]:
        """
        Hybrid similarity search combining semantic vector proximity and keyword matching.
        Reject chunks missing an explicitly named alphanumeric model.
        """
        if not company_id:
            raise ValueError("company_id is required for similarity search.")

        # A brand-new or empty workspace has nothing to rank. KnowledgeService
        # can still restore this tenant's saved chunks and retry after a restart.
        if not self.collection.get(where={"company_id": company_id}, limit=1, include=[])["ids"]:
            return []

        query_embedding = self.embedding_provider.embed_text(query)

        # Retrieve a broader candidate pool for hybrid re-ranking
        candidate_k = max(top_k * 3, 12)
        results = self.collection.query(
            query_embeddings=[query_embedding],
            n_results=candidate_k,
            where={"company_id": company_id}
        )

        required_models = models(tokens(query))
        candidates = []
        if results and results.get("documents") and results["documents"][0]:
            docs = results["documents"][0]
            metas = results["metadatas"][0] if results.get("metadatas") else [{}] * len(docs)
            ids = results["ids"][0] if results.get("ids") else [""] * len(docs)
            distances = results["distances"][0] if results.get("distances") else [0.0] * len(docs)

            for doc_text, meta, chunk_id, dist in zip(docs, metas, ids, distances):
                vector_sim = round(1.0 / (1.0 + float(dist)), 4) if dist is not None else 0.5
                if required_models and not required_models.issubset(tokens(doc_text)):
                    continue
                keyword_sim = self._compute_keyword_score(query, doc_text)
                
                # Hybrid score blending vector similarity and keyword overlap
                hybrid_score = round((0.4 * vector_sim) + (0.6 * keyword_sim), 4)

                candidates.append({
                    "text": doc_text,
                    "content": doc_text,
                    "document_name": meta.get("document_name", "Document"),
                    "source": meta.get("document_name", "Document"),
                    "document_id": meta.get("document_id", ""),
                    "chunk_id": chunk_id,
                    "id": chunk_id,
                    "relevance_score": hybrid_score,
                    "vector_score": vector_sim,
                    "keyword_score": keyword_sim,
                    "metadata": meta
                })

        # Rank candidates by hybrid score descending
        candidates.sort(key=lambda x: x["relevance_score"], reverse=True)
        return candidates[:top_k]

    def delete_document(self, company_id: str, document_id: str):
        """Delete all chunks belonging to document_id under company_id."""
        self.collection.delete(
            where={
                "$and": [
                    {"company_id": company_id},
                    {"document_id": document_id}
                ]
            }
        )
        logger.info("Deleted document chunks")

    def delete_company_namespace(self, company_id: str):
        """Delete all knowledge chunks belonging to company_id."""
        self.collection.delete(where={"company_id": company_id})
        logger.info("Deleted knowledge namespace")
