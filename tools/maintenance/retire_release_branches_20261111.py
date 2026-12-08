"""Archive and retire ONLY SHA-pinned, already-merged December release branches.

Never rewrite main. Fail closed on moved refs, unmerged PRs, unexpected/open
branches, incomplete pagination, or changed main. Dry-run unless --apply.
The GitHub REST DELETE endpoint has no compare-and-swap; recheck immediately
before deletion and allow this maintenance to run only without active PRs.
"""
import argparse
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

REPO = "Frotan2/TOFEL-House-ERP"
SELF_BRANCH = "maintenance/final-repository-cleanup"
ARCHIVE = "archive/toefl-house-merged-20261205"
# PR number, exact merged PR head ref, exact commit; never infer from prefix.
CANDIDATES = (
    (209, "arena/ac47ef95-tofel-house-erp", "a708f1e3edd0ff385dbdbf45fbe080850a4f0385"),
    (210, "fix/owned-suite-exact-sha-concurrency", "02aa245216a37e19a5425a3d002983a5bb619380"),
    (211, "fix/local-erp-host-readiness", "155e68751248e0432c425c9a48bd36f3a77fc3ec"),
    (212, "fix/linux-offline-staff-https", "8484ed8167f8e5fcd3d264a187c63c8e4ccd7c7d"),
    (213, "fix/linux-unified-backup-receipt", "010d4500d2dc72f86659c38fc5c3b367a2ac1ec5"),
    (214, "fix/linux-r2-backup-transport", "ba9aba7a5c44503a66becae18d1b8e9a4849eb4b"),
    (215, "fix/linux-r2-scheduled-custody", "9cf4e2326c4781c00acceafb07c200230fe14956"),
    (216, "fix/linux-lightweight-trial-profile", "7fc633ad2a0a5f9303447438a4101d5934262b5e"),
    (217, "fix/windows-existing-setup-routing", "101127ea8ac3e3c3d643d1f05c19dde756cb8682"),
    (221, "arena/db026c9c-tofel-house-erp", "c29a639dd2ad0aa98d26305d8bd0790381a08662"),
    (222, "arena/37372035-tofel-house-erp", "f6a391faeb990edde7823b9dc6b5c11f5cdf5b6a"),
    (223, "fix/windows-installer-resilience-20261208", "65d02a3429d49fdf4db9577369ab0ccb64e8fe0f"),
    (224, "feat/institute-update-center-20261208", "f558b84a2c421c42569e7cc95ffc72fb1e57710b"),
    (224, "fix/institute-update-center-qualification-20261208", "f558b84a2c421c42569e7cc95ffc72fb1e57710b"),
)
# The single qualification alias is exactly the same merged PR head.
QUALIFICATION_ALIAS = CANDIDATES[-1]
QUALIFICATION_PR_HEAD = CANDIDATES[-2][1]


def api(method, path, payload=None, *, absent_ok=False):
    encoded = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        "https://api.github.com/repos/" + REPO + path, method=method, data=encoded,
        headers={"Authorization": "Bearer " + os.environ["GITHUB_TOKEN"],
                 "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28",
                 "User-Agent": "toefl-house-safe-merged-branch-cleanup"},
    )
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            body = response.read()
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as exc:
        if absent_ok and exc.code == 404:
            return None
        raise RuntimeError(f"GitHub {method} request failed: {exc.code} {path}") from exc


def ref_path(branch, kind="heads"):
    if not branch or branch == "main" or branch.startswith("refs/") or ".." in branch:
        raise ValueError("Unsafe ref name")
    return "/git/ref/" + kind + "/" + urllib.parse.quote(branch, safe="/")


def list_page(path):
    result = api("GET", path + ("&" if "?" in path else "?") + "per_page=100")
    if not isinstance(result, list) or len(result) >= 100:
        raise RuntimeError("Cannot establish complete unpaginated inventory")
    return result


def is_eligible(pr, expected, branch_ref, open_pulls):
    number, branch, sha = expected
    if (pr.get("number") != number or pr.get("state") != "closed" or
        not pr.get("merged_at") or (pr.get("base") or {}).get("ref") != "main"):
        return False
    head = pr.get("head") or {}
    pr_branch = QUALIFICATION_PR_HEAD if expected == QUALIFICATION_ALIAS else branch
    if (head.get("repo") or {}).get("full_name") != REPO or head.get("ref") != pr_branch or head.get("sha") != sha:
        return False
    if not branch_ref or branch_ref.get("ref") != "refs/heads/" + branch or (branch_ref.get("object") or {}).get("sha") != sha:
        return False
    return not any((p.get("head") or {}).get("ref") in {branch, pr_branch} for p in open_pulls)


def verified_tag(path, expected_sha):
    """Bounded read-after-write verification; never accept a wrong SHA.

    GitHub may return transient 404 just after successful tag creation.
    An unexpected digest or sustained absence is always a hard refusal.
    """
    for attempt in range(5):
        found = api("GET", path, absent_ok=True)
        if found is not None:
            if (found.get("object") or {}).get("sha") != expected_sha:
                raise RuntimeError("Archive tag points to an unexpected commit: " + path)
            return found
        if attempt < 4:
            time.sleep(attempt + 1)
    raise RuntimeError("Archive tag not readable after bounded retries: " + path)


