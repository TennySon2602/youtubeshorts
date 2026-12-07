"""
Autonomous GTA VI Clipper & Multi-Platform Publisher (gtavi-claudecode Engine)
==============================================================================
Orchestrates the official `gtavi-claudecode` scripts end-to-end for GitHub Actions:
  1. Source Discovery:
     - Primary (`youtube_trending` / `auto`): Runs `scripts/trends.py` (last 24h-72h GTA 6
       trending YouTube videos ranked by views/hour, filtered against banned leaks/spoilers).
     - Resilient Fallback (`twitch_clips` / automatic CI fallback): Queries Twitch GQL for
       top viral Grand Theft Auto VI clips (immune to YouTube datacenter IP blocks).
     - Direct URL (`direct_url`): Clips any supplied YouTube/Twitch video or clip URL.
  2. Moment Scoring:
     - Runs `scripts/moments.py` (Faster-Whisper word timestamps + loudness + hype + heatmap).
  3. Clean Sentence-Boundary Trimming & Hook Writing:
     - Picks highest-scoring unposted candidate, snaps cleanly to sentence/word boundaries
       (14-29 seconds — viral sweet spot), crafts a clean factual hook.
  4. Vertical Clip Rendering:
     - Runs `scripts/cut.py` (1080x1920, 30fps, word-by-word highlighted captions, hook box, -14 LUFS).
     - Automatically uses `react` (facecam top / gameplay bottom) when a Twitch streamer cam is
       detected in `auto` mode, falling back cleanly to `fill` for pure gameplay.
  5. Pre-Post Validation:
     - Runs `scripts/check.py` (strict technical + banned-term verification; refuses to post on FAIL).
  6. Multi-Platform Publishing:
     - Publishes independently to YouTube Shorts, Facebook Reels, and Instagram Reels via
       `youtube_uploader.py` and `meta_uploader.py`, recording published items in `processed_history.json`.
"""

import os
import re
import sys
import json
import time
import argparse
import subprocess
from pathlib import Path

import requests

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

BASE_DIR = Path(__file__).parent.resolve()
SCRIPTS_DIR = BASE_DIR / "scripts"
HISTORY_FILE = BASE_DIR / "processed_history.json"
TWITCH_HEADERS = {"Client-Id": "kimne78kx3ncx6brgo4mv6wki5h1ko"}

BANNED_WORDS = (
    "leak", "leaked build", "play early", "early access download",
    "free download", "crack", "piracy", "mod menu", "money glitch", "afk bot",
)


# ---------------------------------------------------------------------------
# HISTORY HELPERS
# ---------------------------------------------------------------------------
def load_history() -> list:
    if HISTORY_FILE.exists():
        try:
            data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
        except Exception:
            pass
    return []


def record_history(item_key: str):
    history = load_history()
    if item_key not in history:
        history.append(item_key)
    HISTORY_FILE.write_text(json.dumps(history[-500:], indent=2), encoding="utf-8")


def has_banned(text: str) -> bool:
    low = (text or "").lower()
    return any(b in low for b in BANNED_WORDS)


# ---------------------------------------------------------------------------
# SOURCE DISCOVERY (YOUTUBE TRENDING + TWITCH VIRAL FALLBACK)
# ---------------------------------------------------------------------------
def discover_youtube_trending(hours: int = 24, limit: int = 25) -> list:
    """Runs official scripts/trends.py and parses ranked videos from trends.md."""
    trends_md = BASE_DIR / "trends.md"
    for window in (hours, 72):
        print(f"\n🔎 [Trend Radar] Scanning GTA 6 trending YouTube videos (last {window}h)...")
        res = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "trends.py"),
             "--query", "gta 6", "--hours", str(window), "--limit", str(limit),
             "--out", str(trends_md)],
            capture_output=True, text=True, timeout=180,
        )
        if res.stdout:
            print(res.stdout.strip())
        if res.returncode != 0 or not trends_md.exists():
            print(f"⚠️ trends.py warning: {(res.stderr or '')[-250:]}")
            continue

        videos = []
        for line in trends_md.read_text(encoding="utf-8", errors="ignore").splitlines():
            # | 1 | 10,855 | 249,768 | 23.0 | 12 | Channel | [Title](https://...) | yes |
            m = re.match(
                r"^\|\s*\d+\s*\|\s*([\d,]+)\s*\|\s*([\d,]+)\s*\|\s*([\d.]+)\s*\|\s*(\d+)\s*\|\s*([^|]+)\|\s*\[([^\]]+)\]\((https?://[^)]+)\)",
                line.strip(),
            )
            if not m:
                continue
            vph = int(m.group(1).replace(",", ""))
            views = int(m.group(2).replace(",", ""))
            mins = int(m.group(4))
            channel = m.group(5).strip()
            title = m.group(6).strip()
            url = m.group(7).strip()

            if has_banned(title):
                print(f"   ⏭️ Dropping banned/leak title: {title}")
                continue
            # Prefer videos between 1 and 40 minutes for fast, accurate transcription
            if mins < 1 or mins > 45:
                continue
            vid_m = re.search(r"v=([A-Za-z0-9_-]+)", url)
            vid_id = f"yt_{vid_m.group(1)}" if vid_m else url
            videos.append({
                "id": vid_id,
                "url": url,
                "title": title,
                "channel": channel,
                "views": views,
                "vph": vph,
                "source_type": "youtube",
            })

        if videos:
            print(f"✅ Found {len(videos)} clean trending GTA 6 YouTube video(s).")
            return videos
    return []


