"""NFL playoff odds board: live make-playoffs, bye and conference champion odds.

Run locally:  streamlit run app.py
Live source:  Kalshi public market data (no API key needed).
"""
import math
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import streamlit as st

# ---------- Settings: change these for a new season ----------
MARKETS = {  # column: list of Kalshi event tickers
    "Playoff Berth": ["KXNFLPLAYOFF-27"],
    "Bye": ["KXNFL1SEED-AFC26", "KXNFL1SEED-NFC26"],
    "Conference Champion": ["KXNFLAFCCHAMP-27", "KXNFLNFCCHAMP-27"],
}
SPOTS = {"Playoffs": 7, "Bye": 1, "Conf champ": 1}  # winners per conference
REFRESH_SECONDS = 60
TIMEZONE = "America/Phoenix"
BASES = [b for b in (
    os.environ.get("KALSHI_BASE"),
    "https://external-api.kalshi.com/trade-api/v2",
    "https://api.elections.kalshi.com/trade-api/v2",
) if b]

TEAMS = {
    "AFC": {"BAL": "Ravens", "BUF": "Bills", "CIN": "Bengals", "CLE": "Browns",
            "DEN": "Broncos", "HOU": "Texans", "IND": "Colts", "JAC": "Jaguars",
            "KC": "Chiefs", "LAC": "Chargers", "LV": "Raiders", "MIA": "Dolphins",
            "NE": "Patriots", "NYJ": "Jets", "PIT": "Steelers", "TEN": "Titans"},
    "NFC": {"ARI": "Cardinals", "ATL": "Falcons", "CAR": "Panthers", "CHI": "Bears",
            "DAL": "Cowboys", "DET": "Lions", "GB": "Packers", "LAR": "Rams",
            "MIN": "Vikings", "NO": "Saints", "NYG": "Giants", "PHI": "Eagles",
            "SEA": "Seahawks", "SF": "49ers", "TB": "Buccaneers", "WAS": "Commanders"},
}

# Model snapshots, typed in by hand. These do NOT update on their own.
# FTN DVOA: Dec 21, before Monday night. PFN: Dec 21, 11:44 PM ET.
# Percentages: (Playoffs, Bye, Conf champ). PFN publishes no bye number.
FTN = {
    "BUF": (100, 63.6, 39.5), "DEN": (100, 35.2, 23.0), "JAC": (100, 1.0, 12.0),
    "KC": (99.6, 0.1, 11.5), "CIN": (98.1, 0, 10.8), "PIT": (90.9, 0, 1.9),
    "CLE": (61.2, 0, 0.8), "NE": (49.9, 0, 0.5),
    "SF": (100, 97.1, 52.5), "CAR": (100, 0, 5.4), "DET": (99.4, 1.4, 13.5),
    "CHI": (99.1, 1.6, 12.4), "MIN": (98.4, 0, 7.5), "NYG": (90.2, 0, 1.1),
    "SEA": (65.9, 0, 5.6), "LAR": (20.1, 0, 1.1), "GB": (17.2, 0, 0.6),
    "WAS": (9.8, 0, 0.3),
}
PFN = {
    "BUF": (100, None, 37.7), "DEN": (99.9, None, 19.6), "JAC": (100, None, 17.9),
    "KC": (96.4, None, 9.8), "CIN": (90.8, None, 6.5), "PIT": (84.3, None, 3.4),
    "NE": (81.6, None, 3.8), "CLE": (46.9, None, 1.4),
    "SF": (100, None, 49.9), "CAR": (100, None, 5.0), "DET": (99.2, None, 11.0),
    "CHI": (99.4, None, 12.9), "MIN": (99.2, None, 10.6), "NYG": (96.5, None, 2.8),
    "SEA": (72.8, None, 6.6), "LAR": (15.2, None, 0.6), "GB": (14.2, None, 0.5),
    "WAS": (3.5, None, 0.1),
}


