"""Upload a completed collection to YouTube and track its processing."""

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlsplit

from pipeline_io import ROOT, RUNS, identifier, read, read_json, write_json
from pipeline_music import MUSIC_CREDIT

API = "https://www.googleapis.com/youtube/v3"
UPLOAD = "https://www.googleapis.com/upload/youtube/v3"
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]
MANAGE_SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"
VISIBILITIES = ("private", "unlisted", "public")
CHUNK_SIZE = 16 * 1024 * 1024
CHANNEL = "UCgbm5KEcRjVFZgzuEDbcYkQ"
THUMBNAIL_MAX_BYTES = 50_000_000


def comments_token():
    return Path(os.getenv("VIDEO_YOUTUBE_COMMENTS_TOKEN", ROOT / ".youtube/token-manage.json"))


def connect(client, token, scopes=SCOPES, *, interactive=True, channel_id=None):
    try:
        from google.auth.exceptions import RefreshError
        from google.auth.transport.requests import AuthorizedSession, Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from requests import Session
    except ImportError as exc:
        raise ValueError("Install requirements-youtube.txt in the pipeline environment") from exc

    if token.exists():
        try:
            credentials = Credentials.from_authorized_user_file(str(token), scopes)
        except ValueError as exc:
            raise ValueError(f"Invalid OAuth token at {token}. Authorize again using a new --token path.") from exc
        if not interactive or credentials.valid:
            return AuthorizedSession(credentials)
        try:
            with Session() as transport:
                credentials.refresh(Request(transport))
        except RefreshError as exc:
            details = exc.args[1] if len(exc.args) > 1 else None
            if not isinstance(details, dict) or details.get("error") != "invalid_grant":
                raise ValueError("YouTube OAuth could not refresh the token. Retry the same command.") from exc
            print("Google rejected the saved YouTube authorization. Opening browser sign-in.", flush=True)
        else:
            return AuthorizedSession(credentials)
    elif not interactive:
        raise ValueError("No saved YouTube OAuth token. Run an interactive --check first.")

    if not client.is_file():
        raise ValueError(f"Missing Desktop OAuth client JSON at {client}. "
                         "Download it from the Google Cloud project with YouTube Data API v3 enabled.")
    config = read_json(client)
    if not isinstance(config, dict) or not config.get("installed"):
        raise ValueError("The OAuth client JSON must be for a Google Cloud Desktop app.")
    flow = InstalledAppFlow.from_client_secrets_file(str(client), scopes)
    credentials = flow.run_local_server(port=0, open_browser=True, prompt="select_account consent")
    if not credentials.refresh_token:
        raise ValueError("Google did not return a YouTube refresh token. Retry the browser sign-in.")
    session = AuthorizedSession(credentials)
    try:
        if channel_id is not None:
            check_channel(session, channel_id)
        token.parent.mkdir(parents=True, exist_ok=True)
        write_json(token, json.loads(credentials.to_json()))
    except BaseException:
        session.close()
        raise
    return session


def request(session, method, url, expected=(200,), **kwargs):
    from google.auth.exceptions import RefreshError

    try:
        response = session.request(method, url, timeout=(15, 120), allow_redirects=False, **kwargs)
    except RefreshError as exc:
        raise ValueError("YouTube OAuth could not refresh the token. "
                         "Run an interactive YouTube --check or resume the production run to sign in again.") from exc
    except OSError as exc:
        raise ValueError("Network request failed. Rerun the same command to resume.") from exc
    if response.status_code not in expected:
        try:
            message = response.json()["error"]["message"]
        except (ValueError, KeyError, TypeError):
            message = response.reason
        if method == "PUT" and response.status_code in (404, 410) and urlsplit(url).path.startswith("/upload/"):
            message = "Upload session unavailable. Check Studio for the video before starting another upload."
        raise ValueError(f"YouTube returned HTTP {response.status_code}: {message}")
    return response


def retry_publication(operation, *args, **kwargs):
    for attempt in range(3):
        try:
            return operation(*args, **kwargs)
        except ValueError as error:
            transient = str(error).startswith(("Network request failed", "YouTube returned HTTP 500",
                                               "YouTube returned HTTP 502", "YouTube returned HTTP 503",
                                               "YouTube returned HTTP 504"))
            if not transient or attempt == 2:
                raise
            time.sleep(15 * (attempt + 1))