def discover_twitch_gta6_clips(limit: int = 15) -> list:
    """
    Queries Twitch GQL for top viral Grand Theft Auto VI clips (last 24h -> last week).
    Twitch GQL & clip downloads do NOT trigger YouTube datacenter bot-blocks on GitHub Actions.
    """
    print("\n🟣 [Twitch Discovery] Querying top viral GTA VI clips via Twitch GQL...")
    clips = []
    for period in ("LAST_DAY", "LAST_WEEK"):
        query = f"""
        query {{
          game(name: "Grand Theft Auto VI") {{
            clips(first: {limit}, criteria: {{ filter: {period} }}) {{
              edges {{
                node {{
                  slug
                  title
                  viewCount
                  durationSeconds
                  url
                  broadcaster {{
                    displayName
                    login
                  }}
                }}
              }}
            }}
          }}
        }}
        """
        try:
            r = requests.post("https://gql.twitch.tv/gql", headers=TWITCH_HEADERS, json={"query": query}, timeout=15)
            edges = (r.json().get("data", {}).get("game") or {}).get("clips", {}).get("edges", [])
            for e in edges:
                n = e.get("node") or {}
                title = (n.get("title") or "").strip()
                dur = float(n.get("durationSeconds") or 0)
                slug = n.get("slug") or ""
                url = n.get("url") or ""
                bc = n.get("broadcaster") or {}
                if not url or not slug or dur < 12 or has_banned(title):
                    continue
                clips.append({
                    "id": f"tw_{slug}",
                    "url": url,
                    "title": title or "Viral GTA 6 Moment",
                    "channel": bc.get("displayName") or bc.get("login") or "Twitch Streamer",
                    "views": int(n.get("viewCount") or 0),
                    "vph": int(n.get("viewCount") or 0),
                    "source_type": "twitch",
                })
            if clips:
                break
        except Exception as e:
            print(f"⚠️ Twitch GQL warning ({period}): {e}")

    clips.sort(key=lambda x: x["views"], reverse=True)
    print(f"✅ Found {len(clips)} viral GTA VI Twitch clip(s).")
    return clips


# ---------------------------------------------------------------------------
# SMART TRIMMING & HOOK GENERATION (FOLLOWS hook-writer SKILL RULES)
# ---------------------------------------------------------------------------
def snap_clean_window(words: list, cand: dict, min_sec: float = 14.0, max_sec: float = 29.0) -> tuple[float, float]:
    """
    Refines a candidate's [start, end] to a tight 14-29s window aligned on natural
    sentence boundaries so clips never start or end mid-word/mid-sentence.
    """
    c_start = float(cand["start"])
    c_end = float(cand["end"])
    if c_end - c_start <= max_sec:
        return c_start, c_end

    ws = [w for w in words if c_start - 5.0 <= w["s"] <= c_end + 5.0]
    if not ws:
        return c_start, c_start + min(max_sec, c_end - c_start)

    # Identify sentence starts (word after ., ?, !)
    sent_starts = [ws[0]["s"]]
    for i in range(len(ws) - 1):
        if ws[i]["w"][-1:] in ".?!":
            sent_starts.append(ws[i + 1]["s"])

    # Pick sentence start closest to candidate start (or peak - 12s)
    peak = float(cand.get("peak", (c_start + c_end) / 2))
    target_start = max(c_start, peak - 12.0)
    best_s = min(sent_starts, key=lambda t: abs(t - target_start))

    # Find sentence end within [best_s + min_sec, best_s + max_sec]
    best_e = None
    for w in ws:
        if best_s + min_sec <= w["e"] <= best_s + max_sec and w["w"][-1:] in ".?!":
            best_e = w["e"] + 0.25

    if best_e is None:
        # Fallback: snap to last word end <= best_s + 27s
        in_win = [w for w in ws if best_s <= w["s"] and w["e"] <= best_s + 27.0]
        if in_win:
            best_e = in_win[-1]["e"] + 0.25
        else:
            best_e = best_s + 25.0

    if best_e - best_s < min_sec:
        best_e = min(c_end, best_s + 22.0)

    return round(max(0.0, best_s - 0.15), 2), round(best_e, 2)


