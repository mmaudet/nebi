"""`POST /api/tracking/target_type` still sends its command, and says that nobody checked what its numbers select.

The topic that it sends, `/cmd/tracking/model_switch_cmd`, is not in Mondo Robotics' reference
(https://github.com/Mondo-Robotics/Beni-SDK, `protocol-reference.en.md`), and the labels that the cockpit's page gave 0, 1 and 2
(people and pets, people only, pets only) were nebi's guess (https://github.com/mmaudet/nebi/issues/75). The page keeps its Detect
menu off, and the schema of the body no longer repeats the labels.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from nebi_cockpit.app import create_app


def collapse_whitespace(text: str) -> str:
    """The text with each run of whitespace, line breaks included, as one space: a docstring is wrapped, a phrase is not."""
    return " ".join(text.split())


def test_the_route_still_sends_the_number_it_is_given() -> None:
    with TestClient(create_app(start_simulator=True)) as client:
        response = client.post("/api/tracking/target_type", json={"value": 1})

    assert response.status_code == 200
    assert response.json()["current_target_type"] == 1


def test_the_schema_of_the_body_says_that_the_topic_is_not_in_the_reference_and_does_not_give_labels() -> None:
    with TestClient(create_app(start_simulator=True)) as client:
        schema = client.get("/openapi.json").json()["components"]["schemas"]["TargetTypeBody"]

    value = collapse_whitespace(schema["properties"]["value"]["description"])
    assert "/cmd/tracking/model_switch_cmd" in value
    assert "not in Mondo's reference" in value
    assert "what 0, 1 and 2 select was not checked" in value
    for label in ("people", "pets"):
        assert label not in value  # the labels of the page were nebi's guess


def test_the_description_of_the_route_says_the_same_and_that_the_menu_is_off() -> None:
    with TestClient(create_app(start_simulator=True)) as client:
        description = client.get("/openapi.json").json()["paths"]["/api/tracking/target_type"]["post"]["description"]

    text = collapse_whitespace(description)
    assert "not in Mondo's reference" in text
    assert "what its numbers select was not checked" in text
    assert "keeps its Detect menu off" in text