# ---------- Data ----------
def num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def price(market):
    """Return (probability, settled) for one yes/no market."""
    result = market.get("result")
    if result in ("yes", "no"):
        return (1.0 if result == "yes" else 0.0), True
    bid, ask = num(market.get("yes_bid_dollars")), num(market.get("yes_ask_dollars"))
    last = num(market.get("last_price_dollars"))
    # Midpoint when the quote is tight; last trade when it is wide or missing.
    if bid is not None and ask is not None and 0 <= ask - bid <= 0.10 and ask > 0:
        return (bid + ask) / 2, False
    return (last if last else None), False


def fetch_event(event):
    error = None
    for base in BASES:
        try:
            r = requests.get(f"{base}/markets", timeout=10,
                             params={"event_ticker": event, "limit": 200})
            r.raise_for_status()
            markets = r.json().get("markets") or []
            if markets:
                return markets
            error = ValueError(f"{event} returned no markets")
        except (requests.RequestException, ValueError) as exc:
            error = exc
    raise RuntimeError(f"Could not load {event}: {error}")


@st.cache_data(ttl=REFRESH_SECONDS - 5, show_spinner="Loading live odds")
def load_live():
    """One row per team with raw prices, plus the time they were pulled."""
    conf_of = {t: c for c, teams in TEAMS.items() for t in teams}
    rows = {t: {"id": t, "Conf": c, "Team": TEAMS[c][t]} for t, c in conf_of.items()}
    for column, events in MARKETS.items():
        for event in events:
            for m in fetch_event(event):
                team = m["ticker"].rsplit("-", 1)[-1]
                team = {"JAX": "JAC", "LA": "LAR", "WSH": "WAS"}.get(team, team)
                if team in rows:
                    p, settled = price(m)
                    rows[team][column] = p
                    rows[team][column + " settled"] = settled
    df = pd.DataFrame(rows.values())
    for column in MARKETS:
        if column not in df:
            df[column] = None
        df[column] = pd.to_numeric(df[column])
        flag = column + " settled"
        df[flag] = df[flag].eq(True) if flag in df else False
    return df, datetime.now(ZoneInfo(TIMEZONE))


@st.cache_resource
def last_good():
    return {}


# ---------- Math ----------
def fair(probs, settled, target):
    """Shift unsettled prices in log-odds space so the group sums to target."""
    if probs.isna().any():
        return probs
    need = target - probs[settled].sum()
    live = probs[~settled].clip(0.001, 0.999)
    if live.empty or not 0 < need < len(live):
        return probs
    logit = live.map(lambda p: math.log(p / (1 - p)))
    lo, hi = -15.0, 15.0
    for _ in range(60):
        mid = (lo + hi) / 2
        total = logit.map(lambda x: 1 / (1 + math.exp(-(x + mid)))).sum()
        lo, hi = (mid, hi) if total < need else (lo, mid)
    out = probs.copy()
    out[live.index] = logit.map(lambda x: 1 / (1 + math.exp(-(x + lo))))
    return out


def add_fair(df):
    df = df.copy()
    for column in MARKETS:
        for conf in TEAMS:
            rows = df["Conf"] == conf
            df.loc[rows, column] = fair(df.loc[rows, column],
                                        df.loc[rows, column + " settled"], SPOTS[column])
    return df


def american(p):
    if p is None or pd.isna(p) or p <= 0 or p >= 1:
        return None
    return round(-100 * p / (1 - p)) if p >= 0.5 else round(100 * (1 - p) / p)


# ---------- Page ----------
st.set_page_config(page_title="NFL playoff odds board", page_icon="🏈", layout="wide")
st.title("NFL playoff odds board")

with st.sidebar:
    st.header("Filters")
    conferences = st.multiselect("Conference", list(TEAMS), default=list(TEAMS))
    names = sorted(n for c in conferences for n in TEAMS[c].values())
    picked = st.multiselect("Teams", names, placeholder="All teams")
    columns = st.multiselect("Markets", list(MARKETS), default=list(MARKETS))
    floor = st.slider("Minimum playoff chance", 0, 100, 1, format="%d%%",
                      help="At 1%, eliminated teams are hidden. Set to 0 to show all 32.")
    odds_format = st.radio("Show as", ["Percent", "American odds"], horizontal=True)
    remove_vig = st.toggle("Remove the vig", value=True,
                           help="Adjusts each conference to exactly 7 playoff teams, "
                                "1 bye and 1 champion.")
    if st.button("Refresh now", width="stretch"):
        load_live.clear()