def verified_absent_branch(path):
    """Deletion is asynchronous across GitHub API reads; refuse if it persists."""
    for attempt in range(6):
        if api("GET", path, absent_ok=True) is None:
            return
        if attempt < 5:
            time.sleep(min(attempt + 1, 3))
    raise RuntimeError("Deleted branch remains visible after bounded retries: " + path)


def verified_only_main(main_sha):
    """Wait for the branch-list view to agree with exact ref deletions."""
    for attempt in range(6):
        inventory = {row["name"] for row in list_page("/branches")}
        if inventory == {"main"} and api("GET", "/git/ref/heads/main")["object"]["sha"] == main_sha:
            return
        if attempt < 5:
            time.sleep(min(attempt + 1, 3))
    raise RuntimeError("Post-cleanup inventory does not agree with main-only state")


def candidate_plan(main_sha):
    open_pulls = list_page("/pulls?state=open")
    if open_pulls:
        raise RuntimeError("Open pull requests exist: refuse branch cleanup")
    # The merged workflow's *exact* commit identifies its own PR. Do not
    # use the first page of closed PRs: this repository has over 100 of them.
    associated = api("GET", "/commits/" + main_sha + "/pulls?per_page=10")
    if not isinstance(associated, list) or len(associated) >= 10:
        raise RuntimeError("Ambiguous merge-commit PR association")
    own = [p for p in associated if (p.get("head") or {}).get("ref") == SELF_BRANCH and
           ((p.get("head") or {}).get("repo") or {}).get("full_name") == REPO and
           (p.get("base") or {}).get("ref") == "main" and p.get("merged_at")]
    if len(own) != 1:
        raise RuntimeError("Exact merged cleanup PR cannot be identified")
    cleanup = own[0]
    candidates = list(CANDIDATES) + [(cleanup["number"], SELF_BRANCH, cleanup["head"]["sha"])]
    if len({b for _, b, _ in candidates}) != len(candidates):
        raise RuntimeError("Duplicate branch in allowlist")
    inventory = {x["name"]: x["commit"]["sha"] for x in list_page("/branches")}
    extra = set(inventory) - ({"main"} | {b for _, b, _ in candidates})
    if extra or inventory.get("main") != main_sha:
        raise RuntimeError("Unexpected branch or changed main: " + repr(sorted(extra)))
    plan = []
    for expected in candidates:
        number, branch, sha = expected
        current = api("GET", ref_path(branch), absent_ok=True)
        if branch not in inventory:
            # The branch-list and individual-ref endpoints may propagate a
            # successful prior deletion at different speeds. Require 404.
            verified_absent_branch(ref_path(branch))
            continue
        pr = api("GET", "/pulls/" + str(number))
        if current is None:
            raise RuntimeError("Ref disappeared mid-inventory: " + branch)
        if not is_eligible(pr, expected, current, open_pulls):
            raise RuntimeError("Not a safely merged unchanged PR: " + branch)
        if inventory.get(branch) != sha:
            raise RuntimeError("Branch moved since inventory: " + branch)
        # GitHub merge commits preserve PR history. Do not delete a ref whose
        # head is not reachable from the exact current main.
        compare = api("GET", "/compare/" + main_sha + "..." + sha)
        if compare.get("ahead_by") != 0:
            raise RuntimeError("Branch has unmerged commits: " + branch)
        plan.append(expected)
    return plan


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    expected_main = os.environ.get("GITHUB_SHA", "")
    if (os.environ.get("GITHUB_REPOSITORY") != REPO or
        os.environ.get("GITHUB_REF") != "refs/heads/main" or
        not os.environ.get("GITHUB_TOKEN") or
        len(expected_main) != 40):
        raise RuntimeError("Requires exact main GitHub Actions context")
    if api("GET", "/git/ref/heads/main")["object"]["sha"] != expected_main:
        raise RuntimeError("Main changed before preflight")
    plan = candidate_plan(expected_main)
    print("Exact merged heads verified:", len(plan))
    for number, branch, sha in plan:
        print("ELIGIBLE", number, branch, sha)
    if not args.apply:
        print("DRY RUN: no tags or branches changed")
        return

    # Archive EVERY eligible source before deleting ANY branch.
    for number, branch, sha in plan:
        tag = f"{ARCHIVE}/pr-{number}-{sha[:12]}"
        url = ref_path(tag, "tags")
        found = api("GET", url, absent_ok=True)
        if found is None:
            api("POST", "/git/refs", {"ref": "refs/tags/" + tag, "sha": sha})
        elif (found.get("object") or {}).get("sha") != sha:
            raise RuntimeError("Archive tag collision for " + branch)
        verified_tag(url, sha)

    for number, branch, sha in plan:
        if api("GET", "/git/ref/heads/main")["object"]["sha"] != expected_main:
            raise RuntimeError("Main moved during cleanup")
        pr = api("GET", "/pulls/" + str(number))
        current = api("GET", ref_path(branch), absent_ok=True)
        if not is_eligible(pr, (number, branch, sha), current, list_page("/pulls?state=open")):
            raise RuntimeError("Recheck failed before deletion: " + branch)
        tag = f"{ARCHIVE}/pr-{number}-{sha[:12]}"
        verified_tag(ref_path(tag, "tags"), sha)
        api("DELETE", "/git/refs/heads/" + urllib.parse.quote(branch, safe="/"))
        verified_absent_branch(ref_path(branch))
        print("ARCHIVED AND DELETED", branch)
    verified_only_main(expected_main)
    print("SUCCESS: only main branch; SHA-pinned archive tags preserve merged heads")


if __name__ == "__main__":
    main()