def generate_hook(item: dict) -> str:
    """
    Builds a crisp, factual 4-9 word hook (sentence case, includes 'GTA 6', no clickbait,
    no banned terms) following `.agents/skills/hook-writer/SKILL.md`.
    """
    raw = re.sub(r"\[[^\]]*\]|\([^)]*\)", "", item.get("title", "")).strip()
    raw = re.sub(r"[|#🔥💀🤯😱🚨]+", " ", raw)
    raw = re.sub(r"\s+", " ", raw).strip(" -–—:!?.,")

    if item.get("source_type") == "twitch":
        streamer = item.get("channel", "Streamer")
        words = raw.split()[:5]
        short = " ".join(words)
        if short and "gta" not in short.lower():
            hook = f"{streamer} reacts in GTA 6: {short}"
        elif short:
            hook = f"{streamer}: {short}"
        else:
            hook = f"{streamer}'s wildest GTA 6 moment"
    else:
        words = raw.split()[:8]
        hook = " ".join(words)
        if "gta 6" not in hook.lower() and "gta vi" not in hook.lower():
            hook = f"GTA 6: {hook}"

    # Keep concise (max 9 words / ~48 chars so it fits cleanly in the hook box)
    hook_words = hook.split()[:9]
    hook = " ".join(hook_words)
    if len(hook) > 50:
        hook = " ".join(hook_words[:7])
    return hook or "Crazy GTA 6 moment you missed"


