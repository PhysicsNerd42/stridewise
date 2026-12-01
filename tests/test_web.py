from stridewise import web


def test_password_protects_pages(monkeypatch):
    monkeypatch.setenv("STRIDEWISE_PASSWORD", "s3cret")
    c = web.app.test_client()
    assert c.get("/settings").status_code == 401
    assert c.get("/api/health").status_code == 200
    ok = c.get("/api/status", headers={"Authorization": "Basic YW55OnMzY3JldA=="})  # any:s3cret
    assert ok.status_code == 200


def test_reports_outside_the_folder_are_refused():
    assert web.app.test_client().get("/reports/../config.yaml").status_code == 404


def test_favicon(monkeypatch):
    monkeypatch.delenv("STRIDEWISE_PASSWORD", raising=False)
    c = web.app.test_client()
    assert c.get("/favicon.ico").status_code == 200
    assert c.get("/static/favicon.svg").status_code == 200
    assert b'href="/static/favicon.svg"' in c.get("/settings").data


def test_theme_toggle_and_static_site():
    from stridewise.templating import render_template

    page = web.app.test_client().get("/settings").data
    assert b'id="theme"' in page and b'href="/checkin"' in page
    static = render_template("welcome.html", assets="assets/", static_site=True, key=False,
                             status={"last_error": None})
    assert 'id="theme"' in static and "demo-banner" in static
    assert 'href="/checkin"' not in static and 'id="refresh"' not in static
