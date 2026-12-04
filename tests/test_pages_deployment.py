from pathlib import Path
from unittest.mock import Mock

import pytest
import yaml

from scripts import deploy_pages


@pytest.fixture
def api(monkeypatch):
    for name, value in {
        "GITHUB_API_URL": "https://api.example",
        "GITHUB_REPOSITORY": "owner/repo",
        "GITHUB_TOKEN": "repo-token",
        "GITHUB_SHA": "build-sha",
        "ACTIONS_ID_TOKEN_REQUEST_URL": "https://oidc.example",
        "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "request-token",
        "PAGES_ARTIFACT_ID": "15894141606",
    }.items():
        monkeypatch.setenv(name, value)
    get = Mock()
    post = Mock(return_value=Mock(json=lambda: {"id": "deploy-1", "page_url": "https://pages.example"}))
    monkeypatch.setattr(deploy_pages.requests, "get", get)
    monkeypatch.setattr(deploy_pages.requests, "post", post)
    monkeypatch.setattr(deploy_pages.time, "sleep", lambda _: None)
    return get, post


def test_publishes_uploaded_id_once_when_status_is_temporarily_missing(api):
    get, post = api
    get.side_effect = [
        Mock(json=lambda: {"value": "oidc-token"}),
        Mock(status_code=404),
        Mock(status_code=200, json=lambda: {"status": "deployment_in_progress"}),
        Mock(status_code=200, json=lambda: {"status": "succeed"}),
    ]
    deploy_pages.deploy()
    assert post.call_count == 1
    assert post.call_args.kwargs["json"] == {
        "artifact_id": 15894141606, "pages_build_version": "build-sha", "oidc_token": "oidc-token",
    }
    for call in get.call_args_list[1:]:
        assert call.args == ("https://api.example/repos/owner/repo/pages/deployments/deploy-1",)


def test_failed_content_is_reported_without_resubmitting(api):
    get, post = api
    get.side_effect = [
        Mock(json=lambda: {"value": "oidc-token"}),
        Mock(status_code=200, json=lambda: {"status": "deployment_content_failed"}),
    ]
    with pytest.raises(RuntimeError, match="deployment_content_failed"):
        deploy_pages.deploy()
    assert post.call_count == 1


def test_timeout_cancels_the_accepted_deployment(api, monkeypatch):
    get, post = api
    get.return_value.json.return_value = {"value": "oidc-token"}
    monkeypatch.setattr(deploy_pages.time, "monotonic", iter([0, 601]).__next__)
    with pytest.raises(TimeoutError):
        deploy_pages.deploy()
    assert post.call_args.args == ("https://api.example/repos/owner/repo/pages/deployments/deploy-1/cancel",)


@pytest.mark.parametrize(("workflow", "job"), [("daily", "run"), ("fleet-monitor", "monitor")])
def test_both_publishers_pass_their_upload_id(workflow, job):
    root = Path(__file__).resolve().parents[1]
    steps = yaml.safe_load((root / f".github/workflows/{workflow}.yml").read_text())["jobs"][job]["steps"]
    upload = next(s for s in steps if s.get("uses", "").startswith("actions/upload-pages-artifact@"))
    publish = next(s for s in steps if s.get("run") == "python scripts/deploy_pages.py")
    assert steps.index(upload) < steps.index(publish)
    assert publish.get("if") == upload.get("if")
    assert publish["env"]["PAGES_ARTIFACT_ID"] == "${{ steps." + upload["id"] + ".outputs.artifact_id }}"
