from zlib import error as DecompressionError
from zipfile import BadZipFile
from zoneinfo import available_timezones

import ijson
import pandas as pd
import plotly.express as px
import streamlit as st

from listening import (MAX_UPLOAD_MB, PRESETS, HistoryError, cumulative, date_bounds, day_timeline, duration,
                       localize, playing_at, ranking, read_history)

st.set_page_config(page_title="HIASIFY3000", layout="wide", page_icon="🎧")
DATE = "%d.%m.%Y"
PLAYBACK_FORMAT = "%d.%m.%Y %H:%M:%S %Z"
GOLD = "#FEF699"
st.html("""
<style>
.st-key-compare_artists [data-tag],
.st-key-compare_artists [data-tag] * {
    color: #0E1117 !important;
    -webkit-text-fill-color: #0E1117;
}
[data-testid="stMetric"] {
    background-color: #1B2029;
}
[data-testid="stMetricValue"] {
    font-size: clamp(1.1rem, 2vw, 1.8rem);
}
[data-testid="stCaptionContainer"] {
    color: #A3A8B4;
}
@media (max-width: 700px) {
    [data-testid="stMainBlockContainer"] {padding-inline: 0.8rem;}
    [data-testid="stMetric"] {padding: 0.65rem;}
    [data-testid="stTabs"] [role="tablist"] {gap: 0.85rem;}
}
</style>
""")
COLORS = [GOLD, "#39BDA4", "#879CFF", "#EF826E", "#BE8BE9", "#6BB5D8",
          "#D385A7", "#A3C964", "#E49355", "#838AA0", "#989898"]
SCALE = ["#202636", "#246C6A", "#41B595", "#F8D566"]
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def chart(fig, title, height=340, *, preserve_colors=False):
    for trace in fig.select_traces(selector={"type": "bar"}):
        horizontal = trace.orientation == "h"
        values = trace.x if horizontal else trace.y
        axis = fig.layout.xaxis if horizontal else fig.layout.yaxis
        fmt = duration if axis.title.text == "Hours" else lambda n: f"{n:,.0f}"
        labels = [fmt(v) if pd.notna(v) else "" for v in values]
        category = "%{y}" if horizontal else "%{x}"
        trace.update(marker_color=GOLD, text=labels, textposition="outside", cliponaxis=False,
                     textfont_color=GOLD, textfont_size=11,
                     hovertemplate=category + " · %{text}<extra></extra>")
        peak = max((v for v in values if pd.notna(v)), default=0)
        rotate = len(labels) > 7 or axis.title.text == "Hours"
        padding = 1.4 if horizontal or rotate else 1.16
        axis.update(range=[0, max(peak, 0.001) * padding])
        if horizontal:
            height = max(height, 100 + len(labels) * 29)
            short = [v if len(v) <= 28 else v[:27] + "…" for v in trace.y]
            fig.update_yaxes(type="category", automargin=True, tickfont_size=11,
                             tickvals=list(trace.y), ticktext=short)
        else:
            trace.update(textangle=-90 if rotate else 0)
    if not preserve_colors:
        for trace_type in ("scatter", "scattergl"):
            fig.update_traces(line_color=GOLD, marker_color=GOLD, selector={"type": trace_type})
    fig.update_layout(template="plotly_dark", title=title, height=height, margin=dict(l=12, r=16, b=20, t=55),
                      colorway=COLORS, legend_title_text="", paper_bgcolor="#1B2029",
                      plot_bgcolor="#1B2029", title_font_size=16, font_color="#F3F4F6")
    st.plotly_chart(fig, width="stretch", theme=None,
                    config={"displaylogo": False, "scrollZoom": False})


def table(data):
    # Keep numeric durations sortable and bound the cost of styling large libraries.
    if len(data) > 10000:
        field = data.columns[0]
        page = st.number_input(f"{field} table page", 1, (len(data) + 9999) // 10000, 1)
        data = data.iloc[(page - 1) * 10000:page * 10000]
    if "Hours" in data:
        data = data.style.format({"Hours": duration})
    st.dataframe(data, hide_index=True, width="stretch",
                 column_config={"Hours": "Listening time"})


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
                         "date": days.strftime(DATE)})
    matrix = grid.pivot(index="day", columns="week", values="value")
    matrix.index = DAYS
    fig = px.imshow(matrix, aspect="auto", color_continuous_scale=SCALE, zmin=0)
    fig.update_traces(customdata=grid.pivot(index="day", columns="week", values="date").values,
                      hovertemplate="%{customdata} · %{z:.2f} " + metric.lower() + "<extra></extra>",
                      xgap=2, ygap=2, hoverongaps=False)
    fig.update_xaxes(tickformat="%b", dtick="M1", title=None)
    chart(fig, "Daily listening", 240)


