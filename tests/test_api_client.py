import httpx
import pytest

from moneyball.api_football import ApiError, ApiFootball, PlanLimit, QuotaExhausted


def client(handler, **kw):
    return ApiFootball("k", min_interval=0, transport=httpx.MockTransport(handler), **kw)


def test_pages_follow_paging_and_send_key():
    seen = []

    def handler(req):
        seen.append((req.headers["x-apisports-key"], req.url.params["page"]))
        page = int(req.url.params["page"])
        return httpx.Response(200, json={"errors": [], "paging": {"current": page, "total": 3}, "response": []})

    with client(handler) as api:
        assert [p for p, _ in api.pages("players", league=71, season=2026)] == [1, 2, 3]
    assert seen == [("k", "1"), ("k", "2"), ("k", "3")]


def test_quota_error_in_200_body():
    body = {"errors": {"requests": "You have reached the request limit for the day"}, "response": []}
    with client(lambda r: httpx.Response(200, json=body)) as api, pytest.raises(QuotaExhausted):
        api.get("players")


def test_other_error_in_body():
    body = {"errors": {"token": "Error/Missing application key"}, "response": []}
    with client(lambda r: httpx.Response(200, json=body)) as api, pytest.raises(ApiError) as e:
        api.get("players")
    assert not isinstance(e.value, QuotaExhausted)


def test_retries_on_429_then_succeeds():
    calls = iter([httpx.Response(429), httpx.Response(200, json={"errors": [], "response": [1]})])
    with client(lambda r: next(calls)) as api:
        assert api.get("leagues", id=71)["response"] == [1]
        assert api.requests_used == 2


def test_run_ceiling():
    with client(lambda r: httpx.Response(200, json={"errors": [], "response": []}), max_requests=1) as api:
        api.get("leagues")
        with pytest.raises(QuotaExhausted):
            api.get("leagues")


def test_plan_error_explains_season():
    body = {"errors": {"plan": "Free plans do not have access to this season, try from 2022 to 2024."}, "response": []}
    with client(lambda r: httpx.Response(200, json=body)) as api, pytest.raises(ApiError) as e:
        api.get("players", league=71, season=2026)
    assert "--season" in str(e.value) and not isinstance(e.value, QuotaExhausted)


def test_page_cap_stops_paging_quietly():
    def handler(req):
        page = int(req.url.params["page"])
        if page > 3:
            return httpx.Response(200, json={"errors": {"plan": "Free plans are limited to a maximum value of 3 for the Page parameter"}, "response": []})
        return httpx.Response(200, json={"errors": [], "paging": {"current": page, "total": 58}, "response": []})

    with client(handler) as api:
        assert [p for p, _ in api.pages("players", league=71, season=2024)] == [1, 2, 3]


def test_plan_season_error_is_plan_limit():
    body = {"errors": {"plan": "Free plans do not have access to this season, try from 2022 to 2024."}, "response": []}
    with client(lambda r: httpx.Response(200, json=body)) as api, pytest.raises(PlanLimit):
        api.get("players", league=71, season=2026)


def test_page_cap_is_remembered():
    calls = []

    def handler(req):
        page = int(req.url.params["page"])
        calls.append(page)
        if page > 3:
            return httpx.Response(200, json={"errors": {"plan": "Free plans are limited to a maximum value of 3 for the Page parameter"}, "response": []})
        return httpx.Response(200, json={"errors": [], "paging": {"current": page, "total": 5}, "response": []})

    with client(handler) as api:
        list(api.pages("players", team=1))
        list(api.pages("players", team=2))
    assert calls == [1, 2, 3, 4, 1, 2, 3]  # o 2º time não pede a página 4
