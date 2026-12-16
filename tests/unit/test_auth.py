"""API-key authentication (app/auth.py).

Every request here is rejected or accepted before any view touches the
database, so these run without Postgres.
"""

import pytest

from app.auth import parse_api_keys

KEY = "unit-test-key-1"
OTHER_KEY = "unit-test-key-2"


def make_app(**overrides):
    from app import create_app
    from app.config import Config

    settings = {"APP_ENV": "production", "BACKDOCK_API_KEYS_RAW": KEY, "AUTH_DISABLED_RAW": None, "SECRET_KEY": None}
    settings.update(overrides)
    application = create_app(type("AuthTestConfig", (Config,), settings))
    application.config["TESTING"] = True
    return application


@pytest.fixture
def auth_app():
    return make_app()


@pytest.fixture
def anon(auth_app):
    return auth_app.test_client()


def login(test_client, key=KEY, **kwargs):
    return test_client.post("/login", data={"api_key": key, "next": "/"}, base_url="https://localhost", **kwargs)


class TestParseApiKeys:
    def test_splits_on_commas_and_drops_blanks(self):
        assert parse_api_keys(" a , b,,c ") == ["a", "b", "c"]

    def test_missing_value_is_no_keys(self):
        assert parse_api_keys(None) == []
        assert parse_api_keys("") == []


class TestHeaderAuthentication:
    def test_api_request_without_a_key_is_401_with_challenge(self, anon):
        response = anon.get("/scans", headers={"Accept": "application/json"})

        assert response.status_code == 401
        assert response.is_json
        assert response.headers["WWW-Authenticate"].startswith("Bearer")

    def test_browser_without_a_key_is_redirected_to_login(self, anon):
        response = anon.get("/v2/style-tile", headers={"Accept": "text/html"})

        assert response.status_code == 302
        assert response.headers["Location"].startswith("/login?next=/v2/style-tile")

    @pytest.mark.parametrize(
        "headers",
        [{"Authorization": f"Bearer {KEY}"}, {"Authorization": f"bearer {KEY}"}, {"X-API-Key": KEY}],
    )
    def test_valid_key_is_accepted(self, anon, headers):
        assert anon.get("/v2/style-tile", headers=headers).status_code == 200

    @pytest.mark.parametrize(
        "headers", [{"Authorization": "Bearer wrong"}, {"X-API-Key": "wrong"}, {"Authorization": f"Basic {KEY}"}]
    )
    def test_invalid_key_is_rejected(self, anon, headers):
        response = anon.get("/v2/style-tile", headers={"Accept": "application/json", **headers})

        assert response.status_code == 401

    def test_any_configured_key_works_for_rotation(self):
        test_client = make_app(BACKDOCK_API_KEYS_RAW=f"{KEY}, {OTHER_KEY}").test_client()

        assert test_client.get("/v2/style-tile", headers={"X-API-Key": OTHER_KEY}).status_code == 200

    def test_state_changing_api_routes_are_protected(self, anon):
        response = anon.patch(
            "/orders/00000000-0000-0000-0000-000000000000/labels/00000000-0000-0000-0000-000000000000",
            json={"lot_number": "X"},
        )

        assert response.status_code == 401

    def test_unknown_routes_require_auth_too(self, anon):
        """Don't let an anonymous caller map which routes exist."""
        response = anon.get("/no-such-route", headers={"Accept": "application/json"})

        assert response.status_code == 401


class TestExemptRoutes:
    def test_liveness_probe_needs_no_key(self, anon):
        response = anon.get("/healthz")

        assert response.status_code == 200
        assert response.get_json() == {"status": "ok"}

    def test_login_page_needs_no_key(self, anon):
        assert anon.get("/login").status_code == 200

    def test_static_files_need_no_key(self, anon):
        assert anon.get("/static/css/style.css").status_code == 200


