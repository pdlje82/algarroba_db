"""Publish the fixed Dryland evidence packet for local review."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


REPOSITORY = "pdlje82/algarroba_db"
DATE = "2026-11-17"
DOI = "10.1016/j.ecoleng.2025.107857"
BASE_REF = "refs/heads/main"
BRANCH_PREFIX = "research/dryland-intake-"
BRANCH = f"{BRANCH_PREFIX}{DATE}"
BRANCH_REF = f"refs/heads/{BRANCH}"
PACKET_DIR = "docs/research-intake/dryland-restoration"
PACKET_FILE = f"{PACKET_DIR}/{DATE}.md"
FIXTURE = "docs/research-intake/dryland-restoration-pilot.md"


class PilotError(Exception):
    """An incomplete or conflicting operation that needs attention."""


def command(stage, *args, data=None, allowed=(0,), extra_env=None):
    environment = {**os.environ, "GH_PROMPT_DISABLED": "1", "GIT_TERMINAL_PROMPT": "0"}
    environment.update(extra_env or {})
    try:
        result = subprocess.run(
            args, input=data, capture_output=True, env=environment, timeout=90, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise PilotError(f"{stage}: {error}") from error
    if result.returncode not in allowed:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        token = os.environ.get("GH_TOKEN")
        if token:
            detail = detail.replace(token, "[redacted]")
        raise PilotError(f"{stage} (exit {result.returncode}): {detail or 'no error details'}")
    return result


def api(stage, path, *, paginate=False, payload=None):
    args = ["gh", "api", "--hostname", "github.com", f"repos/{REPOSITORY}/{path}"]
    if paginate:
        args.extend(["--paginate", "--slurp"])
    if payload is not None:
        args.extend(["--method", "POST", "--input", "-"])
    result = command(stage, *args, data=json.dumps(payload).encode() if payload is not None else None)
    try:
        value = json.loads(result.stdout)
        if paginate:
            if not isinstance(value, list) or not all(isinstance(page, list) for page in value):
                raise ValueError("unexpected response format")
            return [item for page in value for item in page]
        return value
    except ValueError as error:
        raise PilotError(f"{stage}: invalid GitHub response ({error})") from error


def fetch_ref(ref):
    command(f"Fetch {ref}", "git", "fetch", "--no-tags", "--no-recurse-submodules", "origin", ref)
    return command(f"Resolve {ref}", "git", "rev-parse", "FETCH_HEAD").stdout.decode().strip()


def read_branch():
    result = command(
        f"Look up {BRANCH_REF}", "git", "ls-remote", "--exit-code", "origin", BRANCH_REF, allowed=(0, 2)
    )
    if result.returncode == 2:
        return None
    return fetch_ref(BRANCH_REF)


def verify_branch(main, head, packet):
    stage = f"Verify branch {BRANCH}"
    if head is None:
        raise PilotError(f"{stage}: the remote branch is missing")
    diff = command(
        stage, "git", "diff", "--name-status", "--no-renames", "-z", f"{main}...{head}", "--"
    ).stdout
    if diff != f"A\0{PACKET_FILE}\0".encode():
        raise PilotError(f"{stage}: expected only a new {PACKET_FILE}")
    blob = command(stage, "git", "show", f"{head}:{PACKET_FILE}").stdout
    if blob != packet:
        raise PilotError(f"{stage}: the existing packet differs from the pilot packet")


def dryland_pulls():
    owner = REPOSITORY.split("/", 1)[0]
    pulls = api("Look up Dryland pull requests", "pulls?state=all&per_page=100", paginate=True)
    return [pull for pull in pulls if pull["head"]["label"].startswith(f"{owner}:{BRANCH_PREFIX}")]


def exact_pull(pulls):
    matches = [pull for pull in pulls if pull["head"]["ref"] == BRANCH]
    if len(matches) > 1:
        raise PilotError(f"Look up {BRANCH}: multiple pull requests need local review")
    return matches[0] if matches else None


def verify_pull(pull, main, head, packet):
    number = int(pull["number"])
    stage = f"Verify pull request #{number}"
    if pull["state"] != "open" or pull["draft"] is not True:
        raise PilotError(f"{stage}: the existing pull request is closed or no longer a draft")
    if (
        (pull["head"]["repo"] or {}).get("full_name") != REPOSITORY
        or pull["head"]["ref"] != BRANCH
        or pull["head"]["sha"] != head
        or pull["base"]["repo"]["full_name"] != REPOSITORY
        or pull["base"]["ref"] != "main"
    ):
        raise PilotError(f"{stage}: unexpected head, base or repository")
    if api(stage, f"pulls/{number}/reviews?per_page=100", paginate=True):
        raise PilotError(f"{stage}: the draft has already received a review")
    files = api(stage, f"pulls/{number}/files?per_page=100", paginate=True)
    if [(file["filename"], file["status"]) for file in files] != [(PACKET_FILE, "added")]:
        raise PilotError(f"{stage}: expected only a new {PACKET_FILE} in the pull request")
    verify_branch(main, head, packet)
    return f"https://github.com/{REPOSITORY}/pull/{number}"


def tracked_match(revision, *paths):
    result = command(
        f"Check DOI in {revision}", "git", "grep", "-liF", "-e", DOI, revision, "--", *paths, allowed=(0, 1)
    )
    return result.stdout.decode().strip() if result.returncode == 0 else None


def duplicate_location(main, pulls):
    match = tracked_match(main, PACKET_DIR, "imports")
    if match:
        return f"tracked intake ({match})"
    for pull in pulls:
        number = int(pull["number"])
        revision = fetch_ref(f"refs/pull/{number}/head")
        if tracked_match(revision, PACKET_DIR):
            return f"pull request #{number}"
    return None


def push_new_branch(main, packet):
    with tempfile.TemporaryDirectory(prefix="dryland-pilot-") as temp_dir:
        index_env = {"GIT_INDEX_FILE": str(Path(temp_dir) / "index")}
        command("Prepare isolated Git index", "git", "read-tree", main, extra_env=index_env)
        blob = command("Store packet blob", "git", "hash-object", "-w", "--stdin", data=packet).stdout.decode().strip()
        command(
            "Stage packet", "git", "update-index", "--add", "--cacheinfo", f"100644,{blob},{PACKET_FILE}",
            extra_env=index_env,
        )
        tree = command("Write packet tree", "git", "write-tree", extra_env=index_env).stdout.decode().strip()
    commit = command(
        "Create packet commit", "git", "-c", "user.name=github-actions[bot]", "-c",
        "user.email=41898282+github-actions[bot]@users.noreply.github.com", "commit-tree", tree, "-p", main,
        "-m", f"Stage Dryland restoration evidence for {DATE}",
    ).stdout.decode().strip()
    verify_branch(main, commit, packet)
    # An empty expected value requires that the remote branch still does not exist.
    command(
        f"Create remote branch {BRANCH}", "git", "-c", "credential.helper=", "-c",
        "credential.https://github.com.helper=!gh auth git-credential", "push",
        f"--force-with-lease={BRANCH_REF}:", "origin", f"{commit}:{BRANCH_REF}",
    )
    return commit


def publish(packet):
    main = fetch_ref(BASE_REF)
    pulls = dryland_pulls()
    pull = exact_pull(pulls)
    head = read_branch()
    if pull is not None:
        return "Existing draft " + verify_pull(pull, main, head, packet)
    if head is not None:
        verify_branch(main, head, packet)

    duplicate = duplicate_location(main, pulls)
    if duplicate:
        if head is not None:
            raise PilotError(f"Reconcile {BRANCH}: the DOI is also in {duplicate}")
        return f"No changes. The DOI is already present in {duplicate}. Edition review stays local."

    if head is None:
        head = push_new_branch(main, packet)
    stage = f"Open draft for {BRANCH} at {head}"
    pull = api(
        stage, "pulls", payload={
            "base": "main", "head": BRANCH, "draft": True,
            "title": f"Dryland restoration evidence for local review ({DATE})",
            "body": ("This pilot stages one public source packet from the Dryland Restoration Science Brief. "
                     "The local curator reviews the original source and previews the exact candidate before any import. "
                     "See [the handoff](https://github.com/pdlje82/algarroba_db/blob/main/"
                     "docs/research-intake/README.md#local-review-and-approval)."),
        },
    )
    if read_branch() != head:
        raise PilotError(f"{stage}: the remote branch changed before verification")
    return "Opened draft " + verify_pull(pull, main, head, packet)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--packet", required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.repository != REPOSITORY:
            raise PilotError(f"Check repository: the pilot targets only {REPOSITORY}")
        if not os.environ.get("GH_TOKEN"):
            raise PilotError("Check authentication: GH_TOKEN is missing")
        expected_origin = f"https://github.com/{REPOSITORY}"
        for options in ((), ("--push",)):
            origin = command("Check checkout origin", "git", "remote", "get-url", *options, "origin").stdout.decode().strip()
            if origin not in (expected_origin, f"{expected_origin}.git"):
                raise PilotError("Check checkout origin: origin does not target the pilot repository")
        fixture = command("Read tracked pilot fixture", "git", "show", f"HEAD:{FIXTURE}").stdout
        packet = args.packet.read_bytes()
        if packet != fixture or DOI.encode() not in fixture:
            raise PilotError("Validate packet: expected byte-identical tracked pilot evidence")
        print(publish(packet))
    except (PilotError, KeyError, TypeError, ValueError, OSError) as error:
        print(f"Dryland pilot failed: {error}. Retain the packet for local review.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
