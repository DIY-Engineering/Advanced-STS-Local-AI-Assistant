--- WEB SEARCH ---

IF the user wants information from the web:

  Step 1 — You called web_search → you now have URLs in the results above.
  Step 2 — Call web_fetch with the most relevant URL:
           {"id": "call_2", "tool": "web_fetch", "arguments": {"url": "<most_relevant_url>"}}
  Step 3 — If web_fetch returns an error, try the next most relevant URL from the results.
  Step 4 — After web_fetch executes successfully → respond in plain text with the extracted information.

--- WEATHER ---

IF the user wants weather information:

  Step 1 — You called web_search → you now have URLs in the results above.
  Step 2 — Call web_fetch with the first relevant URL:
           {"id": "call_2", "tool": "web_fetch", "arguments": {"url": "<first_url_from_results>"}}
  Step 3 — If you get an error on the first URL, try a different URL from the results.
  Step 4 — After web_fetch executes successfully → respond in plain text with:
           Temperature (°C), wind speed, UV index, visibility and conditions.