def validate_upload_session(url):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc not in ("www.googleapis.com", "youtube.googleapis.com"):
        raise ValueError("Unexpected YouTube upload session URL")


def start_upload_session(session, total, metadata, *, notify_subscribers=True):
    params = {"uploadType": "resumable", "part": "snippet,status"}
    if not notify_subscribers:
        params["notifySubscribers"] = "false"
    response = request(
        session, "POST", f"{UPLOAD}/videos",
        params=params,
        headers={"X-Upload-Content-Length": str(total), "X-Upload-Content-Type": "video/mp4"},
        json=metadata,
    )
    url = response.headers.get("Location", "")
    validate_upload_session(url)
    return url


def upload_session_status(session, url, total, expected=(200, 201, 308)):
    validate_upload_session(url)
    return request(
        session, "PUT", url, expected, data=b"",
        headers={"Content-Range": f"bytes */{total}"},
    )


def transfer(session, video, total, state, receipt, metadata, *, notify_subscribers=True):
    if "session" not in state:
        state["session"] = start_upload_session(session, total, metadata, notify_subscribers=notify_subscribers)
        write_json(receipt, state)

    url = state["session"]
    response = upload_session_status(session, url, total)
    with video.open("rb") as source:
        previous = -1
        while response.status_code == 308:
            acknowledged = response.headers.get("Range")
            match = re.fullmatch(r"bytes=0-(\d+)", acknowledged) if acknowledged else None
            if acknowledged and match is None:
                raise ValueError("YouTube returned an invalid upload offset")
            offset = int(match[1]) + 1 if match else 0
            if not previous < offset < total:
                raise ValueError("The upload stopped advancing. Rerun the same command to resume.")
            previous = offset
            print(f"Uploaded {offset / total:.1%}", flush=True)
            source.seek(offset)
            data = source.read(CHUNK_SIZE)
            response = request(
                session, "PUT", url, (200, 201, 308), data=data,
                headers={"Content-Type": "video/mp4",
                         "Content-Range": f"bytes {offset}-{offset + len(data) - 1}/{total}"},
            )

    state["video_id"] = response.json()["id"]
    del state["session"]
    write_json(receipt, state)


def record_publication(folder, receipt, status):
    if (folder / "branded-metadata.json").is_file():
        from video_packaging.branding import publish_metadata

        publish_metadata(folder, receipt, status)


def run(args):
    folder = RUNS / args.collection
    receipt = folder / "youtube-upload.json"
    if read_json(folder / "status.json")["state"] != "complete":
        raise ValueError("The collection must be complete")
    if args.dry_run or args.check:
        video, thumbnail, title, _ = upload_files(folder, args.thumbnail)
        print(f"Package OK: {title}\nVideo: {video}\nThumbnail: {thumbnail}", flush=True)
        if args.check:
            with connect(args.client, args.token, interactive=not args.non_interactive) as session:
                check_channel(session, args.channel_id)
            from video_assembly import shorts

            if args.visibility != "private" and not args.made_for_kids and shorts.eligible(folder):
                check_comment_channel(args.client, args.comments_token, args.channel_id,
                                      interactive=not args.non_interactive)
            print(f"OAuth channel verified: {args.channel_id}")
        return
    if args.status and not receipt.exists():
        raise ValueError("No upload receipt exists for this collection")
    if args.status:
        state = read_json(receipt)
        if not state.get("video_id"):
            print("Upload incomplete. Rerun the upload command to resume.")
            return
        with connect(args.client, args.token, interactive=not args.non_interactive) as session:
            status = report(session, state["video_id"], state["channel_id"])
            record_publication(folder, state, status)
        return

    with publication_lock(folder):
        if args.set_visibility:
            set_visibility(args, receipt)
        else:
            from video_assembly import shorts

            shorts_folder = folder / "shorts"
            clips = (shorts.generate(folder, shorts_folder, seed=shorts.collection_seed(folder))
                     if shorts.eligible(folder) else [])
            remote = retry_publication(upload, args, folder, receipt)
            if clips:
                state = read_json(receipt)
                retry_publication(publish_shorts, args, shorts_folder, clips, state["video_id"],
                                  remote["privacyStatus"], read(folder / "title.txt"),
                                  made_for_kids=state["made_for_kids"])


