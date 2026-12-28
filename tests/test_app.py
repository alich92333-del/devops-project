from app import app


def test_home_redirects_to_login():
    client = app.test_client()
    response = client.get("/", follow_redirects=False)

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")


def test_login_page():
    client = app.test_client()
    response = client.get("/login")

    assert response.status_code == 200
    assert b"Log in" in response.data


def test_health():
    client = app.test_client()
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json == {"status": "ok"}


def test_dashboard_requires_login():
    client = app.test_client()
    response = client.get("/dashboard")

    assert response.status_code == 302
    assert response.headers["Location"].startswith("/login?")
    assert "next=%2Fdashboard" in response.headers["Location"]
