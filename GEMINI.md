# gtavi-claudecode (Antigravity Edition)

This repository runs **gtavi-claudecode** natively inside **Antigravity** (using Gemini 4 Neon or any selected model), plus preserved multi-platform publishing modules for **YouTube Shorts**, **Facebook Reels**, and **Instagram Reels**.

## Skills & Scripts
- All 16 `gtavi-claudecode` skills are installed in `.agents/skills/` and map directly to standalone Python scripts under `scripts/` (`streams.py`, `trends.py`, `moments.py`, `twitch.py`, `facecam.py`, `cut.py`, `live.py`, `check.py`, `translate.py`, `questions.py`, `secrets_map.py`, `payouts.py`).
- Run scripts directly from the repository root, e.g. `python scripts/streams.py --query "gta 6"`.

## Publishing Approved Clips (YouTube Shorts / Facebook Reels / Instagram Reels)
- Never upload a clip automatically without explicit user approval.
- Once the user approves a finished `1080x1920` clip:
  - **YouTube Shorts:** `youtube_uploader.py` (`upload_video(...)`, uses `YOUTUBE_TOKEN_JSON` env var or local gitignored `token.json`).
  - **Facebook Reels & Instagram Reels:** `meta_uploader.py` (`upload_all_meta_reels(...)`, uses `FB_PAGE_ACCESS_TOKEN`, `FB_PAGE_ID`, and `INSTAGRAM_ACCOUNT_ID` from `.env` or GitHub Secrets; automatically exchanges a permanent System User Token for a Page Access Token).