def show_board(df):
    pct = odds_format == "Percent"
    for conf in conferences:
        part = df[df["Conf"] == conf].sort_values(
            ["Conf champ", "Playoffs"], ascending=False)
        st.subheader(conf)
        if part.empty:
            st.write("No teams match these filters.")
            continue
        table = part[["Team"]].copy()
        for c in columns:
            table[c] = part[c] * 100 if pct else part[c].map(american)
        table["Plays wild card"] = (part["Playoffs"] - part["Bye"]).clip(lower=0) * 100
        table["Conf champ if in"] = (
            part["Conf champ"] / part["Playoffs"].where(part["Playoffs"] >= 0.10)
        ).clip(upper=1) * 100
        fmt = "%.1f%%" if pct else "%+d"
        config = {c: st.column_config.NumberColumn(format=fmt) for c in columns}
        config["Plays wild card"] = st.column_config.NumberColumn(
            format="%.1f%%", help="Makes the playoffs without the bye, so plays in round 1.")
        config["Conf champ if in"] = st.column_config.NumberColumn(
            format="%.1f%%", help="Chance to win the conference, given a playoff berth. "
                                   "Blank under 10%, where prices are too coarse to divide.")
        if not pct:
            st.caption("A blank price means the team has clinched or been ruled out.")
        st.dataframe(table, hide_index=True, width="stretch",
                     height=36 * (len(table) + 1) + 2, column_config=config)


def show_models(df):
    column = st.selectbox("Market", list(MARKETS), index=2)
    i = list(MARKETS).index(column)
    table = df[["Conf", "Team"]].copy()
    table["Kalshi (live)"] = df[column] * 100
    table["FTN DVOA"] = pd.to_numeric(df["id"].map(lambda t: FTN.get(t, (None,) * 3)[i]))
    if column != "Bye":
        table["PFN"] = pd.to_numeric(df["id"].map(lambda t: PFN.get(t, (None,) * 3)[i]))
    models = [c for c in ("FTN DVOA", "PFN") if c in table]
    table["Models minus market"] = table[models].mean(axis=1) - table["Kalshi (live)"]
    table = table.sort_values("Models minus market", ascending=False)
    st.dataframe(
        table, hide_index=True, width="stretch", height=36 * (len(table) + 1) + 2,
        column_config={
            **{c: st.column_config.NumberColumn(format="%.1f%%")
               for c in ["Kalshi (live)", *models]},
            "Models minus market": st.column_config.NumberColumn(
                format="%+.1f", help="Percentage points. Positive: models like the team more.")})
    st.caption("Model numbers are fixed snapshots from Dec 21, 2026. FTN's was taken before "
               "Monday night's game. Gaps lose meaning once more games are played.")


@st.fragment(run_every=REFRESH_SECONDS)
def page():
    try:
        raw, pulled = load_live()
        last_good()["data"] = (raw, pulled)
    except RuntimeError as exc:
        if "data" not in last_good():
            st.error(f"Live odds are unavailable right now. {exc}")
            return
        raw, pulled = last_good()["data"]
        st.warning("Couldn't refresh. Showing the last odds that loaded.")

    df = add_fair(raw) if remove_vig else raw
    df = df[df["Conf"].isin(conferences)]
    if picked:
        df = df[df["Team"].isin(picked)]
    df = df[df["Playoffs"].fillna(0) >= floor / 100]

    st.caption(f"Kalshi market prices, pulled {pulled:%b %d, %I:%M:%S %p} Phoenix time. "
               f"Checks for new odds every {REFRESH_SECONDS} seconds.")
    board, models = st.tabs(["Live board", "Market vs. models"])
    with board:
        show_board(df)
        export = df[["Conf", "Team", *MARKETS]].rename(columns=str)
        st.download_button("Download CSV", export.to_csv(index=False),
                           "nfl_playoff_odds.csv", "text/csv")
    with models:
        show_models(df)


page()
