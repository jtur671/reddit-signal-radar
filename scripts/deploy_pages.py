"""Publish the exact Pages artifact returned by upload-pages-artifact."""

import os
import signal
import time

import requests


def deploy():
    artifact_id = int(os.environ["PAGES_ARTIFACT_ID"])
    token_response = requests.get(
        os.environ["ACTIONS_ID_TOKEN_REQUEST_URL"],
        headers={"Authorization": f"Bearer {os.environ['ACTIONS_ID_TOKEN_REQUEST_TOKEN']}"},
        timeout=15,
    )
    token_response.raise_for_status()
    endpoint = f"{os.environ['GITHUB_API_URL']}/repos/{os.environ['GITHUB_REPOSITORY']}/pages/deployments"
    headers = {"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}", "Accept": "application/vnd.github+json"}
    # Pages needs the archive bytes as well as the finalized metadata row.
    archive = f"{os.environ['GITHUB_API_URL']}/repos/{os.environ['GITHUB_REPOSITORY']}/actions/artifacts/{artifact_id}/zip"
    for _ in range(20):
        response = requests.get(archive, headers=headers, allow_redirects=False, timeout=10)
        if response.status_code == 302 and response.headers.get("Location"):
            break
        if response.status_code not in {404, 408, 429} and response.status_code < 500:
            response.raise_for_status()
            raise RuntimeError(f"Unexpected artifact download response: HTTP {response.status_code}")
        time.sleep(3)
    else:
        raise TimeoutError(f"GitHub did not make artifact {artifact_id} downloadable")

    # A terminal deployment_failed is safe to retry: Pages has explicitly
    # stopped the previous attempt. Never retry a POST with an unknown outcome.
    for attempt in range(3):
        status = publish(endpoint, headers, artifact_id, token_response.json()["value"])
        if status == "succeed":
            return
        if status != "deployment_failed" or attempt == 2:
            raise RuntimeError(f"Pages reported {status} for artifact {artifact_id}")
        delay = 15 * (attempt + 1)
        print(f"Pages reported {status}; retrying in {delay}s", flush=True)
        time.sleep(delay)


def publish(endpoint, headers, artifact_id, id_token):
    created = requests.post(
        endpoint, headers=headers, timeout=30,
        json={"artifact_id": artifact_id, "pages_build_version": os.environ["GITHUB_SHA"],
              "oidc_token": id_token},
    )
    created.raise_for_status()
    deployment = created.json()
    url = f"{endpoint}/{deployment['id']}"
    print(f"Pages deployment {deployment['id']} accepted artifact {artifact_id}", flush=True)
    pending = True
    try:
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline:
            time.sleep(5)
            try:
                response = requests.get(url, headers=headers, timeout=15)
            except (requests.ConnectionError, requests.Timeout):
                continue
            if response.status_code in {404, 408, 429} or response.status_code >= 500:
                continue
            response.raise_for_status()
            status = response.json()["status"]
            if status == "succeed":
                pending = False
                print(f"Published {deployment['page_url']}")
                return status
            if status in {"deployment_failed", "deployment_content_failed", "deployment_cancelled", "deployment_lost"}:
                pending = False
                return status
        raise TimeoutError(f"Pages did not finish publishing artifact {artifact_id} in ten minutes")
    finally:
        if pending:
            # Release a pending deployment on cancellation or timeout, before the
            # next workflow takes the shared Pages concurrency slot.
            try:
                cancelled = requests.post(f"{url}/cancel", headers=headers, timeout=5)
                cancelled.raise_for_status()
            except requests.RequestException as error:
                print(f"Could not cancel Pages deployment {deployment['id']}: {error}")


if __name__ == "__main__":
    def interrupted(signum, _frame):
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, interrupted)
    deploy()