# ---------------------------------------------------------------------------
# CORE CLIPPING + CHECKING + PUBLISHING
# ---------------------------------------------------------------------------
def process_source_item(item: dict, layout_pref: str = "auto", publish: bool = False, privacy: str = "public") -> bool:
    url = item["url"]
    print(f"\n==========================================================")
    print(f"🎯 Processing [{item['source_type'].upper()}]: {item['title']}")
    print(f"   Channel: {item['channel']} | Views: {item['views']:,}")
    print(f"   URL    : {url}")
    print(f"==========================================================")

    # 1. Run official scripts/moments.py
    env = os.environ.copy()
    # On CI (GitHub Actions CPU), default to tiny Whisper model for blazing speed (<60s)
    if os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS"):
        env.setdefault("WHISPER_MODEL", "tiny")

    max_min = "15" if item["source_type"] == "youtube" else "5"
    print(f"\n🧠 [1/4] Running scripts/moments.py (--max-minutes {max_min}, model={env.get('WHISPER_MODEL', 'small')})...")
    res_m = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "moments.py"), url, "--top", "5", "--max-minutes", max_min],
        capture_output=True, text=True, env=env, timeout=600,
    )
    print(res_m.stdout)
    if res_m.returncode != 0:
        print(f"❌ moments.py failed: {(res_m.stderr or '')[-400:]}")
        return False

    # Parse job directory from stdout ("job: ...")
    jm = re.search(r"job:\s*(.+)", res_m.stdout)
    if not jm:
        print("❌ Could not locate job directory from moments.py output.")
        return False
    job_dir = Path(jm.group(1).strip())
    cand_file = job_dir / "candidates.json"
    trans_file = job_dir / "transcript.json"
    if not cand_file.exists():
        print("❌ candidates.json missing.")
        return False

    cdata = json.loads(cand_file.read_text(encoding="utf-8"))
    words = json.loads(trans_file.read_text(encoding="utf-8")) if trans_file.exists() else []
    candidates = cdata.get("candidates", [])
    if not candidates:
        print("⚠️ No candidates scored for this video.")
        return False

    # Pick highest-scoring candidate
    best = max(candidates, key=lambda x: float(x.get("score", 0)))
    pick_n = int(best["n"])
    s0, e0 = snap_clean_window(words, best)
    hook = generate_hook(item)
    print(f"✨ Best candidate #{pick_n} (score {best['score']}): {s0:.2f}s -> {e0:.2f}s ({e0 - s0:.1f}s)")
    print(f"🪝 Hook: \"{hook}\"")

    # 2. Run official scripts/cut.py
    # Choose layout: Twitch clips try `react` (with automatic fallback to `fill` if no cam over gameplay)
    layouts_to_try = []
    if layout_pref == "auto":
        layouts_to_try = ["react", "fill"] if item["source_type"] == "twitch" else ["fill"]
    else:
        layouts_to_try = [layout_pref, "fill"] if layout_pref != "fill" else ["fill"]

    clip_mp4 = None
    used_layout = None
    for lay in layouts_to_try:
        print(f"\n✂️ [2/4] Running scripts/cut.py (--layout {lay})...")
        cut_cmd = [
            sys.executable, str(SCRIPTS_DIR / "cut.py"),
            str(job_dir),
            "--pick", str(pick_n),
            "--start", f"{s0:.2f}",
            "--end", f"{e0:.2f}",
            "--layout", lay,
            "--captions", "word",
        ]
        if lay == "react":
            cut_cmd += ["--cam", "auto", "--title", hook, "--title-style", "box", "--title-secs", "0"]
        else:
            cut_cmd += ["--hook", hook]

        res_c = subprocess.run(cut_cmd, capture_output=True, text=True, timeout=300)
        if res_c.stdout:
            print(res_c.stdout.strip())
        if res_c.returncode == 0:
            candidate_mp4 = job_dir / "edits" / f"clip_{pick_n}.mp4"
            if candidate_mp4.exists():
                clip_mp4 = candidate_mp4
                used_layout = lay
                break
        else:
            print(f"⚠️ cut.py ({lay}) skipped/failed: {(res_c.stderr or '')[-250:]}")

    if not clip_mp4:
        print("❌ Failed to render clip with all layouts.")
        return False

    # 3. Run official scripts/check.py (strict pre-post rule-check)
    channel = item["channel"]
    clean_tag = re.sub(r"[^A-Za-z0-9]", "", channel)
    tags = ["GTA6", "GTAVI", "GrandTheftAuto6", "Gaming", "Shorts"]
    if clean_tag:
        tags.append(clean_tag)
    tags_str = " ".join([f"#{t}" for t in tags])
    yt_title = f"{hook} #Shorts"[:95]

    # Engagement CTA question to boost comments & saves organically
    title_low = (item.get("title") or "").lower()
    if item["source_type"] == "twitch":
        cta_pool = [
            f"Did {channel} really just pull that off? Rate this 1-10 👇",
            "Would you have survived this in GTA 6? Comment below 👇",
            "What's the wildest GTA 6 moment you've seen so far? 👇",
        ]
    elif any(k in title_low for k in ("tip", "invest", "money", "guide", "secret", "hidden", "how to", "mistake")):
        cta_pool = [
            "Did you already know this GTA 6 trick, or did you just find out? Save this for later 👇",
            "Which GTA 6 tip saved you the most money so far? Drop it below 👇",
            "Bookmark this before your next GTA 6 heist! Did you know this? 👇",
        ]
    else:
        cta_pool = [
            "Did you catch this detail in GTA 6? Let us know below 👇",
            "Save this for your next GTA 6 session! What do you think? 👇",
            "Rate this GTA 6 moment 1-10 in the comments 👇",
        ]
    cta_line = cta_pool[int(time.time()) % len(cta_pool)]

    caption = f"{hook}!\n\n{cta_line}\n\n🎥 Credit: {channel}\n{tags_str}"

    print(f"\n✅ [3/4] Running scripts/check.py on {clip_mp4.name} (layout={used_layout})...")
    res_chk = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "check.py"), str(clip_mp4), "--caption", caption],
        capture_output=True, text=True, timeout=60,
    )
    print(res_chk.stdout.strip())
    if res_chk.returncode != 0:
        print(f"❌ rule-check FAILED — refusing to publish.")
        return False

    # 4. Multi-platform publish (if --publish enabled)
    if not publish or os.environ.get("SKIP_UPLOAD") == "1":
        print(f"\n⏭️ [4/4] Preview mode (Upload skipped). Finished clip: {clip_mp4}")
        return True

    print(f"\n🚀 [4/4] Publishing to YouTube Shorts, Facebook Reels & Instagram Reels...")
    any_success = False

    # A. Facebook Reels + Instagram Reels
    try:
        import meta_uploader
        meta_res = meta_uploader.upload_all_meta_reels(
            file_path=str(clip_mp4),
            title=yt_title,
            description=f"{cta_line}\n\n🎥 Credit: {channel}",
            tags=tags,
        )
        print(f"✅ Meta Upload Results: {meta_res}")
        if (meta_res.get("facebook") or {}).get("success") or (meta_res.get("instagram") or {}).get("success"):
            any_success = True
    except Exception as e:
        print(f"⚠️ Meta Upload Error: {e}")

    # B. YouTube Shorts
    try:
        import youtube_uploader
        yt_res = youtube_uploader.upload_video(
            file_path=str(clip_mp4),
            title=yt_title,
            description=f"{caption}\n\nSource: {url}",
            tags=tags,
            category_id="20",
            privacy_status=privacy,
        )
        vid_id = yt_res.get("id") if isinstance(yt_res, dict) else yt_res
        print(f"✅ YouTube Shorts Live: https://youtube.com/shorts/{vid_id}")
        any_success = True
    except Exception as e:
        if "uploadLimitExceeded" in str(e):
            print("⚠️ [YouTube Notice] Daily upload limit reached (recovers in 24h).")
        else:
            print(f"⚠️ YouTube Upload Error: {e}")

    if any_success:
        record_history(item["id"])
        print(f"📝 Recorded '{item['id']}' in {HISTORY_FILE.name}.")
    return any_success


