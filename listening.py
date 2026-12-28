"""Spotify Extended Streaming History import and listening metrics."""
from pathlib import PurePosixPath
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

import ijson

import pandas as pd

META = {
    "master_metadata_track_name": "Title",
    "master_metadata_album_artist_name": "Artist",
    "master_metadata_album_album_name": "Release",
}


MIB = 1024 * 1024
MAX_UPLOAD_MB = 50
MAX_EXPANDED = 512 * MIB
MAX_MEMBER = 32 * MIB
MAX_ENTRIES = 256
MAX_EVENTS = 500_000
MAX_TEXT = 48 * MIB
FIELDS = ("ts", "ms_played", *META)


class HistoryError(ValueError):
    """Validation errors safe to display without exposing uploaded data."""


def audio_files(archive):
    entries = archive.infolist()
    if len(entries) > MAX_ENTRIES:
        raise HistoryError(f"Too many ZIP entries. Limit: {MAX_ENTRIES}.")
    if sum(info.file_size for info in entries) > MAX_EXPANDED:
        raise HistoryError(f"ZIP expands beyond the {MAX_EXPANDED // MIB} MiB limit.")
    files = []
    seen = set()
    for info in entries:
        path = PurePosixPath(info.filename.replace("\\", "/"))
        if path.is_absolute() or ".." in path.parts or info.flag_bits & 1:
            raise HistoryError("Unsafe paths and encrypted ZIP entries are unsupported.")
        if info.is_dir() or not path.name.startswith("Streaming_History_Audio") or path.suffix != ".json":
            continue
        if path in seen or info.compress_type not in (ZIP_DEFLATED, ZIP_STORED):
            raise HistoryError("Duplicate or unsupported audio entry. Use the original Spotify ZIP.")
        if info.file_size > MAX_MEMBER:
            raise HistoryError(f"An audio JSON file exceeds {MAX_MEMBER // MIB} MiB.")
        seen.add(path)
        files.append(info)
    if not files:
        raise HistoryError("No Streaming_History_Audio*.json files found. Use Extended Streaming History.")
    return files


def records(stream):
    """Read Spotify's flat array, retaining only the five fields used by the app."""
    tokens = ijson.basic_parse(stream, use_float=True)
    if next(tokens, None) != ("start_array", None):
        raise HistoryError("Expected a JSON array of Spotify events.")
    for event, _ in tokens:
        if event == "end_array":
            if next(tokens, None) is not None:
                raise HistoryError("Unexpected content after Spotify events.")
            return
        if event != "start_map":
            raise HistoryError("Expected a Spotify event object.")
        row = {}
        for event, key in tokens:
            if event == "end_map":
                break
            kind, value = next(tokens, (None, None))
            if event != "map_key" or kind not in ("string", "number", "boolean", "null"):
                raise HistoryError("Unsupported Spotify event structure.")
            if key in FIELDS:
                if key in row:
                    raise HistoryError("Duplicate field in a Spotify event.")
                row[key] = value
        if len(row) != len(FIELDS):
            raise HistoryError("Missing required Spotify listening history fields.")
        yield tuple(row[k] for k in FIELDS)
    raise HistoryError("Incomplete Spotify JSON file.")


