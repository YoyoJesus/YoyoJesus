"""Refresh the stats images in profile/ and their alt text in README.md. Needs the gh CLI with GH_TOKEN set."""

import json
import re
import subprocess
import sys
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from html import escape
from pathlib import Path
from urllib.request import urlopen
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "README.md"
THEMES = {  # keyed by file suffix
    "": {"text": "#1f2328", "card": "#f6f8fa", "line": "#d1d9e0", "accent": "#0b2a6b"},
    "-dark": {"text": "#e6edf3", "card": "#151b23", "line": "#3d444d", "accent": "#efab00"},
}
DEVICON = "https://cdn.jsdelivr.net/gh/devicons/devicon@v2.16.0"
# GitHub language names that Devicon lists under another name
DEVICON_NAMES = {
    "Dockerfile": "docker",
    "HCL": "terraform",
    "Jupyter Notebook": "jupyter",
    "Nix": "nixos",
    "Shell": "bash",
    "Vue": "vuejs",
}
# shortcut: reads the first 100 owned repos, paginate if there are ever more
QUERY = """
query($login: String!) {
  user(login: $login) {
    followers { totalCount }
    contributionsCollection { contributionYears totalCommitContributions totalPullRequestReviewContributions }
    pullRequests { totalCount }
    issues { totalCount }
    repositoriesContributedTo(contributionTypes: [COMMIT, ISSUE, PULL_REQUEST, REPOSITORY]) { totalCount }
    repositories(first: 100, ownerAffiliations: OWNER, isFork: false) {
      nodes {
        stargazerCount
        languages(first: 20, orderBy: {field: SIZE, direction: DESC}) { edges { size node { name color } } }
      }
    }
  }
}
"""
Stat = tuple[str, str, str]  # value, label, detail
Language = tuple[str, str, float]  # name, color, share
Run = tuple[int, date | None, date | None]  # length, first day, last day


def query(text: str, login: str) -> dict:
    result = subprocess.run(
        ["gh", "api", "graphql", "-f", f"query={text}", "-f", f"login={login}"],
        check=True,
        stdout=subprocess.PIPE,
        encoding="utf-8",
    )
    return json.loads(result.stdout)["data"]["user"]


def daily_counts(login: str, years: list[int]) -> dict[date, int]:
    calendars = " ".join(
        f'y{year}: contributionsCollection(from: "{year}-01-01T00:00:00Z", to: "{year}-12-31T23:59:59Z")'
        " { contributionCalendar { weeks { contributionDays { date contributionCount } } } }"
        for year in years
    )
    user = query(f"query($login: String!) {{ user(login: $login) {{ {calendars} }} }}", login)
    days = {
        date.fromisoformat(day["date"]): day["contributionCount"]
        for year in user.values()
        for week in year["contributionCalendar"]["weeks"]
        for day in week["contributionDays"]
    }
    today = datetime.now(timezone.utc).date()
    return {day: count for day, count in sorted(days.items()) if day <= today}


def streaks(days: dict[date, int]) -> tuple[Run, Run]:
    """Return the current and longest streaks. A quiet last day does not end the current streak yet.

    >>> def on(*counts): return {date(2026, 1, i + 1): count for i, count in enumerate(counts)}
    >>> [run[0] for run in streaks(on(1, 1, 1, 0, 2, 5, 0))]
    [2, 3]
    >>> [run[0] for run in streaks(on(1, 1, 0, 0))]
    [0, 2]
    """
    current: Run = (0, None, None)
    longest = current
    last = max(days)
    for day, count in days.items():
        if count:
            current = (current[0] + 1, current[1] or day, day)
            longest = max(longest, current, key=lambda run: run[0])
        elif day != last:
            current = (0, None, None)
    return current, longest


