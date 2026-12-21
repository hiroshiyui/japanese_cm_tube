#!/usr/bin/env python3
"""Render Japanese CM video lists as Markdown verification documents with YouTube embeds."""

import argparse
import csv
from datetime import datetime, timezone
import html
import os
import re
from typing import Any

EMBED_STYLES = ("iframe", "thumbnail", "both")
SECTION_ORDER = (
    ("approved", "Approved", False),
    ("review", "Needs Review", False),
    ("rejected", "Rejected", True),
)


def _format_duration(seconds_raw: Any) -> str:
    if seconds_raw in (None, ""):
        return ""
    try:
        total = int(float(seconds_raw))
    except (TypeError, ValueError):
        return str(seconds_raw)
    minutes, seconds = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"


def _format_confidence(value: Any) -> str:
    if value in (None, ""):
        return ""
    try:
        return f"{float(value):.2f}"
    except (TypeError, ValueError):
        return str(value)


def _extract_video_id(row: dict[str, Any]) -> str:
    vid = str(row.get("id", "")).strip()
    if vid:
        return vid
    url = str(row.get("url", "")).strip()
    match = re.search(r"[?&]v=([A-Za-z0-9_-]{11})", url)
    return match.group(1) if match else ""


def _md_link_text(text: str) -> str:
    return text.replace("[", r"\[").replace("]", r"\]")


def _table_cell(text: Any) -> str:
    return str(text if text is not None else "").replace("|", r"\|").replace("\n", " ")


def _code_fence(text: str) -> str:
    longest = 0
    for match in re.finditer(r"`+", text):
        longest = max(longest, len(match.group(0)))
    return "`" * max(3, longest + 1)


def _render_embed(video_id: str, title: str, url: str, embed_style: str) -> list[str]:
    if not video_id:
        return [f"- Watch: {url}"] if url else []

    watch_url = url or f"https://www.youtube.com/watch?v={video_id}"
    embed_url = f"https://www.youtube.com/embed/{video_id}"
    thumb_url = f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
    escaped_title = html.escape(title, quote=True)
    safe_md_title = _md_link_text(title or video_id)

    lines: list[str] = []
    if embed_style in ("iframe", "both"):
        lines.append(
            f'<iframe width="560" height="315" src="{embed_url}" '
            f'title="{escaped_title}" frameborder="0" '
            'allow="accelerometer; autoplay; clipboard-write; encrypted-media; '
            'gyroscope; picture-in-picture; web-share" allowfullscreen></iframe>'
        )
        lines.append("")
    if embed_style in ("thumbnail", "both"):
        lines.append(f"[![{safe_md_title}]({thumb_url})]({watch_url})")
        lines.append("")

    lines.append(f"Watch: [{watch_url}]({watch_url})")
    return lines


def _render_details_block(summary: str, body: str) -> list[str]:
    cleaned = body.strip()
    if not cleaned:
        return []
    fence = _code_fence(cleaned)
    return [
        f"<details><summary>{html.escape(summary)}</summary>",
        "",
        f"{fence}text",
        cleaned,
        fence,
        "",
        "</details>",
    ]


def _render_video_card(index: int, row: dict[str, Any], embed_style: str) -> list[str]:
    video_id = _extract_video_id(row)
    title = str(row.get("title", "")).strip() or video_id
    url = str(row.get("url", "")).strip() or (
        f"https://www.youtube.com/watch?v={video_id}" if video_id else ""
    )
    channel_title = str(row.get("channel_title", "")).strip() or str(
        row.get("channel_id", "")
    ).strip()
    channel_url = str(row.get("channel_url", "")).strip()
    channel_display = (
        f"[{_md_link_text(channel_title)}]({channel_url})"
        if channel_url and channel_title
        else channel_title
    )

    lines = [f"### {index}. {title}", ""]
    lines.extend(_render_embed(video_id, title, url, embed_style))
    lines.append("")

    meta_rows = [
        ("Channel", channel_display),
        ("Published", row.get("published_at", "")),
        ("Duration", _format_duration(row.get("duration_seconds"))),
        ("Views / Likes", f"{row.get('view_count', '')} / {row.get('like_count', '')}".strip(" /")),
        ("Video ID", f"`{video_id}`" if video_id else ""),
    ]
    if row.get("decision"):
        meta_rows.append(("Decision", f"`{row['decision']}`"))
    if row.get("confidence") not in (None, ""):
        meta_rows.append(("Confidence", _format_confidence(row.get("confidence"))))
    if row.get("source"):
        meta_rows.append(("Source", f"`{row['source']}`"))
    if row.get("thumbnail_risk_penalty") not in (None, ""):
        meta_rows.append(
            ("Thumbnail Risk Penalty", _format_confidence(row.get("thumbnail_risk_penalty")))
        )
    if row.get("reason"):
        meta_rows.append(("Reason", row["reason"]))
    if row.get("be_excluded") not in (None, ""):
        excluded = str(row["be_excluded"]).strip()
        meta_rows.append(("Excluded", "yes" if excluded not in ("", "0") else "no"))

    lines.append("| Field | Value |")
    lines.append("| --- | --- |")
    for field, value in meta_rows:
        if value not in (None, ""):
            lines.append(f"| {field} | {_table_cell(value)} |")
    lines.append("")

    video_desc = str(row.get("description", ""))
    channel_desc = str(row.get("channel_description", ""))
    if video_desc.strip():
        lines.extend(_render_details_block("Video description", video_desc))
        lines.append("")
    if channel_desc.strip():
        lines.extend(_render_details_block("Channel description", channel_desc))
        lines.append("")

    lines.append("---")
    lines.append("")
    return lines


