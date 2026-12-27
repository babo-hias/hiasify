from io import BytesIO
from zipfile import BadZipFile
from zoneinfo import available_timezones

import pandas as pd
import plotly.express as px
import streamlit as st

from listening import localize, playing_at, qualify, ranking, read_history

st.set_page_config(page_title="HIASIFY3000", layout="wide")
GOLD = "#fef699"
COLORS = [GOLD, "#39BDA4", "#879CFF", "#EF826E", "#BE8BE9", "#6BB5D8",
          "#D385A7", "#A3C964", "#E49355", "#838AA0", "#989898"]
SCALE = ["#202636", "#246C6A", "#41B595", "#F8D566"]
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


@st.cache_data(show_spinner="Reading listening history…", scope="session", max_entries=1, ttl=1800)
def load(payload):
    return read_history(BytesIO(payload))


def chart(fig, title, height=340, *, preserve_colors=False):
    for trace_type in ("bar", "histogram"):
        fig.update_traces(marker_color=GOLD, selector={"type": trace_type})
    if not preserve_colors:
        for trace_type in ("scatter", "scattergl"):
            fig.update_traces(line_color=GOLD, marker_color=GOLD, selector={"type": trace_type})
    fig.update_layout(template="plotly_dark", title=title, height=height, margin=dict(l=12, r=16, b=20, t=55),
                      colorway=COLORS, legend_title_text="")
    st.plotly_chart(fig, width="stretch", theme=None,
                    config={"displaylogo": False, "scrollZoom": False})


def table(data):
    st.dataframe(data, hide_index=True, width="stretch",
                 column_config={"Hours": st.column_config.NumberColumn(format="%.2f")})


def cards(items):
    for col, (label, value) in zip(st.columns(len(items)), items.items()):
        col.metric(label, value, border=True)


def heat(matrix, title, unit, height=330):
    fig = px.imshow(matrix, aspect="auto", color_continuous_scale=SCALE,
                    labels={"color": unit}, zmin=0)
    fig.update_traces(xgap=2, ygap=2)
    chart(fig, title, height)


def calendar(data):
    year = st.selectbox("Calendar year", sorted(data.Year.unique(), reverse=True))
    days = pd.date_range(f"{year}-01-01", f"{year}-12-31")
    values = data.groupby("Day")[metric].sum().reindex(days, fill_value=0)
    values = values.where((days >= start) & (days < stop))
    week = days - pd.to_timedelta(days.day_of_week, unit="D")
    grid = pd.DataFrame({"week": week, "day": days.day_of_week, "value": values,
                         "date": days.strftime("%d %b %Y")})
    matrix = grid.pivot(index="day", columns="week", values="value")
    matrix.index = DAYS
    fig = px.imshow(matrix, aspect="auto", color_continuous_scale=SCALE, zmin=0)
    fig.update_traces(customdata=grid.pivot(index="day", columns="week", values="date").values,
                      hovertemplate="%{customdata} · %{z:.2f} " + metric.lower() + "<extra></extra>",
                      xgap=2, ygap=2, hoverongaps=False)
    fig.update_xaxes(tickformat="%b", dtick="M1", title=None)
    chart(fig, "Daily listening", 240)


def monthly(data):
    months = pd.date_range(start.replace(day=1), stop, freq="MS", inclusive="left")
    totals = data.groupby("Month")[metric].sum().reindex(months, fill_value=0)
    chart(px.area(x=months, y=totals, markers=True, labels={"x": "", "y": metric}),
          f"{metric} by month")


def top(data, field, title=None):
    rows = ranking(data, field, metric).head(10).iloc[::-1]
    chart(px.bar(rows, y=field, x=metric, orientation="h"), title or f"Top {field.lower()}s")


def overview(data):
    cards({"Hours": f"{data.Hours.sum():,.1f}", "Plays": f"{len(data):,}",
           "Tracks": f"{data.Track.nunique():,}", "Artists": f"{data.Artist.nunique():,}",
           "Active days": f"{data.Day.nunique():,}"})
    daily = data.groupby("Day").Hours.sum()
    gap = daily.index.to_series().diff().dt.days.fillna(0).max()
    favorite = ranking(data, "Artist", metric).iloc[0]
    share = favorite[metric] / data[metric].sum()
    silence, average, busiest, artist = st.columns(4)
    silence.metric("Longest silence", f"{max(0, int(gap) - 1)} days", border=True)
    average.metric("Daily average", f"{daily.sum() * 60 / (stop - start).days:.1f} min", border=True)
    busiest.metric("Busiest day", str(daily.idxmax().date()), f"{daily.max():.2f} hours",
                   delta_color="off", delta_arrow="off", border=True)
    artist.metric("Favorite artist", favorite.Artist, f"{share:.1%} of {metric.lower()}",
                  delta_color="off", delta_arrow="off", border=True)
    monthly(data)
    calendar(data)


