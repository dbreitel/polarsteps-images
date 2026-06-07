#!/usr/bin/env python3
"""Download all photos and videos from Polarsteps trips for specified users."""

import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

import requests
from dotenv import load_dotenv
from polarsteps_api.client import PolarstepsClient
from polarsteps_api.models.trip import MediaItem, Step, Trip

DOWNLOAD_DIR = Path("downloads")


def sanitize_filename(name: str) -> str:
    """Remove or replace characters that are invalid in filenames."""
    name = re.sub(r'[<>:"/\\|?*]', "_", name)
    name = name.strip(". ")
    return name or "unnamed"


def download_file(url: str, dest: Path, session: requests.Session) -> bool:
    """Download a file from url to dest. Returns True if downloaded, False if skipped.
    Raises requests.HTTPError on failure; caller can check for Deep Archive 403."""
    if dest.exists() and dest.stat().st_size > 0:
        return False

    dest.parent.mkdir(parents=True, exist_ok=True)

    resp = session.get(url, stream=True, timeout=60)
    resp.raise_for_status()

    tmp = dest.with_suffix(dest.suffix + ".tmp")
    try:
        with open(tmp, "wb") as f:
            for chunk in resp.iter_content(chunk_size=8192):
                f.write(chunk)
        tmp.rename(dest)
        return True
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def is_deep_archive_error(e: requests.HTTPError) -> bool:
    """Return True if the error is an S3 Glacier Deep Archive retrieval error."""
    if e.response is None or e.response.status_code != 403:
        return False
    return b"InvalidObjectState" in e.response.content


def get_media_url(item: MediaItem) -> tuple[str, str] | None:
    """Extract URLs from a MediaItem. Returns (full_res_url, fallback_url) or None."""
    def to_url(candidate: str | None) -> str | None:
        if not candidate:
            return None
        if candidate.startswith("http"):
            return candidate
        return f"https://media.polarsteps.com/{candidate.lstrip('/')}"

    full_res = to_url(item.cdn_path) or to_url(item.path)
    fallback = to_url(item.large_thumbnail_path) or to_url(item.small_thumbnail_path)
    if not full_res and not fallback:
        return None
    return (full_res, fallback)


def is_video(item: MediaItem) -> bool:
    """Return True if this media item is a video (type=1 or has duration)."""
    return item.type == 1 or bool(item.duration)


def get_filename_from_url(url: str, item: MediaItem, index: int) -> str:
    """Derive a filename from the URL or media item."""
    parsed = urlparse(url)
    basename = os.path.basename(parsed.path)
    if basename and "." in basename:
        # Make sure videos get .mp4 extension even if URL says otherwise
        if is_video(item) and not basename.lower().endswith(".mp4"):
            basename = os.path.splitext(basename)[0] + ".mp4"
        return basename
    # Fallback: use uuid or index
    ext = ".mp4" if is_video(item) else ".jpg"
    return f"{item.uuid or index}{ext}"


def process_step(
    step: Step,
    step_index: int,
    trip_dir: Path,
    session: requests.Session,
    stats: dict,
) -> None:
    """Download all media from a single step."""
    step_name = sanitize_filename(step.name or step.display_name or f"step_{step_index:03d}")
    step_dir = trip_dir / step_name

    if not step.media:
        return

    for i, item in enumerate(step.media):
        if item.is_deleted:
            continue

        urls = get_media_url(item)
        if not urls:
            stats["skipped"] += 1
            continue

        full_res_url, fallback_url = urls
        url = full_res_url or fallback_url
        filename = get_filename_from_url(url, item, i)
        dest = step_dir / filename

        try:
            if download_file(url, dest, session):
                stats["downloaded"] += 1
                media_type = "video" if is_video(item) else "photo"
                print(f"  Downloaded {media_type}: {dest.relative_to(DOWNLOAD_DIR)}")
            else:
                stats["existing"] += 1
        except requests.HTTPError as e:
            if is_deep_archive_error(e) and fallback_url and url != fallback_url:
                # Full-res is in Glacier Deep Archive — fall back to large thumbnail
                thumb_dest = step_dir / get_filename_from_url(fallback_url, item, i)
                try:
                    if download_file(fallback_url, thumb_dest, session):
                        stats["downloaded"] += 1
                        media_type = "video" if is_video(item) else "photo"
                        print(f"  Downloaded {media_type} (thumbnail, full-res archived): {thumb_dest.relative_to(DOWNLOAD_DIR)}")
                    else:
                        stats["existing"] += 1
                except Exception as e2:
                    stats["errors"] += 1
                    print(f"  Error downloading thumbnail {fallback_url}: {e2}", file=sys.stderr)
            else:
                stats["errors"] += 1
                print(f"  Error downloading {url}: {e}", file=sys.stderr)
        except Exception as e:
            stats["errors"] += 1
            print(f"  Error downloading {url}: {e}", file=sys.stderr)


def process_trip(
    client: PolarstepsClient,
    trip_summary: Trip,
    user_dir: Path,
    session: requests.Session,
    stats: dict,
) -> None:
    """Fetch full trip details and download all media."""
    trip_name = sanitize_filename(
        trip_summary.name or trip_summary.display_name or f"trip_{trip_summary.id}"
    )
    trip_dir = user_dir / trip_name
    print(f"\n  Trip: {trip_name} (id={trip_summary.id})")

    response = client.get_trip(str(trip_summary.id))
    if response.is_error or not response.trip:
        print(f"  Failed to fetch trip {trip_summary.id}", file=sys.stderr)
        return

    trip = response.trip
    steps = [s for s in (trip.all_steps or []) if not s.is_deleted]
    total_media = sum(len(s.media or []) for s in steps)
    print(f"  Steps: {len(steps)}, Media items: {total_media}")

    for idx, step in enumerate(steps):
        process_step(step, idx, trip_dir, session, stats)


def main() -> None:
    load_dotenv()

    token = os.environ.get("POLARSTEPS_REMEMBER_TOKEN")
    if not token:
        print("Error: POLARSTEPS_REMEMBER_TOKEN not set in .env", file=sys.stderr)
        sys.exit(1)

    usernames_raw = os.environ.get("POLARSTEPS_USERNAMES", "")
    usernames = [u.strip() for u in usernames_raw.split(",") if u.strip()]
    if not usernames:
        print("Error: POLARSTEPS_USERNAMES not set in .env", file=sys.stderr)
        sys.exit(1)

    client = PolarstepsClient(remember_token=token)
    client.http_client.session.headers["Polarsteps-Api-Version"] = "54"

    # Create a session for downloading media (no auth cookie needed for CDN)
    dl_session = requests.Session()
    dl_session.headers["User-Agent"] = "PolarstepsDownloader/1.0"

    stats = {"downloaded": 0, "existing": 0, "skipped": 0, "errors": 0}

    for username in usernames:
        print(f"\nFetching user: {username}")
        user_response = client.get_user_by_username(username)

        if user_response.is_error or not user_response.user:
            print(f"Failed to fetch user '{username}'", file=sys.stderr)
            continue

        user = user_response.user
        trips = [t for t in (user.alltrips or []) if not t.is_deleted]
        print(f"Found {len(trips)} trip(s) for {user.first_name} {user.last_name}")

        user_dir = DOWNLOAD_DIR / sanitize_filename(username)

        for trip in trips:
            process_trip(client, trip, user_dir, dl_session, stats)

    print(f"\nDone! Downloaded: {stats['downloaded']}, "
          f"Already existed: {stats['existing']}, "
          f"Skipped: {stats['skipped']}, "
          f"Errors: {stats['errors']}")


if __name__ == "__main__":
    main()