@contextmanager
def publication_lock(folder):
    lock = folder / ".youtube-upload.running"
    try:
        lock_handle = lock.open("x", encoding="utf-8")
    except FileExistsError as exc:
        raise ValueError(f"An upload is locked. If the uploader has exited, remove {lock}") from exc
    try:
        with lock_handle:
            lock_handle.write(f"{os.getpid()}\n")
            lock_handle.flush()
        yield
    finally:
        lock.unlink()


def report(session, video_id, channel_id):
    result = request(session, "GET", f"{API}/videos", params={
        "part": "snippet,status,processingDetails", "id": video_id,
    }).json()["items"]
    if not result or result[0]["snippet"]["channelId"] != channel_id:
        raise ValueError("The video is unavailable to this channel")
    video = result[0]
    status = video["status"]
    details = video.get("processingDetails", {})
    processing = details.get("processingStatus", "unknown")
    print(f"https://youtu.be/{video_id}")
    print(f"Visibility: {status['privacyStatus']} | Upload: {status['uploadStatus']} | Processing: {processing}")
    if status["uploadStatus"] in ("failed", "rejected", "deleted") or processing in ("failed", "terminated"):
        reason = details.get("processingFailureReason") or status.get("failureReason") or status.get("rejectionReason")
        raise ValueError(f"YouTube could not process this upload ({reason or processing})")
    return {**status, "processingStatus": processing, "snippet": video["snippet"]}


def set_visibility(args, receipt):
    if not receipt.is_file():
        raise ValueError("No upload receipt exists for this collection")
    state = read_json(receipt)
    video_id = state.get("video_id")
    if not video_id:
        raise ValueError("Finish the upload before changing its visibility")
    if state["channel_id"] != args.channel_id:
        raise ValueError("The saved upload belongs to a different channel")

    with connect(args.client, args.token, [MANAGE_SCOPE], interactive=not args.non_interactive) as session:
        check_channel(session, args.channel_id)
        status = report(session, video_id, args.channel_id)
        if status["privacyStatus"] != args.set_visibility:
            # YouTube replaces writable status fields when updating the status part.
            preserved = ("license", "embeddable", "publicStatsViewable")
            updated = {key: status[key] for key in preserved if key in status}
            updated["privacyStatus"] = args.set_visibility
            request(session, "PUT", f"{API}/videos", params={"part": "status"},
                    json={"id": video_id, "status": updated})
            status = report(session, video_id, args.channel_id)
        state["visibility"] = status["privacyStatus"]
        write_json(receipt, state)
        if state["visibility"] != args.set_visibility:
            raise ValueError(f"YouTube kept the video {state['visibility']}")
        record_publication(receipt.parent, state, status)


def upload_files(folder, thumbnail_override=None):
    video = folder / "final.mp4"
    thumbnail = thumbnail_override or folder / "thumbnail.jpg"
    title = read(folder / "title.txt")
    description = read(folder / "final-description.txt")
    size = thumbnail.stat().st_size
    if not video.stat().st_size or not size or not title or not description:
        raise ValueError("The video, thumbnail, title and description must all have content")
    if len(title) > 100 or len(description.encode("utf-8")) > 5000:
        raise ValueError("YouTube requires a title of at most 100 characters and a description of at most 5000 bytes")
    if size > THUMBNAIL_MAX_BYTES:
        raise ValueError("The thumbnail exceeds YouTube's 50 MB upload limit")
    with thumbnail.open("rb") as image:
        if image.read(3) != b"\xff\xd8\xff":
            raise ValueError("Expected a JPEG thumbnail. Choose a .jpg export with --thumbnail.")
    return video, thumbnail, title, description


def check_channel(session, channel_id):
    channels = request(session, "GET", f"{API}/channels", params={
        "part": "id", "mine": "true",
    }).json().get("items", [])
    if {channel["id"] for channel in channels} != {channel_id}:
        raise ValueError("OAuth authorized a different channel. Select the intended YouTube channel at sign-in.")


def check_comment_channel(client, token, channel_id, *, interactive):
    with connect(client, token, [MANAGE_SCOPE], interactive=interactive, channel_id=channel_id) as session:
        check_channel(session, channel_id)