def main():
    ap = argparse.ArgumentParser(description="Autonomous gtavi-claudecode Clipper & Multi-Platform Publisher")
    ap.add_argument("--mode", choices=["auto", "youtube_trending", "twitch_clips", "direct_url"], default="auto")
    ap.add_argument("--url", default="", help="Direct YouTube/Twitch URL (when --mode direct_url)")
    ap.add_argument("--layout", choices=["auto", "fill", "blur", "react"], default="auto")
    ap.add_argument("--hours", type=int, default=24, help="Trending lookback hours for YouTube")
    ap.add_argument("--publish", action="store_true", help="Publish automatically to YouTube Shorts, FB Reels & IG Reels")
    ap.add_argument("--privacy", default=os.environ.get("UPLOAD_PRIVACY", "public"))
    args = ap.parse_args()

    history = set(load_history())
    print("==========================================================")
    print(f"🚀 GTA VI AUTO CLIPPER (gtavi-claudecode) [Mode: {args.mode}]")
    print("==========================================================")

    # Direct URL mode
    if args.mode == "direct_url" or args.url.strip():
        target_url = args.url.strip()
        if not target_url:
            sys.exit("❌ --url is required for direct_url mode.")
        src_type = "twitch" if "twitch.tv" in target_url else "youtube"
        item = {
            "id": f"direct_{re.sub(r'[^A-Za-z0-9]', '_', target_url)[-24:]}",
            "url": target_url,
            "title": "GTA 6 Highlight Moment",
            "channel": "Creator",
            "views": 0,
            "vph": 0,
            "source_type": src_type,
        }
        ok = process_source_item(item, layout_pref=args.layout, publish=args.publish, privacy=args.privacy)
        sys.exit(0 if ok else 1)

    # Build prioritized candidate queue
    queue = []
    if args.mode in ("auto", "youtube_trending"):
        queue.extend(discover_youtube_trending(hours=args.hours))
    if args.mode in ("auto", "twitch_clips"):
        queue.extend(discover_twitch_gta6_clips())

    # Filter out already-processed items
    fresh = [x for x in queue if x["id"] not in history]
    if not fresh:
        print("ℹ️ No fresh unposted videos/clips found in current window.")
        sys.exit(0)

    # Try up to 4 candidates until 1 succeeds cleanly (handles YT datacenter bot-blocks gracefully)
    for item in fresh[:4]:
        if process_source_item(item, layout_pref=args.layout, publish=args.publish, privacy=args.privacy):
            print("\n🎉 AUTONOMOUS RUN COMPLETED SUCCESSFULLY!")
            sys.exit(0)
        print("↪️ Trying next candidate in queue...")

    sys.exit("❌ Could not produce a valid clip from any candidate in this cycle.")


if __name__ == "__main__":
    main()