def rank(commits: int, prs: int, issues: int, reviews: int, stars: int, followers: int) -> str:
    """Grade with the formula github-readme-stats uses, so it matches the old card."""

    def exponential(x: float) -> float:
        return 1 - 2**-x

    def log_normal(x: float) -> float:
        return x / (1 + x)

    score = (
        2 * exponential(commits / 250)
        + 3 * exponential(prs / 50)
        + exponential(issues / 25)
        + exponential(reviews / 2)
        + 4 * log_normal(stars / 50)
        + log_normal(followers / 10)
    ) / 12
    percentile = 100 * (1 - score)
    grades = [(1, "S"), (12.5, "A+"), (25, "A"), (37.5, "A-"), (50, "B+"), (62.5, "B"), (75, "B-"), (87.5, "C+")]
    return next((grade for limit, grade in grades if percentile <= limit), "C")


def short(day: date) -> str:
    return f"{day:%b} {day.day}"


def span(run: Run) -> str:
    _, first, last = run
    if not first or not last:
        return ""
    return short(first) if first == last else f"{short(first)} - {short(last)}"


def summarize(user: dict, days: dict[date, int]) -> tuple[list[Stat], list[Language]]:
    repos = user["repositories"]["nodes"]
    sizes: Counter[str] = Counter()
    colors: dict[str, str] = {}
    for repo in repos:
        for edge in repo["languages"]["edges"]:
            name = edge["node"]["name"]
            sizes[name] += edge["size"]
            colors[name] = edge["node"]["color"] or "#8b949e"
    top = sizes.most_common(8)
    assert top, "no language data returned"
    total = sum(size for _, size in top)

    activity = user["contributionsCollection"]
    commits, reviews = activity["totalCommitContributions"], activity["totalPullRequestReviewContributions"]
    prs, issues = user["pullRequests"]["totalCount"], user["issues"]["totalCount"]
    stars = sum(repo["stargazerCount"] for repo in repos)
    current, longest = streaks(days)
    first = next(day for day, count in days.items() if count)
    stats = [
        (f"{commits:,}", "commits", "last year"),
        (f"{prs:,}", "pull requests", ""),
        (f"{issues:,}", "issues", ""),
        (f"{sum(days.values()):,}", "contributions", f"since {short(first)}, {first.year}"),
        (f"{current[0]}", "day current streak", span(current)),
        (f"{longest[0]}", "day longest streak", span(longest)),
        (f"{user['repositoriesContributedTo']['totalCount']}", "repos contributed to", "last year"),
        (f"{stars:,}", "stars earned", ""),
        (rank(commits, prs, issues, reviews, stars, user["followers"]["totalCount"]), "rank", ""),
    ]
    return stats, [(name, colors[name], size / total) for name, size in top]


def fetch(path: str) -> str:
    with urlopen(f"{DEVICON}/{path}", timeout=15) as response:
        return response.read().decode("utf-8")


def download_logo(language: str, path: Path) -> bool:
    """Save the language's Devicon logo. A missing logo must never stop the stats from updating."""
    wanted = DEVICON_NAMES.get(language, language).lower()
    try:
        for icon in json.loads(fetch("devicon.json")):
            if wanted not in (name.lower() for name in [icon["name"], *icon["altnames"]]):
                continue
            slug, versions = icon["name"], icon["versions"]["svg"]
            version = "original" if "original" in versions else versions[0]
            source = fetch(f"icons/{slug}/{slug}-{version}.svg")
            ElementTree.fromstring(source)
            source = re.sub(r"<\?xml.*?\?>|<!DOCTYPE[^>]*>|<!--.*?-->", "", source, flags=re.S).strip()
            # logos share one SVG, so their ids must not clash
            source = re.sub(r'(\bid="|url\(#|href="#)', rf"\g<1>{slug}-", source)
            path.write_text(source + "\n", encoding="utf-8")
            return True
    except (OSError, ValueError, ElementTree.ParseError) as error:
        print(f"no logo for {language}: {error}", file=sys.stderr)
    return False


