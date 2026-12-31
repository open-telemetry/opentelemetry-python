# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

import argparse
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from github import Auth, Github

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


def open_commit_authors(repo, number):
    owner, name = repo.full_name.split("/")
    variables = {"owner": owner, "repo": name, "number": number, "cursor": None}
    snapshot = None
    author_pairs = set()
    seen = set()
    while True:
        _, result = repo.requester.graphql_query(COMMIT_QUERY, variables)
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
        variables["cursor"] = page["endCursor"]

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


def candidate(repo, pr):
    bot_comments = (
        comment.raw_data
        for comment in pr.get_issue_comments()
        if comment.user is not None and comment.user.id == EASYCLA_BOT_ID
    )
    reports = [
        comment
        for comment in bot_comments
        if (comment.get("user") or {}).get("id") == EASYCLA_BOT_ID
        and (comment.get("performed_via_github_app") or {}).get("id") == EASYCLA_APP_ID
    ]
    if not reports:
        return None
    report = max(reports, key=lambda comment: (comment["updated_at"], comment["id"]))
    unsigned, signed = cla_entries(report["body"])
    if not unsigned:
        return None

    snapshot = open_commit_authors(repo, pr.number)
    if snapshot is None or not snapshot[2].issubset(unsigned):
        return None
    if any(login in signed for login, _ in snapshot[2]):
        return None
    return (snapshot, report["id"], report["updated_at"], report["html_url"])


def main(github, days_cutoff):
    repo = github.get_repo(os.environ["GITHUB_REPOSITORY"])
    apply = os.environ["APPLY"] == "true"
    summary = Path(os.environ["GITHUB_STEP_SUMMARY"])
    cutoff = datetime.now(timezone.utc) - timedelta(days=days_cutoff)
    pulls = list(repo.get_pulls(state="open"))
    candidates = {}
    for pr in pulls:
        if pr.created_at >= cutoff:
            continue
        result = candidate(repo, pr)
        if result is not None:
            candidates[pr.number] = (pr, result)

    with summary.open("a", encoding="utf-8") as output:
        mode = "Apply" if apply else "Preview"
        print(
            f"## {mode}\n\nReviewed {len(pulls)} open PRs. "
            f"Found {len(candidates)} qualifying PRs older than the {days_cutoff}-day cutoff.\n",
            file=output,
            flush=True,
        )
        for number, (pr, result) in candidates.items():
            if not apply:
                outcome = "Would close"
            elif candidate(repo, pr) != result:
                outcome = "Skipped after the commit list or EasyCLA evidence changed"
            else:
                pr.edit(state="closed")
                if pr.state != "closed" or pr.merged:
                    raise RuntimeError(f"PR #{number} did not close as expected")
                outcome = "Closed"
            print(f"- {outcome} #{number} ([EasyCLA report]({result[3]}))", file=output, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--days-cutoff",
        default=7,
        type=int,
        help="minimum PR age in days (default: %(default)s)",
    )
    parsed_args = parser.parse_args()
    if parsed_args.days_cutoff < 1:
        parser.error("--days-cutoff must be at least 1 day")
    with Github(auth=Auth.Token(os.environ["GH_TOKEN"]), per_page=100) as github:
        main(github, parsed_args.days_cutoff)
