import pytest
import yaml

from scripts.render_openapi import TEMPLATE, render

AGENT_URL = "https://civic-agent-123456789.us-central1.run.app"


def test_rendered_config_exposes_only_authenticated_chat():
    spec = yaml.safe_load(render(TEMPLATE.read_text(), "my-lab-123", AGENT_URL))
    auth = spec["securityDefinitions"]["identity_platform"]
    assert auth["x-google-issuer"] == "https://securetoken.google.com/my-lab-123"
    assert auth["x-google-audiences"] == "my-lab-123"
    assert auth["x-google-jwks_uri"].endswith("securetoken@system.gserviceaccount.com")
    assert list(spec["paths"]) == ["/chat"]
    chat = spec["paths"]["/chat"]
    assert list(chat) == ["post"]
    assert chat["post"]["security"] == [{"identity_platform": []}]
    backend = chat["post"]["x-google-backend"]
    assert backend["address"] == f"{AGENT_URL}/chat"
    assert backend["jwt_audience"] == AGENT_URL
    assert backend["path_translation"] == "CONSTANT_ADDRESS"


@pytest.mark.parametrize(
    "project_id, agent_url",
    [
        ("BAD_PROJECT", AGENT_URL),
        ("my-lab-123", "http://civic-agent-1.us-central1.run.app"),
        ("my-lab-123", "https://evil.example.com"),
        ("my-lab-123", f"{AGENT_URL}/chat"),
    ],
)
def test_rejects_invalid_values(project_id, agent_url):
    with pytest.raises(ValueError):
        render(TEMPLATE.read_text(), project_id, agent_url)


def test_rejects_leftover_placeholders():
    with pytest.raises(ValueError, match="placeholder"):
        render("${OTHER}", "my-lab-123", AGENT_URL)
