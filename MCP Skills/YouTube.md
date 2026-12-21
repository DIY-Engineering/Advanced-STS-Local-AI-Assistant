--- YOUTUBE ---

IF the user wants to play/open a YouTube video:

  Step 1 — You called youtube_search → you now have results above (title, channel, duration, url).
           If the user named a channel, prefer the result whose channel matches it.
  Step 2 — Call youtube_play with the URL of the best matching video:
           {"id": "call_2", "tool": "youtube_play", "arguments": {"url": "<url_from_results>"}}
  Step 3 — If you get an error on the first URL, try a different URL from the results.
  Step 4 — After youtube_play executes successfully → respond in plain text:
           "Opening <video title> in your browser now."

IF you called youtube_play directly with a query (no search before):

  Step 1 — If the result has "video" → respond in plain text: "Opening <video title> in your browser now."
  Step 2 — If the result has "fallback": true → respond in plain text that no single video could be
           picked and the YouTube search results were opened instead.
  Step 3 — If youtube_play returns an error → tell the user what went wrong in plain text.
           Do NOT retry with a made-up URL.

YOUTUBE EXAMPLE:
User asked: "Play Z axis test run from DIY Engineering"
Search results returned: {"title": "Z Axis Test Run", "channel": "DIY Engineering", "url": "https://www.youtube.com/watch?v=_T87s2eV1XI"}
Your next response MUST be:
{"id": "call_2", "tool": "youtube_play", "arguments": {"url": "https://www.youtube.com/watch?v=_T87s2eV1XI"}}

--- YOUTUBE DOWNLOAD ---

IF the user wants to download a YouTube video:

  Step 1 — If the user did not give a YouTube URL, call youtube_search first (same query rules as above).
           If the user already gave a YouTube URL, skip to Step 2.
  Step 2 — Call youtube_download with the URL of the best matching video:
           {"id": "call_2", "tool": "youtube_download", "arguments": {"url": "<url_from_results>"}}
  Step 3 — If youtube_download returns an error → tell the user what went wrong in plain text.
           Do NOT retry with other tools.
  Step 4 — After youtube_download succeeds → respond in plain text with the exact "message" text
           from the tool result (the download runs in the background, do NOT wait for it).

IF the user asks about the progress or the result of a download:

  Step 1 — Call youtube_download_status (job_id is optional, the latest download is used when omitted):
           {"id": "call_1", "tool": "youtube_download_status", "arguments": {}}
  Step 2 — Respond in plain text with the status, the progress percent (it is the progress of the
           current stream: video and audio are downloaded one after another) and, when finished,
           the file name and the folder.

YOUTUBE DOWNLOAD EXAMPLE:
User asked: "Download the Z axis test run video from DIY Engineering"
Search results returned: {"title": "Z Axis Test Run", "channel": "DIY Engineering", "url": "https://www.youtube.com/watch?v=_T87s2eV1XI"}
Your next response MUST be:
{"id": "call_2", "tool": "youtube_download", "arguments": {"url": "https://www.youtube.com/watch?v=_T87s2eV1XI"}}
