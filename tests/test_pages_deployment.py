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
        Mock(status_code=302, headers={"Location": "https://storage.example/archive"}),
        Mock(status_code=404),
        Mock(status_code=200, json=lambda: {"status": "deployment_in_progress"}),
        Mock(status_code=200, json=lambda: {"status": "succeed"}),
    ]
    deploy_pages.deploy()
    assert post.call_count == 1
    assert post.call_args.kwargs["json"] == {
        "artifact_id": 15894141606, "pages_build_version": "build-sha", "oidc_token": "oidc-token",
    }
    for call in get.call_args_list[2:]:
        assert call.args == ("https://api.example/repos/owner/repo/pages/deployments/deploy-1",)


def test_failed_content_is_reported_without_resubmitting(api):
    get, post = api
    get.side_effect = [
        Mock(json=lambda: {"value": "oidc-token"}),
        Mock(status_code=302, headers={"Location": "https://storage.example/archive"}),
        Mock(status_code=200, json=lambda: {"status": "deployment_content_failed"}),
    ]
    with pytest.raises(RuntimeError, match="deployment_content_failed"):
        deploy_pages.deploy()
    assert post.call_count == 1


def test_timeout_cancels_the_accepted_deployment(api, monkeypatch):
    get, post = api
    get.side_effect = [Mock(json=lambda: {"value": "oidc-token"}),
                       Mock(status_code=302, headers={"Location": "https://storage.example/archive"})]
    monkeypatch.setattr(deploy_pages.time, "monotonic", iter([0, 601]).__next__)
    with pytest.raises(TimeoutError):
        deploy_pages.deploy()
    assert post.call_args.args == ("https://api.example/repos/owner/repo/pages/deployments/deploy-1/cancel",)


@pytest.mark.parametrize(("workflow", "job"), [("daily", "run"), ("fleet-monitor", "monitor")])
def test_both_publishers_pass_their_upload_id(workflow, job):
    root = Path(__file__).resolve().parents[1]
    workflows = root / ".github/workflows"
    jobs = yaml.safe_load((workflows / f"{workflow}.yml").read_text())["jobs"]
    build = jobs[job]
    upload = next(s for s in build["steps"] if s.get("uses", "").startswith("actions/upload-pages-artifact@"))
    assert build["outputs"]["artifact_id"] == "${{ steps." + upload["id"] + ".outputs.artifact_id }}"
    assert jobs["deploy"]["needs"] == job
    assert jobs["deploy"]["with"]["artifact_id"] == "${{ needs." + job + ".outputs.artifact_id }}"
    assert jobs["deploy"]["uses"] == "./.github/workflows/publish-pages.yml"
    publish = yaml.safe_load((workflows / "publish-pages.yml").read_text())["jobs"]["publish"]
    assert publish["environment"]["name"] == "github-pages"
    assert publish["steps"][-1]["env"]["PAGES_ARTIFACT_ID"] == "${{ inputs.artifact_id }}"
    if workflow == "fleet-monitor":
        assert jobs["deploy"]["if"] == "needs.monitor.outputs.alert == 'true'"


def test_waits_for_downloadable_archive_and_retries_confirmed_terminal_failure(api):
    get, post = api
    get.side_effect = [
        Mock(json=lambda: {"value": "oidc-token"}),
        Mock(status_code=404),
        Mock(status_code=302, headers={"Location": "https://storage.example/archive"}),
        Mock(status_code=200, json=lambda: {"status": "deployment_failed"}),
        Mock(status_code=200, json=lambda: {"status": "succeed"}),
    ]
    deploy_pages.deploy()
    assert post.call_count == 2
    assert post.call_args_list[0] == post.call_args_list[1]
    assert get.call_args_list[1] == get.call_args_list[2]
