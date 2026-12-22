"""Refresh the stats line in README.md. Needs the gh CLI with GH_TOKEN set."""

import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

README = Path(__file__).resolve().parent.parent / "README.md"
HIDDEN_LANGUAGES = {"HTML"}  # mostly generated and exported files
# shortcut: reads the first 100 owned repos, paginate if there are ever more
QUERY = """
query($login: String!) {
  user(login: $login) {
    contributionsCollection { totalCommitContributions }
    pullRequests { totalCount }
    issues { totalCount }
    repositoriesContributedTo(contributionTypes: [COMMIT, ISSUE, PULL_REQUEST, REPOSITORY]) { totalCount }
    repositories(first: 100, ownerAffiliations: OWNER, isFork: false) {
      nodes { languages(first: 20, orderBy: {field: SIZE, direction: DESC}) { edges { size node { name } } } }
    }
  }
}
"""


def render(user: dict) -> str:
    sizes: Counter[str] = Counter()
    for repo in user["repositories"]["nodes"]:
        for edge in repo["languages"]["edges"]:
            if edge["node"]["name"] not in HIDDEN_LANGUAGES:
                sizes[edge["node"]["name"]] += edge["size"]
    total = sum(sizes.values())
    assert total, "no language data returned"
    top = sizes.most_common(4)
    shares = [(name, size) for name, size in top] + [("Other", total - sum(size for _, size in top))]
    stats = [
        (user["contributionsCollection"]["totalCommitContributions"], "commits in the last year"),
        (user["pullRequests"]["totalCount"], "pull requests"),
        (user["issues"]["totalCount"], "issues"),
        (user["repositoriesContributedTo"]["totalCount"], "repos contributed to in the last year"),
    ]
    return (
        " | ".join(f"**{count:,}** {label}" for count, label in stats)
        + "\n\n"
        + " | ".join(f"{name} {size / total:.0%}" for name, size in shares)
    )


def replace_stats(readme: str, stats: str) -> str:
    updated, count = re.subn(
        r"(<!-- stats:start -->\n).*?(\n<!-- stats:end -->)", lambda m: m[1] + stats + m[2], readme, flags=re.S
    )
    assert count == 1, "expected exactly one stats block in README.md"
    return updated


if __name__ == "__main__":
    result = subprocess.run(
        ["gh", "api", "graphql", "-f", f"query={QUERY}", "-f", f"login={sys.argv[1]}"],
        check=True,
        stdout=subprocess.PIPE,
        encoding="utf-8",
    )
    stats = render(json.loads(result.stdout)["data"]["user"])
    README.write_text(replace_stats(README.read_text(encoding="utf-8"), stats), encoding="utf-8")
    print(stats)