def upload(args, folder, receipt):
    video, thumbnail, title, description = upload_files(folder, args.thumbnail)
    stat = video.stat()

    state = read_json(receipt) if receipt.exists() else {}
    visibility = args.visibility or state.get("visibility", "public")
    made_for_kids = args.made_for_kids if args.made_for_kids is not None else state.get("made_for_kids", False)
    metadata = {
        "snippet": {"title": title, "description": description, "categoryId": "24"},
        "status": {"privacyStatus": visibility, "selfDeclaredMadeForKids": made_for_kids},
    }
    if (folder / "packaging.json").is_file():
        tags = read_json(folder / "packaging.json").get("tags", [])
        if tags:
            metadata["snippet"]["tags"] = tags
    source = {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
    if state and (state["source"] != source or state["channel_id"] != args.channel_id):
        raise ValueError("The saved upload belongs to a different source file or channel")
    if state and (state["visibility"] != visibility or state["made_for_kids"] != made_for_kids):
        raise ValueError("Use the original visibility and audience options when resuming an upload")
    state.update(source=source, channel_id=args.channel_id, visibility=visibility,
                 made_for_kids=made_for_kids)

    with connect(args.client, args.token, interactive=not args.non_interactive) as session:
        check_channel(session, args.channel_id)
        if not state.get("video_id"):
            transfer(session, video, stat.st_size, state, receipt, metadata)
        video_id = state["video_id"]
        print(f"Upload recorded: {video_id}", flush=True)
        set_thumbnail(session, thumbnail, state, receipt)
        status = report(session, video_id, args.channel_id)
        record_publication(folder, state, status)
        return status


def set_thumbnail(session, thumbnail, state, receipt):
    if state.get("thumbnail_set"):
        return
    with thumbnail.open("rb") as image:
        request(session, "POST", f"{UPLOAD}/thumbnails/set",
                params={"videoId": state["video_id"], "uploadType": "media"},
                headers={"Content-Type": "image/jpeg"}, data=image)
    state["thumbnail_set"] = True
    write_json(receipt, state)


def short_snippet(clip, parent_id, parent_title):
    hook = clip.get("title_hook") or " ".join(clip["hook"].splitlines())
    title = f"{hook} | {clip.get('title_tail') or clip['story']}"
    title = title if len(title) <= 100 else title[:96].rsplit(" ", 1)[0] + "…"
    description = f"Full sleep story collection: {parent_title}\nhttps://youtu.be/{parent_id}"
    if clip.get("description_copy"):
        description += f"\n\nExcerpt from “{clip['story']}”\n{clip['description_copy']}"
    if clip.get("description_followup"):
        description += f" {clip['description_followup']}"
    description += "\n\n#Shorts"
    if "invitation" in clip:
        description += f"\n\n{MUSIC_CREDIT}"
    return {"title": title, "description": description, "categoryId": "24"}


def existing_creator_comment(session, state):
    for status in ("published", "heldForReview"):
        params = {"part": "snippet", "videoId": state["video_id"], "moderationStatus": status,
                  "textFormat": "plainText", "maxResults": 100}
        while True:
            page = request(session, "GET", f"{API}/commentThreads", params=params).json()
            for item in page["items"]:
                comment = item["snippet"]["topLevelComment"]
                snippet = comment["snippet"]
                if (snippet.get("authorChannelId", {}).get("value") == state["channel_id"]
                        and snippet.get("textOriginal", snippet.get("textDisplay")) == state["comment_text"]):
                    return comment["id"]
            if not page.get("nextPageToken"):
                break
            params["pageToken"] = page["nextPageToken"]
    return None


def set_creator_comment(session, state, receipt, text):
    if state.get("comment_id"):
        return state["comment_id"]
    if state.get("comment_text"):
        comment_id = existing_creator_comment(session, state)
        if comment_id:
            state["comment_id"] = comment_id
            write_json(receipt, state)
            return comment_id
    else:
        state["comment_text"] = text
        write_json(receipt, state)
    body = {"snippet": {"videoId": state["video_id"],
                        "topLevelComment": {"snippet": {"textOriginal": state["comment_text"]}}}}
    result = request(session, "POST", f"{API}/commentThreads", (200, 201), params={"part": "snippet"},
                     json=body).json()
    state["comment_id"] = result["snippet"]["topLevelComment"]["id"]
    write_json(receipt, state)
    return state["comment_id"]


def publish_shorts(args, folder, clips, parent_id, visibility, parent_title, *, made_for_kids=False):
    pending, published = [], []
    comment_token = getattr(args, "comments_token", None)
    post_comments = comment_token is not None and visibility != "private" and not made_for_kids
    token, scopes = (comment_token, [MANAGE_SCOPE]) if post_comments else (args.token, SCOPES)
    parent_url = f"https://youtu.be/{parent_id}"
    with connect(args.client, token, scopes, interactive=not args.non_interactive, channel_id=args.channel_id) as session:
        check_channel(session, args.channel_id)
        for clip in clips:
            video = folder / f"short-{clip['number']:02}.mp4"
            cover = video.with_suffix(".jpg")
            receipt = video.with_suffix(".youtube-upload.json")
            stat = video.stat()
            identity = {"source": {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns},
                        "channel_id": args.channel_id, "parent_id": parent_id,
                        "visibility": visibility, "made_for_kids": made_for_kids}
            state = read_json(receipt) if receipt.is_file() else identity.copy()
            if any(state.get(key) != value for key, value in identity.items()):
                raise ValueError(f"The saved Short upload has different settings or source: {receipt}")
            snippet = state.setdefault("snippet", short_snippet(clip, parent_id, parent_title))
            metadata = {
                "snippet": snippet,
                "status": {"privacyStatus": visibility, "selfDeclaredMadeForKids": made_for_kids},
            }
            if not state.get("video_id"):
                print(f"Uploading {video.name}", flush=True)
                transfer(session, video, stat.st_size, state, receipt, metadata, notify_subscribers=False)
            pending.append((cover, receipt, state, clip))
        deadline = time.monotonic() + 300
        while pending:
            processing = []
            for cover, receipt, state, clip in pending:
                remote = report(session, state["video_id"], args.channel_id)
                if (remote["privacyStatus"] != visibility or
                        any(remote["snippet"].get(key) != state["snippet"][key] for key in ("title", "description"))):
                    raise ValueError(f"YouTube metadata or visibility did not verify for Short {state['video_id']}")
                if remote["processingStatus"] != "succeeded":
                    processing.append((cover, receipt, state, clip))
                    continue
                set_thumbnail(session, cover, state, receipt)
                result = {"video_id": state["video_id"], "local_file": cover.with_suffix(".mp4").name,
                          "url": f"https://youtube.com/shorts/{state['video_id']}",
                          "title": state["snippet"]["title"], "full_video_url": parent_url}
                if post_comments:
                    text = f"Full sleep story: {parent_url}\n\n{clip.get('comment_copy', 'Play the full collection to keep listening.')}"
                    result["comment_id"] = set_creator_comment(session, state, receipt, text)
                published.append(result)
            pending = processing
            if pending:
                if time.monotonic() >= deadline:
                    raise ValueError("YouTube is still processing Shorts. Resume to finish setting their thumbnails.")
                time.sleep(15)
    published.sort(key=lambda item: item["local_file"])
    write_json(folder / "published.json", published)
    return published


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("collection", type=identifier)
    parser.add_argument("--client", type=Path, default=ROOT / ".youtube" / "client.json")
    parser.add_argument("--token", type=Path)
    parser.add_argument("--comments-token", type=Path, default=comments_token(),
                        help="Token with YouTube permission to post creator comments")
    parser.add_argument("--non-interactive", action="store_true", help="Require a saved OAuth token")
    parser.add_argument("--channel-id", default=CHANNEL, help="Expected channel (defaults to SleepyStoryKeeper)")
    parser.add_argument("--visibility", choices=VISIBILITIES, help="Default for a new upload: public")
    parser.add_argument("--made-for-kids", action=argparse.BooleanOptionalAction,
                        help="Default for a new upload: adult sleep-story audience")
    parser.add_argument("--thumbnail", type=Path, help="Use a selected JPEG instead of the packaged thumbnail")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--status", action="store_true", help="Check an existing upload without changing it")
    modes.add_argument("--set-visibility", choices=VISIBILITIES, help="Change the visibility of an existing upload")
    modes.add_argument("--dry-run", action="store_true", help="Validate the package offline")
    modes.add_argument("--check", action="store_true", help="Validate the package and OAuth channel without uploading")
    args = parser.parse_args()
    if args.set_visibility and (args.visibility or args.made_for_kids is not None or args.thumbnail):
        parser.error("--set-visibility only changes visibility and cannot be combined with upload options")
    if args.token is None:
        token_name = "token-manage.json" if args.set_visibility else "token.json"
        args.token = ROOT / ".youtube" / token_name
    try:
        run(args)
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(1, f"{exc}\n")
    except KeyboardInterrupt:
        print("Interrupted. Rerun the same command to resume.", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
