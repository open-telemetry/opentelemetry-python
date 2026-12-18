# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

import json
import os
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

EASYCLA_APP_ID = 17893
EASYCLA_BOT_ID = 43480880
UNSIGNED_BADGE = 'alt="CLA Not Signed"'
UNSIGNED_ENTRY = re.compile(
    r"<a\b[^>]*>\s*:x:\s*</a>\s*-\s*login:\s*@([\w-]+)"
    r"\s*/\s*name:.*?The commits? \(([a-f0-9]{40}(?:,\s*[a-f0-9]{40})*)\)"
    r" (?:is|are) not authorized under a signed CLA\.",
    re.DOTALL,
)
SIGNED_ENTRY = re.compile(r":white_check_mark:\s*login:\s*@?([\w-]+)\s*/")
COMMIT_QUERY = """
query($owner: String!, $repo: String!, $number: Int!, $cursor: String) {
  repository(owner: $owner, name: $repo) {
    pullRequest(number: $number) {
      state
      headRefOid
      baseRefOid
      commits(first: 50, after: $cursor) {
        totalCount
        pageInfo { hasNextPage endCursor }
        nodes {
          commit {
            oid
            authors(first: 100) {
              totalCount
              nodes { user { login } }
            }
            status { contexts { context state } }
          }
        }
      }
    }
  }
}
"""


def api(endpoint, *args):
    return json.loads(subprocess.check_output(["gh", "api", endpoint, *args], text=True))


def pages(endpoint):
    return [item for page in api(endpoint, "--paginate", "--slurp") for item in page]


def open_commit_authors(repo, number):
    owner, name = repo.split("/")
    fields = [
        "-f",
        f"query={COMMIT_QUERY}",
        "-f",
        f"owner={owner}",
        "-f",
        f"repo={name}",
        "-F",
        f"number={number}",
    ]
    cursor_args = []
    snapshot = None
    author_pairs = set()
    seen = set()
    while True:
        result = api("graphql", *fields, *cursor_args)
        pr = result["data"]["repository"]["pullRequest"]
        if pr["state"] != "OPEN":
            return None

        connection = pr["commits"]
        current = (pr["headRefOid"], pr["baseRefOid"], connection["totalCount"])
        if snapshot is not None and snapshot != current:
            return None
        snapshot = current
        for node in connection["nodes"]:
            commit = node["commit"]
            oid = commit["oid"]
            authors = commit["authors"]
            actors = authors["nodes"]
            if oid in seen or not actors or len(actors) != authors["totalCount"]:
                return None
            seen.add(oid)
            for actor in actors:
                if not actor or not actor["user"]:
                    return None
                author_pairs.add((actor["user"]["login"].lower(), oid))
            if oid == pr["headRefOid"]:
                statuses = (commit["status"] or {}).get("contexts", [])
                if any(status["context"] == "EasyCLA" and status["state"] != "FAILURE" for status in statuses):
                    return None

        page = connection["pageInfo"]
        if not page["hasNextPage"]:
            break
        cursor_args = ["-f", f"cursor={page['endCursor']}"]

    head, base, count = snapshot
    if len(seen) != count or head not in seen:
        return None
    return (head, base, author_pairs)


def cla_entries(body):
    if body.count(UNSIGNED_BADGE) != 1:
        return set(), set()
    entries = re.findall(r"<li>(.*?)</li>", body, re.DOTALL)
    unsigned = set()
    signed = set()
    for entry in entries:
        entry = entry.strip()
        covered = SIGNED_ENTRY.match(entry)
        if covered:
            signed.add(covered[1].lower())
            continue
        match = UNSIGNED_ENTRY.match(entry)
        if not match:
            return set(), set()
        login, oids = match.groups()
        unsigned.update((login.lower(), oid.strip()) for oid in oids.split(","))
    return unsigned, signed


def candidate(repo, number):
    comments = pages(f"repos/{repo}/issues/{number}/comments?per_page=100")
    reports = [
        comment
        for comment in comments
        if (comment.get("user") or {}).get("id") == EASYCLA_BOT_ID
        and (comment.get("performed_via_github_app") or {}).get("id") == EASYCLA_APP_ID
    ]
    if not reports:
        return None
    report = max(reports, key=lambda comment: (comment["updated_at"], comment["id"]))
    unsigned, signed = cla_entries(report["body"])
    if not unsigned:
        return None

    snapshot = open_commit_authors(repo, number)
    if snapshot is None or not snapshot[2].issubset(unsigned):
        return None
    if any(login in signed for login, _ in snapshot[2]):
        return None
    return (snapshot, report["id"], report["updated_at"], report["html_url"])


def main():
    repo = os.environ["GITHUB_REPOSITORY"]
    apply = os.environ["APPLY"] == "true"
    summary = Path(os.environ["GITHUB_STEP_SUMMARY"])
    cutoff = datetime.now(timezone.utc) - timedelta(weeks=1)
    pulls = pages(f"repos/{repo}/pulls?state=open&per_page=100")
    candidates = {}
    for pr in pulls:
        opened_at = datetime.fromisoformat(pr["created_at"].replace("Z", "+00:00"))
        if opened_at >= cutoff:
            continue
        number = pr["number"]
        result = candidate(repo, number)
        if result is not None:
            candidates[number] = result

    with summary.open("a", encoding="utf-8") as output:
        mode = "Apply" if apply else "Preview"
        print(
            f"## {mode}\n\nReviewed {len(pulls)} open PRs. "
            f"Found {len(candidates)} qualifying PRs older than one week.\n",
            file=output,
            flush=True,
        )
        for number, result in candidates.items():
            if not apply:
                outcome = "Would close"
            elif candidate(repo, number) != result:
                outcome = "Skipped after the commit list or EasyCLA evidence changed"
            else:
                closed = api(f"repos/{repo}/pulls/{number}", "--method", "PATCH", "-f", "state=closed")
                if closed["state"] != "closed" or closed["merged"]:
                    raise RuntimeError(f"PR #{number} did not close as expected")
                outcome = "Closed"
            print(f"- {outcome} #{number} ([EasyCLA report]({result[3]}))", file=output, flush=True)


if __name__ == "__main__":
    main()
