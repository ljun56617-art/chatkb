"""向量层嵌入函数：按 config 选 Ollama，批量调 /api/embed，collection 名带模型后缀。"""
import json
import os
import sys
import unittest
from unittest import mock

import httpx

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from server import vector_store  # noqa: E402

_RealClient = httpx.Client


class OllamaEmbeddingTests(unittest.TestCase):
    def setUp(self):
        vector_store._embedding = None
        vector_store._collection = None

    def tearDown(self):
        vector_store._embedding = None
        vector_store._collection = None

    def test_batches_requests_and_concatenates_embeddings(self):
        calls = []

        def handler(request: httpx.Request):
            body = json.loads(request.content)
            calls.append(body)
            return httpx.Response(200, json={"embeddings": [[float(len(t))] * 3 for t in body["input"]]})

        with mock.patch.object(vector_store.httpx, "Client",
                               lambda **kw: _RealClient(transport=httpx.MockTransport(handler))):
            ef = vector_store.OllamaEmbedding(model="bge-m3", base_url="http://ollama.test")
            vectors = ef([f"t{i}" for i in range(20)])
        self.assertEqual(len(vectors), 20)
        self.assertEqual([len(c["input"]) for c in calls], [16, 4])
        self.assertTrue(all(c["model"] == "bge-m3" for c in calls))
        self.assertTrue(all(c.get("keep_alive") for c in calls))
        self.assertEqual(str(calls and "http://ollama.test/api/embed"), "http://ollama.test/api/embed")

    def test_config_selects_ollama_and_suffixes_collection(self):
        with mock.patch.object(vector_store, "_vector_config", return_value={"provider": "ollama", "model": "bge-m3"}):
            self.assertEqual(vector_store.describe_embedding(), "ollama:bge-m3")
            self.assertEqual(vector_store._collection_name("knowledge_code"), "knowledge_code__bge-m3")

    def test_no_config_keeps_default(self):
        with mock.patch.object(vector_store, "_vector_config", return_value={}):
            self.assertIn("MiniLM", vector_store.describe_embedding())
            self.assertEqual(vector_store._collection_name("knowledge_code"), "knowledge_code")


if __name__ == "__main__":
    unittest.main()
