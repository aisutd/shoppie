from normalizer import embeddings


products = [
    {
        "title": "Apple MacBook Air M5 13-inch",
        "brand": "Apple",
        "category": "laptop",
        "cpu": "Apple M5",
        "ram_gb": 16,
        "storage_gb": 512,
    },
    {
        "title": "HP Laptop Ryzen 5",
        "brand": "HP",
        "category": "laptop",
        "cpu": "Ryzen 5",
        "ram_gb": 16,
        "storage_gb": 512,
    },
    {
        "title": "Dell Latitude 5420",
        "brand": "Dell",
        "category": "laptop",
        "cpu": "Intel i5",
        "ram_gb": 8,
        "storage_gb": 256,
    }
]

query = "apple laptop with m5 and 16gb ram"


def test_semantic_scores_batch_query_and_product_text(monkeypatch):
    class Encoder:
        def encode(self, texts, **options):
            assert texts[0] == query
            assert "RAM: 16GB" in texts[1]
            assert "Dell Latitude" in texts[3]
            assert options["normalize_embeddings"]
            return [[1., 0.], [1., 0.], [0.6, 0.8], [0., 1.]]

    monkeypatch.setattr(embeddings, "_model", Encoder)
    assert embeddings.semantic_scores(query, products) == [1., 0.6, 0.]
