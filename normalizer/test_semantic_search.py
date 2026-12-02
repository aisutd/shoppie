from normalizer import semantic_search


products = [
    {
        "title": "Apple MacBook Air M5 13-inch",
        "brand": "Apple",
        "category": "laptop",
        "cpu": "Apple M5",
        "ram_gb": 16,
        "storage_gb": 512,
        "price": 1149.00,
    },
    {
        "title": "Apple MacBook Air M5 13-inch 8GB",
        "brand": "Apple",
        "category": "laptop",
        "cpu": "Apple M5",
        "ram_gb": 8,
        "storage_gb": 512,
        "price": 999.00,
    },
    {
        "title": "HP Laptop Ryzen 5",
        "brand": "HP",
        "category": "laptop",
        "cpu": "Ryzen 5",
        "ram_gb": 16,
        "storage_gb": 512,
        "price": 638.99,
    },
]


query = "apple laptop with m5 and 16gb ram"

filters = {
    "brand": "Apple",
    "cpu": "M5",
    "ram_gb": 16,
    "max_price": 1200,
}


def test_semantic_search_scores_only_matching_specs(monkeypatch):
    def score(text, product):
        assert text == query
        assert product == products[0]
        return 0.9

    monkeypatch.setattr(semantic_search, "semantic_score", score)
    assert semantic_search.search_products(query, products, filters) == [
        {"product": products[0], "semantic_score": 0.9}
    ]
