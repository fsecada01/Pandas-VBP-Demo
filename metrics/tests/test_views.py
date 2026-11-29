"""View smoke tests: every page renders, with and without data."""

import pytest
from django.urls import reverse

PAGES = ["overview", "coverage", "spending", "premiums", "methods"]


@pytest.mark.django_db
@pytest.mark.parametrize("name", PAGES)
def test_pages_render_with_an_empty_database(client, name):
    response = client.get(reverse(name))
    assert response.status_code == 200
    if name != "methods":
        assert b"No processed data is loaded yet" in response.content


@pytest.mark.parametrize("name", PAGES)
def test_pages_render_with_sample_data(client, loaded_db, name):
    response = client.get(reverse(name))
    assert response.status_code == 200
    assert b"Read this first" in response.content  # honesty banner everywhere


def test_spending_page_labels_estimates_and_cites_published_ones(
    client, loaded_db
):
    html = client.get(reverse("spending")).content.decode()
    assert "ESTIMATE" in html
    for source in (
        "nber.org/papers/w21290",
        "aspe.hhs.gov",
        "brookings.edu",
        "kff.org",
    ):
        assert source in html
    assert "6.4 billion" in html and "11.9 billion" in html
    assert "chart-data" in html  # figure JSON is embedded


def test_state_page_and_unknown_state(client, loaded_db):
    assert client.get(reverse("state", args=["TX"])).status_code == 200
    assert client.get(reverse("state", args=["tx"])).status_code == 200
    assert client.get(reverse("state", args=["ZZ"])).status_code == 404


def test_premiums_ignores_an_invalid_state_query(client, loaded_db):
    assert (
        client.get(reverse("premiums"), {"state": "<script>"}).status_code
        == 200
    )


@pytest.mark.django_db
def test_site_is_read_only(client):
    assert client.post(reverse("overview")).status_code == 405