def all_time(data):
    search = st.text_input("Search tracks, artists and albums").strip()
    matched = False
    for field in ("Track", "Artist", "Album"):
        rows = data[data[field].str.contains(search, case=False, regex=False)] if search else data
        if not rows.empty:
            matched = True
            top(rows, field)
            table(ranking(rows, field, metric))
    if not matched:
        st.info("No matches.")


def wrapped(data):
    year = st.selectbox("Listening year", sorted(data.Year.unique(), reverse=True))
    current = data[data.Year == year]
    previous = data[data.Year == year - 1]
    st.caption("Changes compare available records within the date filter to the previous year. "
               "Partial years may cover different periods.")
    for col, field in zip(st.columns(4), ["Hours", "Plays", "Track", "Artist"]):
        def total(frame):
            return frame[field].sum() if field in ("Hours", "Plays") else frame[field].nunique()
        value = total(current)
        delta = f"{value - total(previous):+,.1f}" if not previous.empty else None
        col.metric(field if field.endswith("s") else field + "s", f"{value:,.1f}", delta)
    monthly_year = current.groupby(current.Day.dt.month)[metric].sum().reindex(range(1, 13))
    chart(px.bar(x=monthly_year.index, y=monthly_year, labels={"x": "Month", "y": metric}),
          str(year))
    for field in ("Track", "Artist", "Album"):
        top(current, field)
        table(ranking(current, field, metric))


def habits(data):
    weekday = data.Day.dt.day_of_week
    grid = data.pivot_table(index=weekday, columns="Hour", values=metric, aggfunc="sum")
    grid = grid.reindex(index=range(7), columns=range(24)).fillna(0)
    grid.index = DAYS
    heat(grid, "Listening throughout the week", metric)
    for col, series, label in zip(st.columns(2), [grid.sum(axis=1), grid.sum()],
                                  ["Weekday", "Hour"]):
        with col:
            chart(px.bar(x=series.index, y=series, labels={"x": label, "y": metric}),
                  f"{metric} by {label.lower()}")


def evolution(data):
    artists = ranking(data, "Artist", metric).Artist.tolist()
    chosen = st.multiselect("Compare artists", artists, default=artists[:5])
    yearly = data.groupby(["Year", "Artist"], as_index=False)[metric].sum()
    years = pd.RangeIndex(data.Year.min(), data.Year.max() + 1, name="Year")
    if chosen:
        timeline = yearly[yearly.Artist.isin(chosen)].pivot(index="Year", columns="Artist", values=metric)
        timeline = timeline.reindex(years).fillna(0)
        history = px.line(timeline, markers=True, labels={"value": metric})
        history.update_xaxes(dtick=1, tickformat="d")
        chart(history, "Artist history", preserve_colors=True)
    yearly["Rank"] = yearly.groupby("Year")[metric].rank(ascending=False, method="first")
    leaders = yearly[yearly.Rank <= 10]
    # Leave gaps when a previous leader drops out of the top ten.
    leaders = leaders.set_index(["Year", "Artist"]).reindex(pd.MultiIndex.from_product(
        [sorted(yearly.Year.unique()), leaders.Artist.unique()], names=["Year", "Artist"]
    )).reset_index()
    fig = px.line(leaders, x="Year", y="Rank", color="Artist", markers=True, hover_data=[metric])
    fig.update_yaxes(autorange="reversed", dtick=1)
    fig.update_xaxes(dtick=1)
    chart(fig, "Yearly top 10 · ties ordered alphabetically", 480, preserve_colors=True)
    diversity = yearly.groupby("Year").size().reindex(years, fill_value=0)
    distinct = px.line(x=years, y=diversity, markers=True, labels={"x": "Year", "y": "Artists"})
    distinct.update_xaxes(dtick=1, tickformat="d")
    chart(distinct, "Distinct artists per year")
    loyalty = data.groupby("Artist").Year.nunique().nlargest(10).sort_values()
    chart(px.bar(x=loyalty, y=loyalty.index, orientation="h", labels={"x": "Years", "y": ""}),
          "Artists heard in the most years")