def logo(name: str) -> str:
    path = ROOT / f".github/logos/{name}.svg"
    if not path.exists() and not download_logo(name, path):
        return ""
    return re.sub(
        r"<svg ([^>]*)>",
        lambda m: '<svg width="18" height="18" ' + re.sub(r'\b(width|height)="[^"]*"', "", m[1]) + ">",
        path.read_text(encoding="utf-8").strip(),
        count=1,
    )


def svg(title: str, body: str, theme: dict[str, str]) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="410" height="300" viewBox="0 0 410 300"><title>{title}</title>'
        f"<style>text{{font:13px system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;fill:{theme['text']}}}"
        f".t{{font-size:16px;font-weight:600}}.n{{font-size:28px;font-weight:700;fill:{theme['accent']}}}"
        f".d{{font-size:12px;opacity:.7}}.l{{stroke:{theme['line']}}}.b{{fill:{theme['line']}}}</style>"
        f'<rect x=".5" y=".5" width="409" height="299" rx="8" fill="{theme["card"]}" class="l"/>'
        f'<text class="t" x="205" y="32" text-anchor="middle">{title}</text>{body}</svg>\n'
    )


def numbers(stats: list[Stat]) -> str:
    dividers = "".join(f'<path class="l" d="M20 {y}.5H390"/>' for y in (48, 131, 214))
    return dividers + '<g text-anchor="middle">' + "".join(
        f'<text class="n" x="{80 + i % 3 * 125}" y="{80 + i // 3 * 83}">{value}</text>'
        f'<text x="{80 + i % 3 * 125}" y="{99 + i // 3 * 83}">{label}</text>'
        f'<text class="d" x="{80 + i % 3 * 125}" y="{116 + i // 3 * 83}">{detail}</text>'
        for i, (value, label, detail) in enumerate(stats)
    ) + "</g>"


def chart(shares: list[Language]) -> str:
    widest = max(share for _, _, share in shares)
    return '<path class="l" d="M20 48.5H390"/>' + "".join(
        f'<g transform="translate(20 {62 + i * 29})">{logo(name)}<text x="28" y="14">{escape(name)}</text>'
        f'<rect class="b" x="112" y="4" width="200" height="10" rx="5"/>'
        f'<rect x="112" y="4" width="{max(10, 200 * share / widest):.0f}" height="10" rx="5" fill="{color}"/>'
        f'<text x="370" y="14" text-anchor="end">{share:.1%}</text></g>'
        for i, (name, color, share) in enumerate(shares)
    )


def picture(name: str, alt: str) -> str:
    return (
        f'<picture><source media="(prefers-color-scheme: dark)" srcset="./profile/{name}-dark.svg">'
        f'<img src="./profile/{name}.svg" alt="{escape(alt)}" width="410"></picture>'
    )


def replace_stats(readme: str, stats: str) -> str:
    updated, count = re.subn(
        r"(<!-- stats:start -->\n).*?(\n<!-- stats:end -->)", lambda m: m[1] + stats + m[2], readme, flags=re.S
    )
    assert count == 1, "expected exactly one stats block in README.md"
    return updated


def write(stats: list[Stat], shares: list[Language]) -> None:
    summary = ", ".join(f"{value} {label}" + (f" ({detail})" if detail else "") for value, label, detail in stats)
    languages = "Most used languages: " + ", ".join(f"{name} {share:.1%}" for name, _, share in shares)
    block = "\n".join(['<p align="center">', picture("stats", summary), picture("languages", languages), "</p>"])
    readme = replace_stats(README.read_text(encoding="utf-8"), block)
    for suffix, theme in THEMES.items():
        (ROOT / f"profile/stats{suffix}.svg").write_text(svg("Activity", numbers(stats), theme), encoding="utf-8")
        (ROOT / f"profile/languages{suffix}.svg").write_text(
            svg("Most used languages", chart(shares), theme), encoding="utf-8"
        )
    README.write_text(readme, encoding="utf-8")
    print(block)


if __name__ == "__main__":
    login = sys.argv[1]
    user = query(QUERY, login)
    write(*summarize(user, daily_counts(login, user["contributionsCollection"]["contributionYears"])))
