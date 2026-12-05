"""`runner` command line (SPEC.md section 9)."""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from enum import Enum
from pathlib import Path
from typing import Iterator, Optional

import typer
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.progress import BarColumn, MofNCompleteColumn, Progress, TextColumn, TimeElapsedColumn
from rich.table import Table

from achievement_runner import __version__
from achievement_runner.client import GitHubAPIError, GitHubClient
from achievement_runner.config import ConfigError, Settings, load_settings
from achievement_runner.planner import NEXT, PlanItem, build_plan
from achievement_runner.runners import galaxy_brain as gb
from achievement_runner.runners import pair_extraordinaire, pull_shark, quickdraw
from achievement_runner.runners.base import RunnerContext, SafetyError, ensure_owner, recover_in_flight
from achievement_runner.state import StateStore, reconcile, refresh_galaxy_answers, remote_counts
from achievement_runner.tiers import BADGE_TITLES, Badge, Tier, highest_tier, next_tier

app = typer.Typer(
    help="Earn GitHub achievements on your own sandbox repo, within GitHub's Acceptable Use Policy.",
    no_args_is_help=True,
    add_completion=False,
)
console = Console()



class RunBadge(str, Enum):
    QUICKDRAW = "quickdraw"
    YOLO = "yolo"
    PULL_SHARK = "pull-shark"
    PAIR = "pair"
    ALL = "all"


class TierChoice(str, Enum):
    NEXT = "next"
    BASE = "base"
    BRONZE = "bronze"
    SILVER = "silver"
    GOLD = "gold"

CALLS_PER_CYCLE = {Badge.QUICKDRAW: 2, Badge.PULL_SHARK: 8, Badge.PAIR: 8}
SECONDS_PER_CALL = 1.5


# ---------------------------------------------------------------------- helpers


def _log(message: str) -> None:
    console.print(f"[dim]{message}[/dim]")


def _settings() -> Settings:
    try:
        return load_settings()
    except ConfigError as exc:
        console.print(f"[red]Config error:[/red] {exc}")
        raise typer.Exit(1)


def _client(settings: Settings, dry_run: bool = False) -> GitHubClient:
    return GitHubClient(settings.github_token.get_secret_value(), dry_run=dry_run, log=_log)


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except (ConfigError, SafetyError) as exc:
        console.print(f"[red]Refused:[/red] {exc}")
        raise typer.Exit(1)
    except gb.GalaxyBrainError as exc:
        console.print(f"[yellow]{exc}[/yellow]")
        raise typer.Exit(1)
    except GitHubAPIError as exc:
        console.print(f"[red]GitHub API error:[/red] {exc}")
        raise typer.Exit(2)
    except KeyboardInterrupt:
        console.print("\n[yellow]Interrupted. Progress is saved; run the same command again to resume.[/yellow]")
        raise typer.Exit(130)


def _wait_for_gap(store: StateStore, min_gap: float) -> None:
    wait = gb.seconds_until_allowed(store, min_gap)
    if wait > 0:
        with console.status(f"Spacing posts out: waiting {wait:.0f}s…"):
            time.sleep(wait)


def _hourly_check_in(store: StateStore) -> None:
    count = gb.posts_in_last_hour(store)
    if count >= gb.HOURLY_CHECK_IN:
        typer.confirm(
            f"You've posted {count} times in the last hour. Still writing real, careful answers?",
            default=True,
            abort=True,
        )


def _edit(template: str) -> Optional[str]:
    """Open the user's editor ($VISUAL / $EDITOR, else Notepad or nano) and return the text.

    Returns None if the file was saved unchanged or the editor failed.
    """
    editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or ("notepad" if sys.platform == "win32" else "nano")
    fd, name = tempfile.mkstemp(suffix=".md", prefix="runner-")
    path = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(template)
        console.print(f"[dim]Opening {editor}. Save and close it when you're done.[/dim]")
        result = subprocess.run([*shlex.split(editor, posix=sys.platform != "win32"), str(path)])
        if result.returncode != 0:
            return None
        text = path.read_text(encoding="utf-8")
        return None if text == template else text
    finally:
        path.unlink(missing_ok=True)