def playback_lookup(data, zone):
    st.subheader("What was playing?")
    st.caption(f"Search the full upload in {zone}, including short plays. "
               "Start times are estimated from playback duration. Pauses can affect the result.")
    latest = (data.End.max() - pd.Timedelta(seconds=1)).tz_convert(zone)
    left, middle, right = st.columns([2, 2, 1])
    date = left.date_input("Playback date", latest.date())
    clock = middle.time_input("Time (HH:MM)", latest.time().replace(second=0, microsecond=0), step=60)
    second = right.number_input("Seconds", 0, 59, latest.second)
    if date is None or clock is None:
        return
    local = pd.Timestamp.combine(date, clock.replace(second=second))
    instant = local.tz_localize(zone, ambiguous=True, nonexistent="NaT")
    if pd.isna(instant):
        st.warning("The clock skipped this time. Choose another time.")
        return
    later = local.tz_localize(zone, ambiguous=False)
    if instant != later:
        instant = st.selectbox("This time occurred twice. Choose the UTC offset.",
                               sorted([instant, later]), format_func=lambda t: t.strftime("%Z (%z)"))
    matches = playing_at(data, instant)
    if matches.empty:
        st.info("No song found at this time in the uploaded history.")
    for row in matches.itertuples():
        st.text(row.Track)
        begin = row.Start.tz_convert(zone)
        end = row.End.tz_convert(zone)
        st.caption(f"{row.Release} · {begin:%Y-%m-%d %H:%M:%S %Z} – {end:%Y-%m-%d %H:%M:%S %Z}")


def explorer(data):
    field = st.radio("Explore", ["Artist", "Album", "Track"], horizontal=True)
    choice = st.selectbox(field, ranking(data, field, metric)[field])
    subset = data[data[field] == choice]
    cards({"Plays": len(subset), "Hours": round(subset.Hours.sum(), 2),
           "Tracks": subset.Track.nunique(), "First in range": str(subset.Day.min().date())})
    monthly(subset)
    calendar(subset)
    ranks = data.groupby(["Year", field], as_index=False)[metric].sum()
    ranks["Rank"] = ranks.groupby("Year")[metric].rank(ascending=False, method="min")
    fig = px.line(ranks[ranks[field] == choice], x="Year", y="Rank", markers=True)
    fig.update_yaxes(autorange="reversed")
    fig.update_xaxes(dtick=1)
    chart(fig, f"Annual {field.lower()} rank")
    if field != "Track":
        top(subset, "Track")
        st.subheader("All tracks")
        table(ranking(subset, "Track", metric))
        winners = subset.groupby(["Year", "Track"], as_index=False)[metric].sum()
        st.subheader("Top track each year")
        table(winners.loc[winners.groupby("Year")[metric].idxmax()])
    if field == "Artist":
        chart(px.treemap(ranking(subset, "Album", metric), path=["Album"], values=metric),
              "Album distribution")


PAGES = {"Overview": overview, "All-Time": all_time, "Wrapped": wrapped,
         "Habits": habits, "Evolution": evolution, "Explorer": explorer}

with st.container(horizontal=True, horizontal_alignment="center"):
    st.image("title_gold.png", width="content", output_format="PNG")
upload = st.file_uploader("Upload your Spotify Extended Streaming History ZIP", type="zip",
                          help="Request Extended Streaming History from Spotify Account → Privacy.")
st.caption(
    "🔒 Your Spotify data is processed temporarily on the hosting server "
    "to generate your personal statistics. HIASIFY3000 does not permanently "
    "store your uploaded files or require access to your Spotify account."
)
if upload is None:
    st.stop()
try:
    raw = load(upload.getvalue())
except (BadZipFile, ValueError, TypeError, RuntimeError, OSError):
    st.error("Could not read the music history. Check that the ZIP contains valid "
             "Streaming_History_Audio*.json files from Spotify Extended Streaming History.")
    st.stop()

with st.sidebar:
    st.header("Listening filters")
    zone = st.selectbox("Time zone", ["Europe/Berlin", "UTC"] +
                        sorted(available_timezones() - {"Europe/Berlin", "UTC"}))
    raw = localize(raw, zone)
    bounds = (raw.Day.min().date(), raw.Day.max().date())
    dates = st.date_input("Date range", bounds, min_value=bounds[0], max_value=bounds[1])
    seconds = st.number_input("Count plays longer than (seconds)", min_value=0, value=60)
    metric = st.radio("Rank and chart by", ["Plays", "Hours"])
    st.caption("Dates use playback end times. All tabs follow the date range. "
               "Explorer’s time lookup searches the full upload.")
if len(dates) != 2:
    st.info("Select an end date.")
    st.stop()
start = pd.Timestamp(dates[0])
stop = pd.Timestamp(dates[1]) + pd.Timedelta(days=1)
in_range = raw.Day.between(start, stop, inclusive="left")
for tab, page in zip(st.tabs(list(PAGES), on_change="rerun", key="section"), PAGES.values()):
    if tab.open:
        with tab:
            if page is explorer:
                playback_lookup(raw, zone)
                st.divider()
                st.subheader("Explore filtered history")
            frame = qualify(raw, seconds)
            selected = frame.loc[in_range.reindex(frame.index)]
            if selected.empty:
                st.info("No matching listens. Adjust the sidebar filters.")
            else:
                page(selected)
