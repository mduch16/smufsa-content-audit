"""
load_data.py: clean the Meta Business Suite exports and build fsa.db

Run from the project root:  python load_data.py

Reads every *_raw*.csv in data/ and sorts each file into "posts" or "stories"
by its columns (feed posts have Comments/Saves; stories have Replies/Navigation),
so it works even if a file is misnamed or you add more years later.
Optional: data/events.csv and data/membership.csv are loaded if present.
"""
import glob
import sqlite3
from pathlib import Path

import pandas as pd

DATA = Path("data")
DB = Path("data/fsa.db")          # inside data/ so .gitignore keeps it private
SOURCE_TZ = "America/Los_Angeles"  # Meta shows times in Pacific
LOCAL_TZ = "America/Chicago"       # Dallas
MATURE_DAYS = 7                    # posts younger than this are still collecting views


def snake(col: str) -> str:
    return (col.strip().lower().replace("(sec)", "sec")
            .replace(" ", "_").replace("(", "").replace(")", ""))


def simplify_format(t: str) -> str:
    t = str(t).lower()
    if "reel" in t or "video" in t:
        return "Reel"
    if "carousel" in t:
        return "Carousel"
    if "image" in t or "photo" in t:
        return "Photo"
    if "story" in t:
        return "Story"
    return t.title()


def load_exports():
    posts, stories = [], []
    for f in sorted(glob.glob(str(DATA / "*raw*.csv"))):
        df = pd.read_csv(f)
        kind = "posts" if "Saves" in df.columns else "stories"
        print(f"  {Path(f).name}: {len(df)} rows -> {kind}")
        (posts if kind == "posts" else stories).append(df)
    combine = lambda lst: (pd.concat(lst).drop_duplicates("Post ID")
                           if lst else pd.DataFrame())
    return combine(posts), combine(stories)


def clean(df: pd.DataFrame, export_time: pd.Timestamp) -> pd.DataFrame:
    if df.empty:
        return df
    df = df.drop(columns=["Account ID", "Account username", "Account name",
                          "Date", "Data comment"], errors="ignore")
    df.columns = [snake(c) for c in df.columns]

    # times: Pacific -> Dallas time
    t = pd.to_datetime(df["publish_time"], errors="coerce")
    t = t.dt.tz_localize(SOURCE_TZ, ambiguous="NaT", nonexistent="NaT").dt.tz_convert(LOCAL_TZ)
    df["posted_at"] = t.dt.strftime("%Y-%m-%d %H:%M")
    df["post_date"] = t.dt.strftime("%Y-%m-%d")
    df["day_of_week"] = t.dt.day_name()
    df["hour"] = t.dt.hour
    df = df.drop(columns=["publish_time"])

    # content features
    desc = df["description"].fillna("").astype(str)
    df["caption_length"] = desc.str.len()
    df["hashtag_count"] = desc.str.count(r"#\w+")
    df["mention_count"] = desc.str.count(r"@\w+")
    df["format"] = df["post_type"].map(simplify_format)

    # metrics: numbers only, blanks become 0
    metric_cols = [c for c in ["views", "reach", "likes", "comments", "shares", "saves",
                               "follows", "profile_visits", "replies", "sticker_taps",
                               "navigation", "link_clicks"] if c in df.columns]
    for c in metric_cols:
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0).astype(int)

    interaction_cols = [c for c in ["likes", "comments", "shares", "saves", "replies"]
                        if c in df.columns]
    df["interactions"] = df[interaction_cols].sum(axis=1)
    df["engagement_rate"] = (df["interactions"] / df["reach"].where(df["reach"] > 0)).round(4)

    # flag posts that are too new to compare fairly
    age_days = (export_time - t).dt.days
    df["is_mature"] = (age_days >= MATURE_DAYS).astype(int)
    return df.sort_values("posted_at").reset_index(drop=True)


def main():
    print("Reading exports...")
    posts_raw, stories_raw = load_exports()
    if posts_raw.empty:
        raise SystemExit("No posts export found in data/ (needs a *raw*.csv with a Saves column).")

    export_time = pd.Timestamp.now(tz=LOCAL_TZ)
    posts = clean(posts_raw, export_time)
    stories = clean(stories_raw, export_time)

    con = sqlite3.connect(DB)
    posts.to_sql("posts", con, if_exists="replace", index=False)
    if not stories.empty:
        stories.to_sql("stories", con, if_exists="replace", index=False)

    for name in ["events", "membership"]:
        path = DATA / f"{name}.csv"
        if path.exists():
            pd.read_csv(path).to_sql(name, con, if_exists="replace", index=False)
            print(f"  loaded {name}.csv")
        else:
            print(f"  (no {name}.csv yet, skipping)")
    con.close()

    # quick summary
    print(f"\nBuilt {DB}")
    print(f"  posts:   {len(posts)} rows  ({posts['post_date'].min()} to {posts['post_date'].max()})")
    if not stories.empty:
        print(f"  stories: {len(stories)} rows")
    print("\nPosts by format:")
    print(posts["format"].value_counts().to_string())
    missing_reach = (posts["reach"] == 0).sum()
    if missing_reach:
        print(f"\nNote: {missing_reach} post(s) have reach = 0, so engagement_rate is blank for them.")
    print(f"Note: {int((posts['is_mature'] == 0).sum())} post(s) are under {MATURE_DAYS} days old (is_mature = 0).")


if __name__ == "__main__":
    main()
