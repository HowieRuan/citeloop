"""Offline smoke tests (no network, no embeddings). Run: python -m pytest / python -m unittest."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path


class ChunkerTests(unittest.TestCase):
    def test_chunking_respects_sentences_and_size(self) -> None:
        from citeloop.chunker import structured_chunk

        text = "First sentence. " * 400
        chunks = structured_chunk(text, target=500, overlap=50)
        self.assertGreater(len(chunks), 1)
        for chunk in chunks:
            self.assertGreater(len(chunk), 40)
            self.assertLessEqual(len(chunk), 700)

    def test_references_stripped(self) -> None:
        from citeloop.chunker import strip_references

        body = "Results show a clear effect. " * 50
        text = body + "\n\nReferences\n1. A. Author, Journal 1, 1 (2020)."
        self.assertNotIn("Author, Journal", strip_references(text))

    def test_contextual_header(self) -> None:
        from citeloop.chunker import contextualize

        output = contextualize("Body.", title="A paper", year="2024", venue="Journal")
        self.assertTrue(output.startswith("[A paper | 2024 | Journal]"))


class ReferenceNormalizationTests(unittest.TestCase):
    def test_doi_normalization(self) -> None:
        from citeloop.scholar import normalize_doi

        self.assertEqual(normalize_doi("https://doi.org/10.1038/NATURE12373"), "10.1038/nature12373")
        self.assertEqual(normalize_doi("doi:10.1371/journal.pone.0000308."), "10.1371/journal.pone.0000308")
        self.assertIsNone(normalize_doi("not a doi"))

    def test_arxiv_normalization(self) -> None:
        from citeloop.scholar import normalize_arxiv

        self.assertEqual(normalize_arxiv("https://arxiv.org/abs/2401.01234"), "2401.01234")
        self.assertEqual(normalize_arxiv("arXiv:2401.01234v2"), "2401.01234")


class StoreTests(unittest.TestCase):
    def test_schema_and_stats(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            from citeloop.store import Store

            store = Store(Path(directory) / "test.db")
            try:
                self.assertEqual(store.stats(), {"documents": 0, "chunks": 0, "vectors": 0})
            finally:
                store.close()

    def test_duplicate_detection(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            from citeloop.store import Store

            store = Store(Path(directory) / "test.db")
            try:
                store.conn.execute(
                    "INSERT INTO chunks (doc_name, chunk_index, text, text_hash) VALUES (?, 0, ?, ?)",
                    ("M1234567_Test et al. - 2024 - A title", "10.1234/example appears here", "h1"),
                )
                store.conn.execute(
                    "INSERT INTO documents (doc_name, doi, title, year, venue, source) VALUES (?, ?, ?, ?, ?, ?)",
                    ("M1234567_Test et al. - 2024 - A title", "10.1234/example", "A title", "2024", "J", "test"),
                )
                store.conn.commit()
                self.assertEqual(store.find_duplicate("10.1234/example"), "M1234567_Test et al. - 2024 - A title")
                self.assertEqual(store.find_duplicate("", "M1234567_Test et al. - 2024 - A title"),
                                 "M1234567_Test et al. - 2024 - A title")
            finally:
                store.close()


class ConfigTests(unittest.TestCase):
    def test_env_override(self) -> None:
        from citeloop.config import Config

        old = os.environ.get("CITELOOP_HOME")
        os.environ["CITELOOP_HOME"] = str(Path(tempfile.gettempdir()) / "citeloop-test-home")
        try:
            config = Config()
            self.assertTrue(str(config.home).endswith("citeloop-test-home"))
            self.assertEqual(config.embed_batch, 10)
        finally:
            if old is None:
                os.environ.pop("CITELOOP_HOME", None)
            else:
                os.environ["CITELOOP_HOME"] = old


if __name__ == "__main__":
    unittest.main()
