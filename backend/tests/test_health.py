from fastapi.testclient import TestClient

from app.main import app


def test_health() -> None:
    client = TestClient(app)
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["version"]


def test_web_apps_are_revalidated_on_every_load(tmp_path) -> None:
    from fastapi import FastAPI

    from app.main import RevalidatedStaticFiles

    (tmp_path / "index.html").write_text("<p>hi</p>")
    (tmp_path / "app.js").write_text("1")
    web = FastAPI()
    web.mount("/parent", RevalidatedStaticFiles(directory=str(tmp_path), html=True))
    client = TestClient(web)

    for path in ("/parent/", "/parent/app.js"):
        first = client.get(path)
        assert first.status_code == 200
        assert first.headers["cache-control"] == "no-cache"
        again = client.get(path, headers={"If-None-Match": first.headers["etag"]})
        assert again.status_code == 304
        assert again.headers["cache-control"] == "no-cache"