@app.callback(invoke_without_command=True)
def _main(
    version: bool = typer.Option(False, "--version", help="Show the version and exit."),
) -> None:
    if version:
        console.print(f"github-achievement-runner {__version__}")
        raise typer.Exit()


def _merged_total(settings: Settings, remote: dict) -> int:
    """Merged PRs for Pull Shark: what search sees plus the user's EXTRA_MERGED_PRS."""
    return int(remote["merged_prs_total"]) + settings.extra_merged_prs


# ---------------------------------------------------------------------- status


@app.command()
def status() -> None:
    """Show progress toward each badge tier."""
    settings = _settings()
    with _errors():
        owner, repo = settings.require_target()
        with _client(settings) as client:
            store = StateStore(settings.state_file, repo=f"{owner}/{repo}")
            with console.status("Reading progress from GitHub…"):
                remote = remote_counts(client, owner, repo)
                reconcile(store, remote)
                accepted, pending = refresh_galaxy_answers(client, store)

        counts = {
            Badge.QUICKDRAW: store.state.count(Badge.QUICKDRAW),
            Badge.YOLO: 1 if store.state.count(Badge.PULL_SHARK) or store.state.count(Badge.PAIR) else 0,
            Badge.PULL_SHARK: _merged_total(settings, remote),
            Badge.PAIR: store.state.count(Badge.PAIR),
            Badge.GALAXY_BRAIN: accepted,
        }
        table = Table(title=f"Achievement progress · {owner}/{repo}")
        for col in ("Badge", "Count", "Tier reached", "Next tier", "Remaining"):
            table.add_column(col)
        for badge, count in counts.items():
            reached = highest_tier(badge, count)
            nxt = next_tier(badge, count)
            table.add_row(
                BADGE_TITLES[badge],
                str(count),
                reached.value if reached else "–",
                f"{nxt[0].value} ({nxt[1]})" if nxt else "all done",
                str(nxt[1] - count) if nxt else "0",
            )
        console.print(table)
        extra = f" + {settings.extra_merged_prs} from EXTRA_MERGED_PRS" if settings.extra_merged_prs else ""
        console.print(
            f"[dim]Pull Shark: {remote['merged_prs_total']} merged PRs found by GitHub search{extra}; "
            f"{remote[Badge.PULL_SHARK.value]} were made by this tool. Search only sees repos your token "
            "can read and can lag a minute or two.[/dim]"
        )
        if pending:
            console.print(f"[dim]Galaxy Brain: {pending} answer(s) still waiting for the asker to accept.[/dim]")
        if store.state.in_flight:
            console.print(f"[yellow]An interrupted cycle on {store.state.in_flight.branch} will be finished next run.[/yellow]")


# ---------------------------------------------------------------------- run


