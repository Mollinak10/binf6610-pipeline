"""A results dashboard for the variant-call runs in the week-9 database.

    python3 dashboard/app.py runs.db [port]      # then open http://127.0.0.1:8050

Two pages: / lists every run, and /results?run=<run_id> shows one run's samples,
three plots of its sites, and a table of its sites that a click on a bar narrows.
"""
import os
import sqlite3
import sys
from urllib.parse import parse_qs

import dash_ag_grid as dag
import pandas as pd
import plotly.express as px
from dash import Dash, Input, Output, State, ctx, dcc, html

DB = sys.argv[1]
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8050
HERE = os.path.dirname(os.path.abspath(__file__))
Q1 = os.path.join(HERE, "..", "db", "queries", "q1.sql")

TRANSITIONS = ({"A", "G"}, {"C", "T"})


# ------------------------------------------------------------------ reading the database
def query(sql, params=()):
    """Run one query on the database named on the command line, in its own connection."""
    con = sqlite3.connect(DB)      # opened here: Dash runs each callback in a thread of its own
    try:
        return pd.read_sql_query(sql, con, params=params)
    finally:
        con.close()


def site_type(ref, alt):
    """multiallelic if alt holds a comma; SNP if ref and alt are one base each; otherwise indel."""
    if "," in alt:
        return "multiallelic"
    if len(ref) == 1 and len(alt) == 1:
        return "SNP"
    return "indel"


def snp_class(ref, alt):
    """Among SNPs: A<->G and C<->T are transitions, every other change a transversion."""
    return "transition" if {ref.upper(), alt.upper()} in TRANSITIONS else "transversion"


def run_sites(run_id):
    """Every site of one run, with its type and, for SNPs, its Ts/Tv class."""
    sites = query("SELECT chrom, pos, ref, alt, qual, filter FROM variants WHERE run_id = ?",
                  params=(run_id,))
    sites["type"] = [site_type(r, a) for r, a in zip(sites["ref"], sites["alt"])]
    sites["titv"] = [snp_class(r, a) if t == "SNP" else None
                     for r, a, t in zip(sites["ref"], sites["alt"], sites["type"])]
    return sites


def run_id_from(search):
    """The run id in ?run=<run_id>, or None."""
    values = parse_qs((search or "").lstrip("?")).get("run")
    return values[0] if values else None


def grid(id_, df, height=None):
    """An AG Grid of a data frame: its rows in rowData, its columns in columnDefs."""
    extra = {"style": {"height": height}} if height else {}
    return dag.AgGrid(id=id_,
                      rowData=df.to_dict("records"),
                      columnDefs=[{"field": c} for c in df.columns],
                      columnSize="sizeToFit",
                      dashGridOptions={"pagination": True, "paginationPageSize": 20},
                      **extra)


SITE_COLUMNS = ["chrom", "pos", "ref", "alt", "qual", "filter"]


def count_bar(counts, name, title):
    """A bar chart of category counts: one bar for each category, with its number of sites."""
    df = counts.rename_axis(name).reset_index(name="sites")
    fig = px.bar(df, x=name, y="sites", title=title)
    fig.update_xaxes(type="category")
    return fig


# ------------------------------------------------------------------ the two pages
def runs_page():
    with open(Q1) as f:
        runs = query(f.read())
    links = [html.Li(dcc.Link(r, href=f"/results?run={r}")) for r in runs["run_id"]]
    return html.Div([
        html.H1("Variant-call runs"),
        html.P("Open a run to see its samples, its sites and three plots of them."),
        html.Ul(links),
        grid("runs-table", runs),
    ])


