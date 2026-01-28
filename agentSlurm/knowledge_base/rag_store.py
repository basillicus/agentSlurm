
import os
import glob
from typing import List, Dict, Any, Optional
from pathlib import Path
import chromadb
from chromadb.utils import embedding_functions
from langchain.text_splitter import RecursiveCharacterTextSplitter
from agentSlurm.models.job_context import RetrievedDocument

class RAGStore:
    """
    Manages the Retrieval-Augmented Generation (RAG) system using ChromaDB.
    Handles document ingestion and retrieval of relevant context.
    """

    def __init__(self, db_path: Optional[str] = None):
        if db_path is None:
            self.db_path = str(Path.home() / ".agentslurm" / "rag_db")
        else:
            self.db_path = db_path
            
        # Ensure db directory exists
        Path(self.db_path).mkdir(parents=True, exist_ok=True)
        
        # Initialize ChromaDB client (Persistent)
        self.client = chromadb.PersistentClient(path=self.db_path)
        
        # Use a standard, open-source embedding function (all-MiniLM-L6-v2)
        # This runs locally and doesn't require an API key
        self.embedding_fn = embedding_functions.SentenceTransformerEmbeddingFunction(
            model_name="all-MiniLM-L6-v2"
        )
        
        # Get or create the collection
        self.collection = self.client.get_or_create_collection(
            name="hpc_knowledge_base",
            embedding_function=self.embedding_fn
        )
        
        self.text_splitter = RecursiveCharacterTextSplitter(
            chunk_size=1000,
            chunk_overlap=200
        )

    def ingest_documents(self, source_dir: str, file_pattern: str = "**/*.md") -> int:
        """
        Ingest documents from a directory into the vector store.
        
        Args:
            source_dir: Directory containing documents
            file_pattern: Glob pattern to match files (default: **/*.md)
            
        Returns:
            Number of chunks added
        """
        source_path = Path(source_dir)
        if not source_path.exists():
            print(f"Warning: Source directory {source_dir} does not exist.")
            return 0
            
        files = glob.glob(str(source_path / file_pattern), recursive=True)
        print(f"Found {len(files)} files to ingest from {source_dir}")
        
        total_chunks = 0
        
        for file_path in files:
            try:
                with open(file_path, 'r', encoding='utf-8') as f:
                    content = f.read()
                    
                chunks = self.text_splitter.split_text(content)
                
                if not chunks:
                    continue
                    
                ids = [f"{Path(file_path).name}_{i}" for i in range(len(chunks))]
                metadatas = [{"source": file_path, "chunk_index": i} for i in range(len(chunks))]
                
                self.collection.add(
                    documents=chunks,
                    metadatas=metadatas,
                    ids=ids
                )
                total_chunks += len(chunks)
                
            except Exception as e:
                print(f"Error ingesting file {file_path}: {e}")
                
        print(f"Ingested {total_chunks} chunks into RAG store.")
        return total_chunks

    def retrieve(self, query: str, n_results: int = 3) -> List[RetrievedDocument]:
        """
        Retrieve relevant documents for a given query.
        
        Args:
            query: The search query string
            n_results: Number of documents to retrieve
            
        Returns:
            List of RetrievedDocument objects
        """
        if self.collection.count() == 0:
            return []
            
        results = self.collection.query(
            query_texts=[query],
            n_results=n_results
        )
        
        retrieved_docs = []
        
        # ChromaDB returns lists of lists (one list per query)
        # Since we only send one query, we take the first element of each result list
        if results['documents']:
            docs = results['documents'][0]
            metadatas = results['metadatas'][0] if results['metadatas'] else [{}] * len(docs)
            distances = results['distances'][0] if results['distances'] else [0.0] * len(docs)
            
            for i, doc_content in enumerate(docs):
                # Convert distance to a similarity score (approximate)
                # Chroma uses L2 distance by default (lower is better)
                # Simple inversion for display purposes: 1 / (1 + distance)
                score = 1.0 / (1.0 + distances[i])
                
                retrieved_docs.append(RetrievedDocument(
                    content=doc_content,
                    source=metadatas[i].get('source', 'unknown'),
                    relevance_score=score,
                    metadata=metadatas[i]
                ))
                
        return retrieved_docs
