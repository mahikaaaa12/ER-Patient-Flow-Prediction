"""
==============================================================================
Embedding Service Module
==============================================================================
Provides reusable vector embedding generation using SentenceTransformers
(all-MiniLM-L6-v2) for semantic text search and similarity comparisons.

Features:
- Configurable model name via RAGSettings (default: all-MiniLM-L6-v2)
- Lazy model loading (initializes model strictly on-demand, loaded once per process)
- Vector dimension verification (384-dimensional dense vectors)
- Batch document embedding and query embedding methods
- Cosine similarity computation between text passages
- Completely isolated from TensorFlow, XGBoost, and FastAPI startup routines
"""

import logging
import threading
from typing import List, Union, Optional
import numpy as np

from .config import rag_settings

logger = logging.getLogger("erflow.rag.embeddings")


class EmbeddingEngine:
    """
    Reusable embedding service wrapping SentenceTransformers for semantic search.
    Implements lazy initialization so the model is loaded only when first invoked.
    """

    def __init__(self, model_name: Optional[str] = None):
        self.model_name = model_name or rag_settings.EMBEDDING_MODEL_NAME
        self.target_dimension = rag_settings.EMBEDDING_DIMENSION
        self._model = None
        self._is_loaded = False
        self._load_lock = threading.Lock()

    def load_model(self):
        """
        Lazily loads the SentenceTransformer model into memory if not already initialized.
        Prefers local HuggingFace cache (`local_files_only=True`) to avoid network stalls
        on startup/first-query latency, falling back to download only if uncached.
        """
        if self._is_loaded and self._model is not None:
            return self._model

        with self._load_lock:
            if self._is_loaded and self._model is not None:
                return self._model

            logger.info(f"[EmbeddingEngine] Lazily loading SentenceTransformer model '{self.model_name}'...")
            try:
                from sentence_transformers import SentenceTransformer
                try:
                    self._model = SentenceTransformer(self.model_name, local_files_only=True)
                except Exception as local_err:
                    logger.info(
                        f"[EmbeddingEngine] Local cache load unavailable for '{self.model_name}' ({local_err}); "
                        "attempting standard model resolution..."
                    )
                    self._model = SentenceTransformer(self.model_name)
                self._is_loaded = True
                logger.info(
                    f"[EmbeddingEngine] Successfully initialized '{self.model_name}'. "
                    f"Vector dimension: {self.dimension}"
                )
            except Exception as e:
                logger.error(f"[EmbeddingEngine] Failed to load SentenceTransformer model '{self.model_name}': {e}")
                raise RuntimeError(f"Embedding model initialization failed: {e}") from e

        return self._model

    @property
    def is_loaded(self) -> bool:
        """Returns True if the underlying model is initialized in memory."""
        return self._is_loaded

    @property
    def dimension(self) -> int:
        """
        Returns the vector embedding dimension (e.g. 384 for all-MiniLM-L6-v2).
        """
        if self._model is not None:
            try:
                if hasattr(self._model, "get_embedding_dimension"):
                    return self._model.get_embedding_dimension()
                elif hasattr(self._model, "get_sentence_embedding_dimension"):
                    return self._model.get_sentence_embedding_dimension()
            except Exception:
                pass
        return self.target_dimension

    def embed_text(self, text: str) -> List[float]:
        """
        Generates a normalized embedding vector for a single text string.

        Args:
            text (str): Input text or search query.

        Returns:
            List[float]: 384-dimensional vector representation.
        """
        if not text or not text.strip():
            return [0.0] * self.dimension

        model = self.load_model()
        vector = model.encode(text.strip(), convert_to_numpy=True, normalize_embeddings=True)
        return vector.tolist()

    def embed_documents(self, texts: List[str], batch_size: int = 32) -> List[List[float]]:
        """
        Generates normalized embedding vectors for a list of document passages in batches.

        Args:
            texts (List[str]): List of text passages.
            batch_size (int): Batch size for GPU/CPU vector encoding.

        Returns:
            List[List[float]]: List of 384-dimensional vector embeddings.
        """
        if not texts:
            return []

        clean_texts = [t.strip() if t and t.strip() else " " for t in texts]
        model = self.load_model()
        
        vectors = model.encode(
            clean_texts,
            batch_size=batch_size,
            convert_to_numpy=True,
            normalize_embeddings=True,
            show_progress_bar=False
        )
        return vectors.tolist()

    def compute_similarity(self, text1: str, text2: str) -> float:
        """
        Computes cosine similarity between two text strings (range: 0.0 to 1.0).

        Args:
            text1 (str): First text passage.
            text2 (str): Second text passage.

        Returns:
            float: Cosine similarity score (higher indicates greater semantic similarity).
        """
        v1 = np.array(self.embed_text(text1), dtype=np.float32)
        v2 = np.array(self.embed_text(text2), dtype=np.float32)

        norm1 = np.linalg.norm(v1)
        norm2 = np.linalg.norm(v2)

        if norm1 == 0 or norm2 == 0:
            return 0.0

        similarity = float(np.dot(v1, v2) / (norm1 * norm2))
        return round(max(0.0, min(1.0, similarity)), 4)


# Singleton instance for reusable embedding service
embedding_engine = EmbeddingEngine()