def listening_trend(data, period="Month"):
    if period == "Year":
        periods = pd.RangeIndex(start.year, (stop - pd.Timedelta(days=1)).year + 1)
    else:
        periods = pd.date_range(start.replace(day=1), stop, freq="MS", inclusive="left")
    totals = data.groupby(period)[metric].sum().reindex(periods, fill_value=0)
    fig = px.area(x=periods, y=totals, markers=True, labels={"x": "", "y": metric})
    if period == "Year":
        fig.update_xaxes(dtick=1, tickformat="d")
    else:
        fig.update_xaxes(type="date", tickformat=DATE, hoverformat=DATE)
    if metric == "Hours":
        label = "%{x}" if period == "Year" else "%{x|%d.%m.%Y}"
        fig.update_traces(customdata=totals.map(duration).to_numpy(),
                          hovertemplate=label + " · %{customdata}<extra></extra>")
    chart(fig, f"{metric} by {period.lower()}")


def top(data, field, title=None):
    rows = ranking(data, field, metric).head(top_n).iloc[::-1]
    chart(px.bar(rows, y=field, x=metric, orientation="h"), title or f"Top {top_n} {field.lower()}s")


def overview(data):
    cards({"Listening time": duration(data.Hours.sum()), "Plays": f"{len(data):,}",
           "Tracks": f"{data.Track.nunique():,}", "Artists": f"{data.Artist.nunique():,}",
           "Active days": f"{data.Day.nunique():,}"})
    daily = data.groupby("Day").Hours.sum()
    gap = daily.index.to_series().diff().dt.days.fillna(0).max()
    favorite = ranking(data, "Artist", metric).iloc[0]
    share = favorite[metric] / data[metric].sum()
    silence, average, busiest, artist = st.columns(4)
    silence.metric("Longest silence", f"{max(0, int(gap) - 1)} days", border=True)
    average.metric("Daily average", duration(daily.sum() / (stop - start).days), border=True)
    busiest.metric("Busiest day", daily.idxmax().strftime(DATE), duration(daily.max()),
                   delta_color="off", delta_arrow="off", border=True)
    artist.metric("Favorite artist", favorite.Artist, f"{share:.1%} of {metric.lower()}",
                  delta_color="off", delta_arrow="off", border=True)
    period = st.radio("Group by", ["Month", "Year"], horizontal=True, key="overview_period")
    listening_trend(data, period)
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
    leaders = [("Artist", "Top Artist"), ("Track", "Top Song"), ("Album", "Top Album")]
    for col, (field, label) in zip(st.columns(3), leaders):
        counts = current.groupby(field).size()
        winner = counts.idxmax()
        col.metric(label, winner, f"{counts[winner] / len(current):.1%} of plays",
                   delta_color="off", delta_arrow="off", border=True)

    for col, field in zip(st.columns(4), ["Hours", "Plays", "Track", "Artist"]):
        def total(frame):
            return frame[field].sum() if field in ("Hours", "Plays") else frame[field].nunique()
        value = total(current)
        delta = None
        if not previous.empty:
            diff = value - total(previous)
            delta = (("-" if diff < 0 else "+") + duration(diff)
                     if field == "Hours" else f"{diff:+,}")
        label = {"Hours": "Listening time", "Track": "Tracks", "Artist": "Artists"}.get(field, field)
        col.metric(label, duration(value) if field == "Hours" else f"{value:,}", delta, border=True)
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
    totals = cumulative(data)
    measure = st.selectbox("Cumulative listening history", totals.columns)
    fig = px.line(totals, x=totals.index, y=measure, line_shape="hv",
                  markers=len(totals) < 60, labels={"Day": ""})
    fig.update_xaxes(type="date", tickformat=DATE, hoverformat=DATE)
    if measure == "Hours":
        fig.update_traces(customdata=totals.Hours.map(duration).to_numpy(),
                          hovertemplate="%{x|%d.%m.%Y} · %{customdata}<extra></extra>")
    chart(fig, f"Cumulative {measure.lower()}")
    st.caption("Running totals start at zero for the selected range. Each track and artist counts once in its unique total.")

    artists = ranking(data, "Artist", metric).Artist.tolist()
    chosen = st.multiselect("Compare artists", artists, default=artists[:5], key="compare_artists")
    yearly = data.groupby(["Year", "Artist"], as_index=False)[metric].sum()
    years = pd.RangeIndex(data.Year.min(), data.Year.max() + 1, name="Year")
    if chosen:
        timeline = yearly[yearly.Artist.isin(chosen)].pivot(index="Year", columns="Artist", values=metric)
        timeline = timeline.reindex(years).fillna(0)
        history = px.line(timeline, markers=True, labels={"value": metric})
        history.update_xaxes(dtick=1, tickformat="d")
        chart(history, "Artist history", preserve_colors=True)
    diversity = yearly.groupby("Year").size().reindex(years, fill_value=0)
    distinct = px.line(x=years, y=diversity, markers=True, labels={"x": "Year", "y": "Artists"})
    distinct.update_xaxes(dtick=1, tickformat="d")
    chart(distinct, "Distinct artists per year")
    loyalty = data.groupby("Artist").Year.nunique().nlargest(top_n).sort_values()
    chart(px.bar(x=loyalty, y=loyalty.index, orientation="h", labels={"x": "Years", "y": ""}),
          "Artists heard in the most years")