class TestFailClosed:
    def test_production_without_keys_serves_nothing(self):
        test_client = make_app(BACKDOCK_API_KEYS_RAW=None).test_client()

        response = test_client.get("/v2/style-tile")

        assert response.status_code == 503
        assert test_client.get("/healthz").status_code == 200

    def test_auth_disabled_is_honoured_in_test(self):
        test_client = make_app(APP_ENV="test", BACKDOCK_API_KEYS_RAW=None, AUTH_DISABLED_RAW="true").test_client()

        assert test_client.get("/v2/style-tile").status_code == 200

    def test_auth_disabled_is_honoured_in_development(self):
        test_client = make_app(APP_ENV="development", AUTH_DISABLED_RAW="true").test_client()

        assert test_client.get("/v2/style-tile").status_code == 200

    @pytest.mark.parametrize("environment", ["production", "staging", "", "PRODUCTION"])
    def test_auth_disabled_is_ignored_outside_dev_and_test(self, environment):
        test_app = make_app(APP_ENV=environment, AUTH_DISABLED_RAW="true")

        assert test_app.config["AUTH_DISABLED"] is False
        assert test_app.test_client().get("/v2/style-tile", headers={"Accept": "application/json"}).status_code == 401

    def test_missing_app_env_means_production(self):
        test_app = make_app(APP_ENV=None, AUTH_DISABLED_RAW="true")

        assert test_app.config["APP_ENV"] == "production"
        assert test_app.config["AUTH_DISABLED"] is False


class TestBrowserSession:
    def test_login_with_a_valid_key_sets_a_hardened_session_cookie(self, anon):
        response = login(anon)

        assert response.status_code == 302
        assert response.headers["Location"] == "/"
        cookie = response.headers["Set-Cookie"]
        assert cookie.startswith("backdock_session=")
        assert "HttpOnly" in cookie
        assert "Secure" in cookie
        assert "SameSite=Lax" in cookie
        assert KEY not in cookie

    def test_session_cookie_authenticates_pages(self, anon):
        login(anon)

        assert anon.get("/v2/style-tile", base_url="https://localhost").status_code == 200

    def test_cookie_is_not_marked_secure_in_development(self):
        response = login(make_app(APP_ENV="development").test_client())

        assert "Secure" not in response.headers["Set-Cookie"]

    def test_login_with_a_wrong_key_is_rejected(self, anon):
        response = login(anon, key="wrong")

        assert response.status_code == 401
        assert "Set-Cookie" not in response.headers

    @pytest.mark.parametrize("target", ["//evil.example/", "https://evil.example/", "/\\evil.example"])
    def test_login_never_redirects_off_site(self, anon, target):
        response = anon.post("/login", data={"api_key": KEY, "next": target}, base_url="https://localhost")

        assert response.headers["Location"] == "/"

    def test_removing_a_key_ends_its_sessions(self):
        test_app = make_app(SECRET_KEY="fixed-secret-for-this-test")
        test_client = test_app.test_client()
        login(test_client)

        test_app.config["BACKDOCK_API_KEYS"] = [OTHER_KEY]

        response = test_client.get(
            "/v2/style-tile", base_url="https://localhost", headers={"Accept": "application/json"}
        )
        assert response.status_code == 401

    def test_cross_site_form_post_with_a_session_is_rejected(self, anon):
        login(anon)

        response = anon.post(
            "/v2/orders/scan", base_url="https://localhost", headers={"Origin": "https://evil.example"}
        )

        assert response.status_code == 403

    def test_same_site_form_post_with_a_session_is_allowed(self, anon):
        login(anon)

        # No file: gets past authentication and fails the route's own check.
        response = anon.post("/v2/orders/scan", base_url="https://localhost", headers={"Origin": "https://localhost"})

        assert response.status_code == 400

    def test_cross_site_login_is_rejected(self, anon):
        response = login(anon, headers={"Origin": "https://evil.example"})

        assert response.status_code == 403
        assert "Set-Cookie" not in response.headers

    def test_logout_ends_the_session(self, anon):
        login(anon)

        anon.post("/logout", base_url="https://localhost")

        response = anon.get("/v2/style-tile", base_url="https://localhost", headers={"Accept": "application/json"})
        assert response.status_code == 401
