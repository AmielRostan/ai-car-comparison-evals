from fastapi.testclient import TestClient

EXPECTED_CANDIDATES = [
    ("Volkswagen", "Tiguan Allspace", 2018, 2020),
    ("Volkswagen", "Taos", 2022, 2023),
    ("Honda", "Accord", 2017, None),
    ("Honda", "CR-V", 2016, 2018),
    ("Ford", "Kuga", 2017, 2019),
    ("Volkswagen", "Vento GLI", 2016, 2018),
    ("Toyota", "RAV4", 2016, 2018),
    ("Volkswagen", "Passat", 2017, 2018),
    ("Ford", "Territory", 2021, 2022),
    ("Chevrolet", "Captiva", 2017, 2017),
    ("Chevrolet", "Tracker", 2023, 2023),
]


def test_health(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_lists_exactly_the_requested_candidates(client: TestClient) -> None:
    response = client.get("/api/v1/vehicle-candidates")
    assert response.status_code == 200
    body = response.json()
    assert [
        (c["make"], c["name"], c["candidate_year_from"], c["candidate_year_to"]) for c in body
    ] == EXPECTED_CANDIDATES
    assert {c["review_status"] for c in body} == {"unreviewed"}