@app.command()
def run(
    badge: RunBadge = typer.Option(..., "--badge", "-b", help="Badge to work on."),
    tier: TierChoice = typer.Option(
        TierChoice.NEXT, "--tier", "-t", help="Tier to reach. 'next' = the first tier you haven't reached yet."
    ),
    delay: float = typer.Option(18.0, "--delay", min=5.0, help="Seconds between cycles."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Log the planned writes without sending them."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip the confirmation prompt."),
) -> None:
    """Run the automated badges on your sandbox repo. (Galaxy Brain is never automated.)"""
    settings = _settings()
    with _errors():
        owner, repo = settings.require_target()
        badges = [Badge.QUICKDRAW, Badge.PULL_SHARK, Badge.PAIR] if badge is RunBadge.ALL else [Badge(badge.value)]
        coauthor = settings.require_coauthor() if Badge.PAIR in badges else None
        if coauthor and not settings.coauthor_is_noreply:
            console.print(
                "[yellow]COAUTHOR_EMAIL isn't a users.noreply.github.com address. It must be linked to the "
                "co-author's GitHub account or the commit won't count as co-authored.[/yellow]"
            )

        with _client(settings, dry_run=dry_run) as client:
            login = ensure_owner(client, owner)
            store = StateStore(settings.state_file, repo=f"{owner}/{repo}", read_only=dry_run)
            ctx = RunnerContext(client=client, owner=owner, repo=repo, store=store, delay=delay, log=_log)
            with console.status("Checking existing progress…"):
                remote = remote_counts(client, owner, repo)
                reconcile(store, remote)
            recover_in_flight(ctx)

            goal = NEXT if tier is TierChoice.NEXT else Tier(tier.value)
            plan = build_plan(badges, goal, dict(store.state.counts), _merged_total(settings, remote))
            _print_plan(plan, delay, login, owner, repo, dry_run)
            if not any(item.remaining for item in plan):
                console.print("[green]Nothing to do: every requested tier is already reached.[/green]")
                return
            if not dry_run and not yes:
                typer.confirm("Start?", default=True, abort=True)

            for item in plan:
                if item.remaining > 0:
                    _run_one(ctx, item.badge, item.local_target, item.remaining, coauthor)

        if dry_run:
            console.print(f"[cyan]Dry run finished: {len(client.dry_run_calls)} write(s) planned, none sent.[/cyan]")
        else:
            console.print("[green]Done.[/green] Achievements can take a few minutes to appear on your profile.")


def _print_plan(plan: list[PlanItem], delay: float, login: str, owner: str, repo: str, dry_run: bool) -> None:
    table = Table(title=f"Plan for {owner}/{repo} (token: {login}){' · DRY RUN' if dry_run else ''}")
    for col in ("Badge", "Have", "Goal", "Cycles", "Writes", "Est. time"):
        table.add_column(col)
    for item in plan:
        if item.all_done:
            goal = "all tiers done"
        else:
            goal = f"{item.tier.value} ({item.target})" if item.tier else str(item.target)
        calls = CALLS_PER_CYCLE.get(item.badge, CALLS_PER_CYCLE[Badge.PULL_SHARK])
        writes = item.remaining * (2 if item.badge is Badge.QUICKDRAW else 5)
        seconds = item.remaining * (calls * SECONDS_PER_CALL) + max(0, item.remaining - 1) * delay
        table.add_row(
            BADGE_TITLES[item.badge], str(item.current), goal, str(item.remaining), str(writes),
            _duration(seconds) if item.remaining else "–",
        )
    console.print(table)


