"""Spotify Extended Streaming History import and listening metrics."""
import json
from pathlib import PurePosixPath
from zipfile import ZipFile

import pandas as pd

META = {
    "master_metadata_track_name": "Title",
    "master_metadata_album_artist_name": "Artist",
    "master_metadata_album_album_name": "Release",
}


def read_history(source):
    parts = []
    with ZipFile(source) as archive:
        for path in archive.namelist():
            name = PurePosixPath(path).name
            if not name.startswith("Streaming_History_Audio") or not name.endswith(".json"):
                continue
            with archive.open(path) as stream:
                part = pd.DataFrame(json.load(stream))
            if part.empty:
                continue
            if not {"ts", "ms_played", *META}.issubset(part):
                raise ValueError(f"Missing listening history fields in {name}")
            parts.append(part.filter(items=["ts", "ms_played", *META]))
    if not parts:
        raise ValueError("No Streaming_History_Audio*.json records found.")
    data = pd.concat(parts, ignore_index=True).rename(columns=META)
    data["End"] = pd.to_datetime(data.pop("ts"), utc=True, format="ISO8601", errors="coerce")
    data["ms_played"] = pd.to_numeric(data.ms_played, errors="coerce")
    data = data.loc[data.End.notna() & data.ms_played.ge(0)
                    & data.Title.fillna("").ne("")].copy()
    if data.empty:
        raise ValueError("No valid music tracks found.")
    data[["Artist", "Release"]] = data[["Artist", "Release"]].replace("", None).fillna("Unknown")
    data["Track"] = data.Artist + " — " + data.Title
    data["Album"] = data.Artist + " — " + data.Release
    data["Hours"] = data.ms_played / 3_600_000
    data["Plays"] = 1
    return data.drop_duplicates(["End", "Track", "Album"]).sort_values("End", ignore_index=True)


def localize(data, zone):
    data = data.copy()
    local = data.End.dt.tz_convert(zone).dt.tz_localize(None)
    data["Day"] = local.dt.normalize()
    data["Year"] = local.dt.year
    data["Month"] = local.dt.to_period("M").dt.to_timestamp()
    data["Hour"] = local.dt.hour
    return data


def qualify(data, seconds):
    return data[data.ms_played > seconds * 1000].copy()


def ranking(data, field, metric):
    return (data.groupby(field, as_index=False)[["Plays", "Hours"]].sum()
            .sort_values(metric, ascending=False, kind="stable", ignore_index=True))


def playing_at(data, instant):
    """Match estimated half-open playback intervals, including overlapping streams."""
    starts = data.End - pd.to_timedelta(data.ms_played, unit="ms")
    matches = data.loc[(starts <= instant) & (instant < data.End)].copy()
    matches["Start"] = starts.loc[matches.index]
    return matches