def playback_lookup(data, zone):
    st.subheader("What was playing?")
    st.caption(f"Search the full upload in {zone}, including short plays. "
               "Start times are estimated from playback duration. Pauses can affect the result.")
    earliest = (data.End - pd.to_timedelta(data.ms_played, unit="ms")).min().tz_convert(zone)
    latest = max(earliest, (data.End.max() - pd.Timedelta(seconds=1)).tz_convert(zone))
    left, middle, right = st.columns([2, 2, 1])
    date = left.date_input("Playback date", latest.date(), format="DD.MM.YYYY",
                           min_value=earliest.date(),
                           max_value=data.End.max().tz_convert(zone).date())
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
    timeline = day_timeline(data, instant)
    matches = playing_at(timeline, instant)
    times = pd.DataFrame({
        field: timeline[field].dt.tz_convert(zone).dt.strftime(PLAYBACK_FORMAT)
        for field in ("Start", "End")
    })
    if matches.empty:
        st.info("No song found at this time in the uploaded history.")
    for index, row in matches.iterrows():
        st.text(row.Track)
        st.caption(f"{row.Release} · {times.at[index, 'Start']} – {times.at[index, 'End']}")

    st.subheader("Listening timeline")
    st.caption(f"{date:%d.%m.%Y} · {zone} · Selected time {instant:%H:%M:%S %Z}. "
               "Tracks crossing midnight appear on both days.")
    if timeline.empty:
        st.caption("No playback recorded on this day.")
        return
    times["Artist"] = timeline.Artist
    times["Track"] = timeline.Title
    times["Duration"] = timeline.Hours.map(duration)
    highlight = "background-color: #FEF699; color: #0E1117"
    styled = times.style.apply(lambda col: [highlight if i in matches.index else "" for i in col.index])
    st.dataframe(styled, hide_index=True, width="stretch", height=min(420, 40 + 36 * len(times)),
                 key=f"timeline_{date}_{zone}",
                 column_config={field: st.column_config.TextColumn(width=205)
                                for field in ("Start", "End")})


def explorer(data):
    field = st.radio("Explore", ["Artist", "Album", "Track"], horizontal=True)
    choice = st.selectbox(field, ranking(data, field, metric)[field])
    subset = data[data[field] == choice]
    cards({"Plays": len(subset), "Listening time": duration(subset.Hours.sum()),
           "Tracks": subset.Track.nunique(), "First in range": subset.Day.min().strftime(DATE)})
    listening_trend(subset)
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


def reset_filters():
    for key in ("zone", "period", "custom_dates", "threshold", "metric", "top_n"):
        st.session_state.pop(key, None)


def forget_history():
    st.session_state.pop("history", None)
    st.session_state.pop("compare_artists", None)
    st.session_state.pop("section", None)
    reset_filters()