def results_page(run_id):
    known = query("SELECT run_id FROM runs WHERE run_id = ?", params=(run_id,))
    if known.empty:
        return html.Div([html.H1("No such run"), html.P(f"There is no run {run_id!r}."),
                         dcc.Link("Back to the runs", href="/")])

    samples = query(
        "SELECT rs.sample_id, rs.condition, s.phenotype, s.is_synthetic_phenotype"
        " FROM run_samples AS rs LEFT JOIN samples AS s ON s.sample_id = rs.sample_id"
        " WHERE rs.run_id = ? ORDER BY rs.sample_id", params=(run_id,)).fillna("")
    sites = run_sites(run_id)
    snps = sites[sites["type"] == "SNP"]

    fig_filter = count_bar(sites["filter"].value_counts(), "filter",
                           "How many sites passed, and why did the others fail?")
    fig_type = count_bar(sites["type"].value_counts(), "type",
                         "How many SNPs, indels and multiallelic sites?")
    fig_titv = count_bar(snps["titv"].value_counts(), "class",
                         "Among SNPs, how many transitions and transversions?")
    fig_qual = px.histogram(sites, x="qual", nbins=50, title="How confident are the calls?")

    return html.Div([
        dcc.Link("← All runs", href="/"),
        html.H1(f"Run {run_id}"),
        html.H2("Samples"),
        html.P("The phenotypes in this course are synthetic (made up); is_synthetic_phenotype says so.",
               style={"fontStyle": "italic"}),
        grid("samples-table", samples),
        html.H2("Sites"),
        html.P("Click a bar in the filter, type or Ts/Tv plot to show only the sites of that bar."),
        dcc.Graph(id="plot-filter", figure=fig_filter),
        dcc.Graph(id="plot-type", figure=fig_type),
        dcc.Graph(id="plot-titv", figure=fig_titv),
        dcc.Graph(id="plot-qual", figure=fig_qual),
        html.Div(id="sites-note", children=f"All {len(sites)} sites."),
        grid("sites-table", sites[SITE_COLUMNS], height="600px"),
    ])


# ------------------------------------------------------------------ the app and its callbacks
app = Dash(__name__, suppress_callback_exceptions=True)
app.title = "Variant-call runs"
app.layout = html.Div([dcc.Location(id="url"), html.Div(id="page")],
                      style={"maxWidth": "1100px", "margin": "auto", "fontFamily": "sans-serif"})


@app.callback(Output("page", "children"), Input("url", "pathname"), Input("url", "search"))
def draw_page(pathname, search):
    """The address bar is the input: / is the runs page, /results?run=<id> a run's results."""
    if pathname == "/results":
        run_id = run_id_from(search)
        if run_id:
            return results_page(run_id)
    return runs_page()


def clicked_name(click):
    """The name of the bar that was clicked: label for a bar or pie, x for a histogram."""
    point = (click or {}).get("points", [{}])[0]
    return point.get("label", point.get("x"))


@app.callback(Output("sites-table", "rowData"),
              Output("sites-note", "children"),
              Input("plot-filter", "clickData"),
              Input("plot-type", "clickData"),
              Input("plot-titv", "clickData"),
              State("url", "search"))
def narrow_sites(click_filter, click_type, click_titv, search):
    """A click on a bar leaves in sites-table only that bar's sites."""
    sites = run_sites(run_id_from(search))
    plot = ctx.triggered_id
    clicks = {"plot-filter": click_filter, "plot-type": click_type, "plot-titv": click_titv}
    name = clicked_name(clicks.get(plot)) if plot in clicks else None
    if name is None:
        return sites[SITE_COLUMNS].to_dict("records"), f"All {len(sites)} sites."
    name = str(name)
    if plot == "plot-filter":
        keep = sites["filter"] == name
    elif plot == "plot-type":
        keep = sites["type"].str.lower() == name.lower()
    else:
        keep = sites["titv"].fillna("").str.lower() == name.lower()
    shown = sites[keep]
    return (shown[SITE_COLUMNS].to_dict("records"),
            f"{len(shown)} of {len(sites)} sites: {name}. Reload the page to show all sites.")


if __name__ == "__main__":
    app.run(port=PORT, debug=True)