def _duration(seconds: float) -> str:
    minutes = int(seconds // 60)
    if minutes >= 60:
        return f"~{minutes // 60}h {minutes % 60}m"
    return f"~{minutes}m {int(seconds % 60)}s" if minutes else f"~{int(seconds)}s"


def _run_one(ctx: RunnerContext, b: Badge, local_target: int, remaining: int, coauthor: tuple[str, str] | None) -> None:
    columns = (TextColumn("{task.description}"), BarColumn(), MofNCompleteColumn(), TimeElapsedColumn())
    counter_badge = Badge.PULL_SHARK if b is Badge.YOLO else b
    start = ctx.store.state.count(counter_badge)
    with Progress(*columns, console=console, transient=False) as progress:
        task = progress.add_task(BADGE_TITLES[b], total=remaining)

        def on_progress(count: int) -> None:
            progress.update(task, completed=count - start)

        if b is Badge.QUICKDRAW:
            quickdraw.run(ctx, local_target, on_progress)
        elif b is Badge.YOLO:
            pull_shark.run_yolo(ctx, on_progress)
        elif b is Badge.PULL_SHARK:
            pull_shark.run(ctx, local_target, on_progress)
        elif b is Badge.PAIR and coauthor:
            pair_extraordinaire.run(ctx, local_target, coauthor[0], coauthor[1], on_progress)


# ---------------------------------------------------------------------- galaxy brain


@app.command()
def discover(
    repo: list[str] = typer.Option([], "--repo", "-r", help="owner/name to search (repeatable). Default: repos you starred or contributed to."),
    keyword: Optional[str] = typer.Option(None, "--keyword", "-k", help="Only threads mentioning this word."),
    max_age: int = typer.Option(30, "--max-age", help="Ignore threads older than this many days."),
    limit: int = typer.Option(20, "--limit", help="Maximum results."),
    pick: bool = typer.Option(True, "--pick/--no-pick", help="After the list, ask which question to answer."),
    min_gap: float = typer.Option(gb.DEFAULT_MIN_GAP, "--min-gap", min=0.0, help="Minimum seconds between your posts."),
    dry_run: bool = typer.Option(False, "--dry-run", help="If you pick a question, show what would be posted without posting."),
) -> None:
    """Galaxy Brain: find unanswered Q&A discussions, then pick one to answer yourself."""
    settings = _settings()
    with _errors(), _client(settings, dry_run=dry_run) as client:
        with console.status("Looking for unanswered questions…"):
            found = gb.discover(client, repo or None, keyword=keyword, max_age_days=max_age, limit=limit)
        if not found:
            console.print("No matching unanswered questions. Try --repo, a wider --max-age, or another --keyword.")
            return
        table = Table(title="Unanswered Q&A discussions")
        table.add_column("#", justify="right")
        for col in ("Repo", "Title", "Replies", "Opened", "URL"):
            table.add_column(col, overflow="fold")
        for i, c in enumerate(found, 1):
            table.add_row(str(i), c.repo, c.title, str(c.replies), c.created_at.date().isoformat(), c.url)
        console.print(table)
        if not pick:
            console.print("[dim]Answer one with:  runner answer <URL>[/dim]")
            return

        raw = typer.prompt(
            f"Answer which one? (1-{len(found)}, or Enter to skip)", default="", show_default=False
        ).strip()
        if not raw:
            console.print("[dim]Skipped. You can also answer later with:  runner answer <URL>[/dim]")
            return
        if not raw.isdigit() or not 1 <= int(raw) <= len(found):
            raise gb.GalaxyBrainError(f"'{raw}' isn't a number from 1 to {len(found)}. Nothing was posted.")
        store = StateStore(settings.state_file, read_only=dry_run)
        _answer_flow(client, store, found[int(raw) - 1].url, min_gap)


@app.command()
def answer(
    url: str = typer.Argument(..., help="Discussion URL, e.g. https://github.com/owner/repo/discussions/12"),
    min_gap: float = typer.Option(gb.DEFAULT_MIN_GAP, "--min-gap", min=0.0, help="Minimum seconds between your posts."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show what would be posted without posting."),
) -> None:
    """Galaxy Brain: write an answer in your editor and post it after you confirm."""
    settings = _settings()
    with _errors(), _client(settings, dry_run=dry_run) as client:
        store = StateStore(settings.state_file, read_only=dry_run)
        _answer_flow(client, store, url, min_gap)


def _answer_flow(client: GitHubClient, store: StateStore, url: str, min_gap: float) -> None:
    """Show the thread, collect a human-written answer in the editor, confirm, post."""
    login = client.viewer_login()
    discussion = gb.fetch_discussion(client, url)
    gb.check_can_answer(discussion, login)

    console.print(Panel(Markdown(discussion["body"] or "_(no body)_"), title=discussion["title"], subtitle=discussion["url"]))
    for comment in discussion["comments"]["nodes"]:
        who = (comment.get("author") or {}).get("login", "ghost")
        console.print(Panel(Markdown(comment["body"]), title=f"reply from {who}", border_style="dim"))

    template = (
        "\n\n#~ Write your answer above. Lines starting with #~ are removed.\n"
        f"#~ Question: {discussion['title']}\n#~ {discussion['url']}\n"
    )
    body = gb.validate_text(_edit(template), gb.MIN_ANSWER_CHARS)
    console.print(Panel(Markdown(body), title="Your answer (preview)", border_style="cyan"))
    typer.confirm("Post this answer?", default=False, abort=True)
    _hourly_check_in(store)
    _wait_for_gap(store, min_gap)
    comment = gb.post_answer(client, store, discussion, body)
    if client.dry_run:
        console.print(f"[cyan]Dry run: nothing was posted.[/cyan] Your answer would have gone to {discussion['url']}")
        return
    console.print(f"[green]Posted:[/green] {comment['url']}")
    console.print("[dim]It counts toward Galaxy Brain once the asker accepts it. Check with: runner status[/dim]")


@app.command()
def ask(
    repo: str = typer.Option(..., "--repo", "-r", help="owner/name with Discussions enabled (co-op: your partner's sandbox, or yours)."),
    title: Optional[str] = typer.Option(None, "--title", help="Question title (asked for if omitted)."),
    min_gap: float = typer.Option(gb.DEFAULT_MIN_GAP, "--min-gap", min=0.0, help="Minimum seconds between your posts."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show what would be posted without posting."),
) -> None:
    """Co-op: post a real question you wrote, for your partner to answer."""
    settings = _settings()
    owner, _, name = repo.partition("/")
    if not owner or not name:
        console.print("[red]--repo must look like owner/name[/red]")
        raise typer.Exit(1)
    with _errors(), _client(settings, dry_run=dry_run) as client:
        store = StateStore(settings.state_file, read_only=dry_run)
        title = title or typer.prompt("Question title")
        if len(title.strip()) < 10:
            raise gb.GalaxyBrainError("Give the question a descriptive title (at least 10 characters).")
        template = "\n\n#~ Describe your question above. Lines starting with #~ are removed.\n"
        body = gb.validate_text(_edit(template), gb.MIN_QUESTION_CHARS, what="question")
        console.print(Panel(Markdown(body), title=title, border_style="cyan"))
        typer.confirm(f"Post this question to {repo}?", default=False, abort=True)
        _hourly_check_in(store)
        _wait_for_gap(store, min_gap)
        discussion = gb.create_question(client, store, owner, name, title.strip(), body)
        if client.dry_run:
            console.print(f"[cyan]Dry run: nothing was posted.[/cyan] Your question would have gone to {repo}.")
        else:
            console.print(f"[green]Posted:[/green] {discussion['url']}")


@app.command()
def accept(
    url: str = typer.Argument(..., help="URL of a discussion you started."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show what would happen without changing anything."),
) -> None:
    """Co-op: accept an answer on a discussion you started."""
    settings = _settings()
    with _errors(), _client(settings, dry_run=dry_run) as client:
        discussion = gb.fetch_discussion(client, url)
        comments = gb.acceptable_comments(discussion, client.viewer_login())
        if not comments:
            console.print("No replies from other people yet.")
            return
        for i, comment in enumerate(comments, 1):
            who = (comment.get("author") or {}).get("login", "ghost")
            marker = " [green](accepted)[/green]" if comment.get("isAnswer") else ""
            console.print(Panel(Markdown(comment["body"]), title=f"{i}. {who}{marker}"))
        choice = typer.prompt("Which reply answers your question? (number)", type=int)
        if not 1 <= choice <= len(comments):
            raise gb.GalaxyBrainError(f"Pick a number from 1 to {len(comments)}.")
        chosen = comments[choice - 1]
        typer.confirm(f"Mark reply {choice} as the answer?", default=True, abort=True)
        gb.accept_answer(client, chosen["id"])
        if client.dry_run:
            console.print("[cyan]Dry run: nothing was changed.[/cyan]")
        else:
            console.print("[green]Answer accepted.[/green]")


if __name__ == "__main__":
    app()