def render_videos_markdown(
    videos: list[dict[str, Any]],
    title: str,
    *,
    embed_style: str = "iframe",
    playlist_url: str = "",
    playlist_title: str = "",
    metadata: dict[str, Any] | None = None,
) -> str:
    """Render video records into a Markdown document with embedded YouTube players."""
    if embed_style not in EMBED_STYLES:
        raise ValueError(
            f"Unsupported embed_style {embed_style!r}. Expected one of {EMBED_STYLES}."
        )

    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    has_decisions = any(str(v.get("decision", "")).strip() for v in videos)

    lines = [f"# {title}", "", f"Generated: {generated_at}", ""]
    if playlist_url:
        label = playlist_title or playlist_url
        lines.append(f"Private playlist: [{_md_link_text(label)}]({playlist_url})")
        lines.append("")

    if has_decisions:
        grouped: dict[str, list[dict[str, Any]]] = {
            "approved": [],
            "review": [],
            "rejected": [],
        }
        for row in videos:
            decision = str(row.get("decision", "")).strip().lower()
            if decision not in grouped:
                decision = "review"
            grouped[decision].append(row)

        lines.extend(
            [
                "| Total | Approved | Needs Review | Rejected |",
                "| ---: | ---: | ---: | ---: |",
                f"| {len(videos)} | {len(grouped['approved'])} | {len(grouped['review'])} | {len(grouped['rejected'])} |",
                "",
            ]
        )
        if metadata:
            lines.append("| Metric | Value |")
            lines.append("| --- | ---: |")
            for key, value in metadata.items():
                lines.append(f"| {_table_cell(key)} | {_table_cell(value)} |")
            lines.append("")

        lines.append(
            "Jump to: "
            + " · ".join(
                f"[{heading} ({len(grouped[key])})](#{heading.lower().replace(' ', '-')})"
                for key, heading, _ in SECTION_ORDER
            )
        )
        lines.append("")

        for key, heading, collapse in SECTION_ORDER:
            section_videos = grouped[key]
            lines.append(f"## {heading}")
            lines.append("")
            if not section_videos:
                lines.append("_None._")
                lines.append("")
                continue

            if collapse:
                lines.append(
                    f"<details><summary>Show {len(section_videos)} {heading.lower()} video(s)</summary>"
                )
                lines.append("")

            for idx, row in enumerate(section_videos, start=1):
                lines.extend(_render_video_card(idx, row, embed_style))

            if collapse:
                lines.append("</details>")
                lines.append("")
    else:
        lines.append(f"Total videos: **{len(videos)}**")
        lines.append("")
        if metadata:
            lines.append("| Metric | Value |")
            lines.append("| --- | ---: |")
            for key, value in metadata.items():
                lines.append(f"| {_table_cell(key)} | {_table_cell(value)} |")
            lines.append("")

        lines.append("## Videos")
        lines.append("")
        if not videos:
            lines.append("_None._")
            lines.append("")
        for idx, row in enumerate(videos, start=1):
            lines.extend(_render_video_card(idx, row, embed_style))

    return "\n".join(lines).rstrip() + "\n"


def write_videos_markdown(
    videos: list[dict[str, Any]],
    output_path: str,
    title: str,
    *,
    embed_style: str = "iframe",
    playlist_url: str = "",
    playlist_title: str = "",
    metadata: dict[str, Any] | None = None,
) -> str:
    """Write rendered Markdown verification document to output_path."""
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    content = render_videos_markdown(
        videos,
        title,
        embed_style=embed_style,
        playlist_url=playlist_url,
        playlist_title=playlist_title,
        metadata=metadata,
    )
    with open(output_path, mode="w", encoding="utf-8") as handle:
        handle.write(content)
    return output_path


def convert_csv_to_markdown(
    csv_path: str,
    output_path: str | None = None,
    title: str | None = None,
    embed_style: str = "iframe",
) -> str:
    """Convert an existing Japanese CM CSV file to a Markdown verification document."""
    with open(csv_path, mode="r", encoding="utf-8", newline="") as handle:
        videos = list(csv.DictReader(handle))

    stem = os.path.splitext(os.path.basename(csv_path))[0]
    resolved_output = output_path or os.path.splitext(csv_path)[0] + ".md"
    resolved_title = title or f"Japanese CM — {stem}"
    return write_videos_markdown(
        videos,
        resolved_output,
        resolved_title,
        embed_style=embed_style,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Convert a Japanese CM CSV file into a Markdown document with embedded YouTube videos."
    )
    parser.add_argument("csv_path", help="Path to the input CSV file.")
    parser.add_argument(
        "-o",
        "--output",
        help="Path to the output Markdown file (default: same path with .md extension).",
    )
    parser.add_argument(
        "--title",
        help="Override the Markdown document title.",
    )
    parser.add_argument(
        "--embed-style",
        choices=EMBED_STYLES,
        default="iframe",
        help="YouTube embed style: 'iframe' (default, inline player), 'thumbnail' (GitHub-safe link), or 'both'.",
    )
    args = parser.parse_args(argv)
    out = convert_csv_to_markdown(
        args.csv_path,
        output_path=args.output,
        title=args.title,
        embed_style=args.embed_style,
    )
    print(f"Wrote Markdown document to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