def read_history(source):
    source.seek(0, 2)
    if source.tell() > MAX_UPLOAD_MB * MIB:
        raise HistoryError(f"Upload exceeds {MAX_UPLOAD_MB} MiB.")
    source.seek(0)
    parts, batch = [], []
    count = text_size = imported = 0
    with ZipFile(source) as archive:
        for info in audio_files(archive):
            before = count
            with archive.open(info) as stream:
                for row in records(stream):
                    count += 1
                    if count > MAX_EVENTS:
                        raise HistoryError(f"History exceeds {MAX_EVENTS:,} events.")
                    ts, ms, title, artist, album = row
                    if (not isinstance(ts, str) or len(ts) > 64 or type(ms) is not int
                            or not 0 <= ms <= 86_400_000
                            or any(v is not None and (not isinstance(v, str) or len(v) > 1024)
                                   for v in (title, artist, album))):
                        raise HistoryError("Invalid timestamp, duration or music metadata.")
                    if not title:
                        continue
                    text_size += sum(len(v.encode("utf-8")) for v in row[2:] if v)
                    if text_size > MAX_TEXT:
                        raise HistoryError("Music metadata exceeds the import memory budget.")
                    batch.append(row)
                    if len(batch) == 5000:
                        parts.append(pd.DataFrame.from_records(batch, columns=FIELDS))
                        batch.clear()
            imported += count > before
    if batch:
        parts.append(pd.DataFrame.from_records(batch, columns=FIELDS))
    if not parts:
        raise HistoryError("No music tracks found in this export.")
    data = pd.concat(parts, ignore_index=True).rename(columns=META)
    parts.clear()
    data["End"] = pd.to_datetime(data.pop("ts"), utc=True, format="ISO8601", errors="coerce")
    if not data.End.dt.year.between(2006, pd.Timestamp.now().year + 1).all():
        raise HistoryError("Invalid or out-of-range Spotify playback dates.")
    data[["Artist", "Release"]] = data[["Artist", "Release"]].replace("", None).fillna("Unknown")
    data = data.drop_duplicates(["End", "Artist", "Title", "Release"]).sort_values("End", ignore_index=True)
    data["Track"] = data.Artist + " — " + data.Title
    data["Album"] = data.Artist + " — " + data.Release
    data["ms_played"] = data.ms_played.astype("int32")
    data["Hours"] = data.ms_played / 3_600_000
    data["Plays"] = 1
    data.attrs["files"] = imported
    return data


def localize(data, zone):
    data = data.copy(deep=False)
    local = data.End.dt.tz_convert(zone).dt.tz_localize(None)
    data["Day"] = local.dt.normalize()
    data["Year"] = local.dt.year
    data["Month"] = local.dt.to_period("M").dt.to_timestamp()
    data["Hour"] = local.dt.hour
    return data


def qualify(data, seconds):
    return data[data.ms_played > seconds * 1000]


def ranking(data, field, metric):
    return (data.groupby(field, as_index=False)[["Plays", "Hours"]].sum()
            .sort_values(metric, ascending=False, kind="stable", ignore_index=True))


def playing_at(data, instant):
    """Match estimated half-open playback intervals, including overlapping streams."""
    starts = data.End - pd.to_timedelta(data.ms_played, unit="ms")
    matches = data.loc[(starts <= instant) & (instant < data.End)].copy()
    matches["Start"] = starts.loc[matches.index]
    return matches


def duration(hours):
    seconds = round(abs(hours) * 3600)
    h, remainder = divmod(seconds, 3600)
    m, s = divmod(remainder, 60)
    if h:
        return f"{h:,}h {m:02}min"
    if m:
        return f"{m}min {s:02}s" if s else f"{m}min"
    return f"{s}s" if seconds or not hours else "<1s"


PRESETS = ["All time", "Today", "Yesterday", "Last 7 days", "Last 30 days",
           "Last 12 months", "This year", "Previous year", "Custom range"]


def date_bounds(preset, today, bounds):
    """Inclusive calendar dates in the listener's selected time zone."""
    today = pd.Timestamp(today)
    day = pd.Timedelta(days=1)
    jan = today.replace(month=1, day=1)
    ranges = {
        "Today": (today, today),
        "Yesterday": (today - day, today - day),
        "Last 7 days": (today - 6 * day, today),
        "Last 30 days": (today - 29 * day, today),
        "Last 12 months": (today - pd.DateOffset(years=1) + day, today),
        "This year": (jan, today),
        "Previous year": (jan.replace(year=jan.year - 1), jan - day),
    }
    if preset == "All time":
        return bounds
    return tuple(value.date() for value in ranges[preset])


def cumulative(data):
    """Count first occurrences within the filtered history exactly once."""
    totals = data[["Day", "Plays", "Hours"]].copy()
    totals["Unique tracks"] = ~data.Track.duplicated()
    totals["Unique artists"] = ~data.Artist.duplicated()
    return totals.groupby("Day").sum().cumsum()


def day_timeline(data, instant):
    """Include plays that overlap the selected local day, even across midnight."""
    midnight = instant.tz_localize(None).normalize()
    next_day = midnight + pd.Timedelta(days=1)
    begin, end = [d.tz_localize(instant.tz, ambiguous=True, nonexistent="shift_forward")
                  for d in (midnight, next_day)]
    starts = data.End - pd.to_timedelta(data.ms_played, unit="ms")
    rows = data.loc[(starts < end) & (data.End > begin) & data.ms_played.gt(0)].copy()
    rows["Start"] = starts.loc[rows.index]
    return rows.sort_values("Start")
