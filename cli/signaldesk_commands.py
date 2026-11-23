"""The commands SignalDesk adds to the CLI: ``screen`` and ``sources`` (fork-owned).

Kept apart from ``main.py`` so an upstream release that reworks its commands
does not collide with these; ``main.py`` only calls ``register``.
"""

from __future__ import annotations

import typer
from rich.table import Table

from cli.display import console
from tradingagents.dataflows.health import check_sources
from tradingagents.default_config import DEFAULT_CONFIG
from tradingagents.screener import UNIVERSES, run_screen

_STATUS_STYLE = {"ok": "green", "empty": "yellow", "withheld": "yellow", "unavailable": "red", "error": "red",
                 "not_configured": "yellow", "not_applicable": "dim"}
_STATUS_TEXT = {"ok": "working", "empty": "no data", "withheld": "withheld", "unavailable": "unavailable",
                "error": "error", "not_configured": "needs a key", "not_applicable": "n/a"}


def _percent(value: float | None, scale: float = 1.0) -> str:
    return "—" if value is None else f"{value * scale:+.0f}%"


def screen(
    universe: str = typer.Argument(..., help="One of: " + ", ".join(UNIVERSES)),
    horizon: str = typer.Option("swing", "--horizon", help="swing (weeks to months) or invest (a year or more)"),
    top: int = typer.Option(20, "--top", help="How many candidates to show"),
    tickers: str = typer.Option(None, "--tickers", help="Comma-separated tickers, for the custom universe"),
    as_of: str = typer.Option(None, "--as-of", help="Run the screen on a past date and report what the picks did after"),
    research: bool = typer.Option(False, "--research", help="Have the deep model triage the shortlist (one model call)"),
):
    """Rank a universe for a horizon, to decide where full analyses should go."""
    try:
        result = run_screen(universe.strip().lower(), horizon.strip().lower(), top=top, as_of=as_of,
                            tickers=[t for t in (tickers or "").split(",") if t.strip()] or None,
                            progress=lambda stage, done, total: console.print(f"[dim]{stage}…[/dim]") if not done else None)
    except Exception as exc:  # an unknown universe, an empty list or a vendor outage is a setup error
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from None
    regime = result["regime"]
    console.print(f"\n[bold]{result['universe_label']} · {result['horizon_label']}[/bold] "
                  f"({result['holding']}) as of {result['as_of']}: {result['screened']} of {result['members']} screened")
    console.print(f"Market: [bold]{regime['state'].replace('_', '-')}[/bold]. {regime['text']}")
    table = Table(show_lines=False)
    for column in ("#", "Ticker", "Name", "Score", "3m", "12m", "Setup", "Why"):
        table.add_column(column, justify="right" if column in ("#", "Score", "3m", "12m") else "left")
    for candidate in result["candidates"]:
        metrics, structure = candidate["metrics"], candidate.get("structure") or {}
        table.add_row(str(candidate["rank"]), candidate["symbol"], str(candidate["name"])[:28],
                      f"{candidate['score']:.0f}", _percent(metrics.get("ret_3m"), 100),
                      _percent(metrics.get("ret_12m"), 100), structure.get("label", "—"),
                      "; ".join(candidate["reasons"][:2] + candidate["flags"][:1]))
    console.print(table)
    for sessions, stats in (result.get("validation") or {}).items():
        console.print(f"After {stats['sessions']} sessions ({sessions}): the top {stats['picks']} returned "
                      f"{stats['picks_mean']:+.1f}% on average (median {stats['picks_median']:+.1f}%) against a "
                      f"universe median of {stats['universe_median']:+.1f}%; {stats['picks_positive']:.0f}% rose, "
                      f"{stats['picks_beating_median']:.0f}% beat the median.")
    for note in result["notes"]:
        console.print(f"[dim]{note}[/dim]")
    if research:
        from tradingagents.llm_clients import create_tier_client
        from tradingagents.screener.research import research_shortlist

        try:
            llm = create_tier_client(DEFAULT_CONFIG, "deep").get_llm()
            answer = research_shortlist(result, llm, count=min(top, 10),
                                        progress=lambda stage, done, total: console.print(f"[dim]{stage}…[/dim]"))
        except Exception as exc:  # a missing key or a provider error
            console.print(f"[red]Research failed: {exc}[/red]")
            raise typer.Exit(code=1) from None
        console.print("\n" + answer["markdown"])


def sources(
    ticker: str = typer.Argument(..., help="The instrument to ask every data source about, e.g. NVDA, NXT.AX, BTC-USD"),
    date: str = typer.Option(None, "--date", help="Analysis date, YYYY-MM-DD; omit for today"),
):
    """Ask every data source for one ticker and show what each returned."""
    report = check_sources(ticker, date, DEFAULT_CONFIG)
    console.print(f"\n[bold]{report['ticker']}[/bold] ({report['kind']}) as of {report['as_of']}: "
                  f"{report['working']} of {report['applicable']} applicable sources returned data")
    table = Table()
    for column in ("Group", "Source", "Status", "Time", "Detail"):
        table.add_column(column)
    for row in report["sources"]:
        style = _STATUS_STYLE.get(row["status"], "white")
        table.add_row(row["group"], row["label"], f"[{style}]{_STATUS_TEXT.get(row['status'], row['status'])}[/{style}]",
                      f"{row['seconds']:.1f}s", row["detail"][:90] if row["status"] != "ok" else f"{row['chars']:,} characters")
    console.print(table)
    for key in report["keys"]:
        if not key["configured"]:
            console.print(f"[dim]Optional: {key['name']} ({', '.join(key['env'])}): {key['unlocks']}. {key['how']}.[/dim]")


def register(app: typer.Typer) -> None:
    app.command()(screen)
    app.command()(sources)