def clear_upload():
    forget_history()
    # A fresh uploader releases the previous widget without changing other sessions.
    st.session_state.upload_version += 1


st.session_state.setdefault("upload_version", 0)
upload = st.file_uploader(
    "Upload your Spotify Extended Streaming History ZIP", type="zip",
    key=f"upload_{st.session_state.upload_version}", on_change=forget_history,
    max_upload_size=MAX_UPLOAD_MB,
    help="Request Extended Streaming History from Spotify Account → Privacy. "
         "Limits: 50 MiB ZIP, 512 MiB expanded, 32 MiB per audio file, 500,000 events.",
)
st.caption(
    "🔒 Your Spotify data is processed temporarily on the hosting server "
    "to generate your personal statistics. HIASIFY3000 does not permanently "
    "store your uploaded files or require access to your Spotify account."
)
if upload is None:
    st.stop()
st.button("Clear uploaded data", on_click=clear_upload, key="clear_upload")
if "history" not in st.session_state:
    try:
        with st.spinner("Checking ZIP and reading listening history…"):
            st.session_state.history = read_history(upload)
    except HistoryError as exc:
        st.error(str(exc))
        st.stop()
    except (BadZipFile, ijson.JSONError, ValueError, TypeError, NotImplementedError,
            OverflowError, EOFError, OSError, DecompressionError):
        st.error("Could not read the archive. Upload an intact, unencrypted Spotify "
                 "Extended Streaming History ZIP with valid audio JSON files.")
        st.stop()
raw = st.session_state.history


with st.sidebar:
    st.header("Listening filters")
    zone = st.selectbox("Time zone", ["Europe/Berlin", "UTC"] +
                        sorted(available_timezones() - {"Europe/Berlin", "UTC"}), key="zone")
    raw = localize(raw, zone)
    bounds = (raw.Day.min().date(), raw.Day.max().date())
    preset = st.selectbox("Date range", PRESETS, key="period")
    if preset == "Custom range":
        dates = st.date_input("Custom dates", bounds, min_value=bounds[0], max_value=bounds[1],
                              format="DD.MM.YYYY", key="custom_dates")
    else:
        dates = date_bounds(preset, pd.Timestamp.now(tz=zone).date(), bounds)
        st.caption(f"{dates[0]:%d.%m.%Y} – {dates[1]:%d.%m.%Y}")
    seconds = st.number_input("Count plays longer than (seconds)", min_value=0, value=60, key="threshold")
    metric = st.radio("Rank and chart by", ["Plays", "Hours"], key="metric")
    top_n = st.selectbox("Ranking charts", [10, 30, 50], format_func=lambda n: f"Top {n}", key="top_n")
    st.button("Reset filters", on_click=reset_filters, width="stretch")
    st.caption("Dates use playback end times. All tabs follow the date range. "
               "Explorer’s time lookup searches the full upload.")
qualifying = raw.ms_played > seconds * 1000
qualified_count = int(qualifying.sum())
with st.expander("Dataset information"):
    first, last = raw.End.min().tz_convert(zone), raw.End.max().tz_convert(zone)
    first_day, last_day = map(pd.Timestamp, bounds)
    years = last_day.year - first_day.year
    if first_day + pd.DateOffset(years=years) > last_day:
        years -= 1
    days = (last_day - (first_day + pd.DateOffset(years=years))).days
    st.caption("Full upload after removing duplicates. The duration threshold applies to qualifying streams.")
    span = f"{days} day" if days == 1 else f"{days} days"
    if years:
        span = f"{years}y {span}"
    details = {
        "First recorded listen": first.strftime("%d.%m.%Y %H:%M:%S %Z"),
        "Last recorded listen": last.strftime("%d.%m.%Y %H:%M:%S %Z"),
        "History duration": span,
        "Imported music events": f"{len(raw):,}",
        "Qualifying streams": f"{qualified_count:,}",
        "Excluded short plays": f"{len(raw) - qualified_count:,}",
        "Imported JSON files": str(raw.attrs["files"]),
        "Time zone": zone,
    }
    for column, items in zip(st.columns(2), [list(details.items())[:4], list(details.items())[4:]]):
        for label, value in items:
            column.markdown(f"**{label}** · {value}")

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
            selected = raw.loc[in_range & qualifying]
            if selected.empty:
                st.info("No matching listens. Adjust the sidebar filters.")
            else:
                page(selected)
